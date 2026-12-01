#!/usr/bin/env python3
"""Local PDF Sync & Rename CLI for PaperTrack.

Processes local PDFs on your computer so raw PDF files NEVER leave your machine:
  1. Sends PDF ephemerally to Gemini API -> generates deep structured breakdown.
  2. Reverse-looks up canonical publication URL via Crossref / OpenAlex / arXiv.
  3. Extracts figure/table PNGs locally via pypdfium2.
  4. Pushes ONLY metadata, structured breakdown, and private figure PNGs to PaperTrack.
  5. Optionally renames each local PDF to:
       YYYY_JOURNAL_NAME_ABBREVIATION_First_Author_Last_Name_Abbreviated_Title.pdf

Examples:
  python scripts/local_sync.py --pdf ~/Downloads/paper.pdf --server http://127.0.0.1:8000 --token ptk_... --rename --group-key TCR_Deorphanization
  python scripts/local_sync.py --dir ~/Papers/Inbox --server https://your-app.onrender.com --token ptk_... --rename
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.filename_utils import build_local_pdf_filename
from app.services.gemini_synthesis import synthesize_pdf_with_gemini
from app.services.metadata_lookup import reverse_lookup_publication
from app.services.pdf_figures import extract_figure_pages_png


async def process_one_pdf(
    pdf_path: Path,
    *,
    server_url: str,
    api_token: str,
    group_keys: list[str],
    topics: list[str],
    rename: bool,
    dry_run: bool,
) -> None:
    print(f"\n==> Processing local PDF: {pdf_path.name}")
    pdf_bytes = pdf_path.read_bytes()
    if pdf_bytes[:5] != b"%PDF-":
        print(f"    Skipping (not a valid PDF): {pdf_path}")
        return

    print("    1. Running ephemeral Gemini structured breakdown…")
    synthesis = await synthesize_pdf_with_gemini(pdf_bytes, filename_hint=pdf_path.name)
    meta = synthesis.get("metadata") or {}

    print("    2. Reverse-looking up canonical publication link (OpenAlex / Crossref / arXiv)…")
    ext = await reverse_lookup_publication(
        doi=meta.get("doi"),
        arxiv_id=meta.get("arxiv_id"),
        title=meta.get("title"),
    )
    pub_url = (
        (ext.publication_url if ext else None)
        or (f"https://doi.org/{meta['doi']}" if meta.get("doi") else None)
        or (f"https://arxiv.org/abs/{meta['arxiv_id']}" if meta.get("arxiv_id") else None)
    )
    if ext:
        meta["journal"] = meta.get("journal") or ext.journal
        meta["year"] = meta.get("year") or ext.published_year
        meta["doi"] = meta.get("doi") or ext.doi

    standardized_name = build_local_pdf_filename(
        year=meta.get("year"),
        journal=meta.get("journal"),
        authors=meta.get("authors"),
        title=meta.get("title"),
        journal_abbreviation=meta.get("journal_abbreviation"),
    )
    meta["suggested_local_filename"] = standardized_name
    print(f"       Title: {meta.get('title')}")
    print(f"       Publication URL: {pub_url or 'Not found'}")
    print(f"       Standardized filename: {standardized_name}")

    print("    3. Extracting figure/table PNGs locally via pypdfium2…")
    figs = synthesis.get("figures_and_tables") or []
    figures_b64: dict[str, str] = {}
    if figs:
        rendered = extract_figure_pages_png(pdf_bytes, figs, scale=2.0)
        for fig in figs:
            pending = fig.pop("_pending_filename", None)
            if pending and pending in rendered:
                fig["image_path"] = pending
                figures_b64[pending] = base64.b64encode(rendered[pending]).decode("ascii")
    print(f"       Extracted {len(figures_b64)} figure/table PNG(s).")

    if dry_run:
        print("    [dry-run] Skipping server upload and rename.")
        return

    print(f"    4. Pushing synthesis + figures (NO raw PDF) to {server_url}…")
    payload = {
        "synthesis": synthesis,
        "publication_url": pub_url,
        "group_key_names": group_keys,
        "topics": topics,
        "figures_base64": figures_b64,
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            f"{server_url.rstrip('/')}/api/papers/import-synthesis",
            headers={"X-API-Token": api_token},
            json=payload,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Server upload failed ({resp.status_code}): {resp.text[:500]}")
        paper = resp.json()["paper"]
        print(f"       Synced to PaperTrack! Paper ID: {paper['id']}")

    if rename:
        target = pdf_path.with_name(standardized_name)
        if target.resolve() != pdf_path.resolve():
            if target.exists():
                print(f"       Rename skipped: {target.name} already exists.")
            else:
                pdf_path.rename(target)
                print(f"    5. Renamed local PDF -> {target.name}")
        else:
            print("    5. Local PDF already matches standardized filename.")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Sync local PDFs to PaperTrack without uploading raw PDFs.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pdf", type=Path, help="Single local PDF path")
    group.add_argument("--dir", type=Path, help="Directory of local PDFs to process")
    parser.add_argument("--server", required=True, help="PaperTrack server URL (e.g. http://127.0.0.1:8000)")
    parser.add_argument("--token", required=True, help="Your personal X-API-Token from Account modal")
    parser.add_argument("--group-key", action="append", default=[], help="Custom group key name (repeatable)")
    parser.add_argument("--topic", action="append", default=[], help="Extra topic tag (repeatable)")
    parser.add_argument("--rename", action="store_true", help="Rename local PDF(s) to standardized format")
    parser.add_argument("--dry-run", action="store_true", help="Run Gemini & figure extraction without uploading/renaming")
    args = parser.parse_args()

    pdfs = [args.pdf] if args.pdf else sorted(args.dir.glob("*.pdf"))
    if not pdfs:
        print("No PDF files found.")
        return

    for pdf_path in pdfs:
        await process_one_pdf(
            pdf_path,
            server_url=args.server,
            api_token=args.token,
            group_keys=args.group_key,
            topics=args.topic,
            rename=args.rename,
            dry_run=args.dry_run,
        )


if __name__ == "__main__":
    asyncio.run(main())
