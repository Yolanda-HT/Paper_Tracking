#!/usr/bin/env python3
"""Push local SQLite papers (syntheses, private figure PNGs, shared PDFs, group keys, and deep dives)
to a hosted PaperTrack server via its authenticated REST API.

Usage:
  .venv/bin/python scripts/migrate_local_to_remote.py \
      --server https://your-app.fly.dev \
      --token ptk_your_api_token_here
"""
from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal
from app.main import _load_paper_deep_dives
from app.models import GroupKey, Paper, PaperGroup
from app.storage import figure_storage, paper_folder_name
from sqlalchemy.orm import joinedload


def migrate(server_url: str, api_token: str, dry_run: bool = False) -> None:
    base = server_url.rstrip("/")
    headers = {"X-API-Token": api_token.strip()}

    db = SessionLocal()
    try:
        local_groups = db.query(GroupKey).order_by(GroupKey.name.asc()).all()
        local_papers = (
            db.query(Paper)
            .options(joinedload(Paper.group_links).joinedload(PaperGroup.group_key))
            .order_by(Paper.created_at.asc())
            .all()
        )
    finally:
        db.close()

    print(f"Found {len(local_groups)} local group key(s) and {len(local_papers)} local paper(s).")
    if dry_run:
        for p in local_papers:
            folder = paper_folder_name(p.suggested_local_filename, p.id)
            fig_dir = figure_storage.figures_dir(folder)
            figs = list(fig_dir.glob("*.png")) if fig_dir.exists() else []
            dds = _load_paper_deep_dives(p)
            print(f"  [DRY RUN] {folder}: {len(figs)} figure PNG(s), {len(dds)} deep dive(s)")
        return

    with httpx.Client(timeout=120.0, headers=headers) as client:
        # 1. Verify authentication
        me = client.get(f"{base}/api/auth/me")
        me.raise_for_status()
        me_data = me.json()
        if not me_data.get("authenticated"):
            raise SystemExit("Authentication failed: check your --token (copy from Account modal on the hosted app).")
        print(f"Authenticated on {base} as {me_data['user']['display_name']} ({me_data['user']['email']}).")

        # 2. Sync Group Keys
        remote_groups_resp = client.get(f"{base}/api/groups")
        remote_groups_resp.raise_for_status()
        remote_group_by_name = {
            g["name"].lower(): g["id"] for g in remote_groups_resp.json().get("groups", [])
        }

        for g in local_groups:
            if g.name.lower() in remote_group_by_name:
                continue
            r = client.post(
                f"{base}/api/groups",
                json={"name": g.name, "description": g.description, "color": g.color},
            )
            r.raise_for_status()
            created = r.json()["group"]
            remote_group_by_name[created["name"].lower()] = created["id"]
            print(f"  + Created remote group key: {created['name']}")

        # 3. Fetch existing remote papers to skip duplicates
        remote_papers_resp = client.get(f"{base}/api/papers")
        remote_papers_resp.raise_for_status()
        remote_papers = remote_papers_resp.json().get("papers", [])
        remote_by_doi = {p["doi"].strip().lower(): p for p in remote_papers if p.get("doi")}
        remote_by_title = {p["title"].strip().lower(): p for p in remote_papers if p.get("title")}

        # 4. Push each local paper + figures + shared PDF + deep dives
        for p in local_papers:
            folder = paper_folder_name(p.suggested_local_filename, p.id)
            doi_key = (p.doi or "").strip().lower()
            title_key = (p.title or "").strip().lower()
            existing_remote = (doi_key and remote_by_doi.get(doi_key)) or remote_by_title.get(title_key)

            remote_id = existing_remote["id"] if existing_remote else None
            remote_has_pdf = bool(existing_remote.get("has_pdf")) if existing_remote else False
            if not remote_id:
                if not p.synthesis_json:
                    print(f"  ! Skipping '{p.title[:50]}' (no synthesis_json)")
                    continue
                fig_dir = figure_storage.figures_dir(folder)
                figures_b64: dict[str, str] = {}
                if fig_dir.exists():
                    for png in sorted(fig_dir.glob("*.png")):
                        figures_b64[png.name] = base64.b64encode(png.read_bytes()).decode("ascii")

                g_ids = [
                    remote_group_by_name[link.group_key.name.lower()]
                    for link in (p.group_links or [])
                    if link.group_key and link.group_key.name.lower() in remote_group_by_name
                ]

                payload = {
                    "synthesis": p.synthesis_json,
                    "publication_url": p.publication_url,
                    "group_key_ids": g_ids,
                    "topics": p.topics_json or [],
                    "reading_status": p.reading_status or "to_read",
                    "figures_base64": figures_b64,
                }
                imp = client.post(f"{base}/api/papers/import-synthesis", json=payload)
                imp.raise_for_status()
                remote_id = imp.json()["paper"]["id"]
                print(f"  + Uploaded paper: {p.title[:60]} ({len(figures_b64)} figures)")
            else:
                print(f"  = Already exists remotely: {p.title[:60]} (id={remote_id})")

            # Upload shared PDF if available locally and not yet on remote
            local_pdf = figure_storage.local_pdf_path(folder)
            if remote_id and not remote_has_pdf and local_pdf.exists():
                with local_pdf.open("rb") as fh:
                    pdf_resp = client.post(
                        f"{base}/api/papers/{remote_id}/pdf",
                        files={"file": (local_pdf.name, fh, "application/pdf")},
                    )
                pdf_resp.raise_for_status()
                print(f"    -> Uploaded shared PDF: {local_pdf.name}")

            # Sync Deep Dives if present locally
            dds = _load_paper_deep_dives(p)
            if dds and remote_id:
                dd_resp = client.post(
                    f"{base}/api/papers/{remote_id}/deep-dives/import",
                    json={"entries": dds, "merge": True},
                )
                dd_resp.raise_for_status()
                print(f"    -> Synced {len(dds)} deep dive(s)")

    print("Migration complete!")


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate local PaperTrack papers to a hosted instance.")
    parser.add_argument("--server", required=True, help="Hosted PaperTrack base URL, e.g. https://papertrack.onrender.com")
    parser.add_argument("--token", required=True, help="Personal X-API-Token from the hosted app's Account modal")
    parser.add_argument("--dry-run", action="store_true", help="List what would be migrated without uploading")
    args = parser.parse_args()
    migrate(args.server, args.token, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
