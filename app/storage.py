from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
import httpx

from app.config import DATA_DIR, get_settings


SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_segment(val: str) -> str:
    if not val or not SAFE_SEGMENT.match(val) or ".." in val:
        raise ValueError(f"Unsafe path segment: {val!r}")
    return val


def paper_folder_name(suggested_local_filename: str | None, fallback_id: str) -> str:
    """Derive clean folder name YYYY_JOURNAL_ABBR_FirstAuthor_AbbrevTitle from suggested_local_filename."""
    if suggested_local_filename:
        stem = suggested_local_filename.strip()
        if stem.lower().endswith(".pdf"):
            stem = stem[:-4]
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_")
        if stem and ".." not in stem:
            return stem
    return _validate_segment(fallback_id)


class FigureStorage:
    """Storage backend for per-paper local folders & private figure PNGs.

    Local layout under `data/` (gitignored):
      data/
        <YYYY_JOURNAL_ABBR_FirstAuthor_AbbrevTitle>/
          <YYYY_JOURNAL_ABBR_FirstAuthor_AbbrevTitle>.pdf   (local PDF only)
          figures/
            Fig1.png
            ...
          comments.md                                       (synced Markdown of comments & replies)

    Cloud layout (when SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY are configured):
      - Private Supabase Storage bucket (`paper-figures`) stores extracted figure PNGs ONLY.
      - Raw PDFs are NEVER uploaded to cloud storage.
      - All figure reads are served exclusively through authenticated FastAPI endpoints.
    """

    def __init__(self) -> None:
        self.data_root = DATA_DIR

    def paper_dir(self, folder_name: str) -> Path:
        return self.data_root / _validate_segment(folder_name)

    def figures_dir(self, folder_name: str) -> Path:
        return self.paper_dir(folder_name) / "figures"

    def local_pdf_path(self, folder_name: str) -> Path:
        safe = _validate_segment(folder_name)
        return self.paper_dir(safe) / f"{safe}.pdf"

    def comments_md_path(self, folder_name: str) -> Path:
        return self.paper_dir(folder_name) / "comments.md"

    def deep_dives_json_path(self, folder_name: str) -> Path:
        return self.paper_dir(folder_name) / "deep_dives.json"

    def deep_dives_md_path(self, folder_name: str) -> Path:
        return self.paper_dir(folder_name) / "deep_dives.md"

    def read_local_deep_dives(self, folder_name: str) -> list[dict] | None:
        """Read entries from data/<folder>/deep_dives.json when running locally."""
        if get_settings().use_supabase_storage:
            return None
        path = self.deep_dives_json_path(folder_name)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data["entries"]
        if isinstance(data, list):
            return data
        return None

    def write_local_deep_dives(
        self,
        folder_name: str,
        *,
        paper_title: str,
        doi: str | None,
        local_pdf: str | None,
        entries: list[dict],
    ) -> Path | None:
        """Persist deep dive entries to data/<folder>/deep_dives.json (and deep_dives.md) in local mode."""
        if get_settings().use_supabase_storage:
            return None
        self.ensure_paper_folder(folder_name)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        payload = {
            "paper": {
                "title": paper_title,
                "doi": doi,
                "arxiv_id": None,
                "biorxiv_id": None,
                "local_pdf": local_pdf,
                "folder_name": folder_name,
            },
            "updated_at": now_iso,
            "entries": entries,
        }
        out_json = self.deep_dives_json_path(folder_name)
        out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        # Also keep deep_dives.md updated cleanly
        md_lines = [
            f"# Deep Dive Log — {paper_title}",
            "",
            f"- **Updated:** `{now_iso}`",
            f"- **Entries:** {len(entries)}",
            "",
            "---",
            "",
            "## Deep Dive",
            "",
        ]
        for e in entries:
            eid = e.get("id") or "DD"
            q = (e.get("question") or "").strip()
            mode = e.get("mode") or "conceptual"
            ans = (e.get("answer") or "").strip()
            md_lines.append(f"### {eid}: {q}")
            md_lines.append(f"- **Mode:** `{mode}`" + (f" · **Verdict:** `{e.get('verdict')}`" if e.get("verdict") else ""))
            if e.get("parent_id"):
                md_lines.append(f"- **Nested Under:** `{e['parent_id']}`")
            if e.get("chained_from"):
                md_lines.append(f"- **Chained From:** {', '.join(f'`{x}`' for x in e['chained_from'])}")
            md_lines.append("")
            md_lines.append(ans)
            md_lines.append("")
            if e.get("paper_connection"):
                md_lines.append(f"> **Paper Connection:** {e['paper_connection']}")
                md_lines.append("")
        self.deep_dives_md_path(folder_name).write_text("\n".join(md_lines), encoding="utf-8")
        return out_json

    def ensure_paper_folder(self, folder_name: str) -> Path:
        pdir = self.paper_dir(folder_name)
        (pdir / "figures").mkdir(parents=True, exist_ok=True)
        return pdir

    def save_local_pdf(self, folder_name: str, pdf_bytes: bytes) -> Path | None:
        """Save PDF locally inside data/<folder>/<folder>.pdf when running locally (never in cloud mode)."""
        if get_settings().use_supabase_storage:
            return None
        self.ensure_paper_folder(folder_name)
        dest = self.local_pdf_path(folder_name)
        dest.write_bytes(pdf_bytes)
        return dest

    def rename_paper_folder(self, old_folder: str, new_folder: str) -> None:
        """Rename local data/<old_folder> -> data/<new_folder> and its local PDF if present."""
        if get_settings().use_supabase_storage:
            return
        old_safe = _validate_segment(old_folder)
        new_safe = _validate_segment(new_folder)
        if old_safe == new_safe:
            return
        old_dir = self.paper_dir(old_safe)
        new_dir = self.paper_dir(new_safe)
        case_only = old_safe.lower() == new_safe.lower()
        if not old_dir.exists() or (new_dir.exists() and not case_only):
            return
        if case_only:
            tmp_dir = self.paper_dir(f"{new_safe}__renametmp")
            old_dir.rename(tmp_dir)
            tmp_dir.rename(new_dir)
        else:
            old_dir.rename(new_dir)
        moved_pdf = new_dir / f"{old_safe}.pdf"
        target_pdf = new_dir / f"{new_safe}.pdf"
        if moved_pdf.exists() and moved_pdf.name != target_pdf.name:
            if case_only:
                tmp_pdf = new_dir / f"{new_safe}__renametmp.pdf"
                moved_pdf.rename(tmp_pdf)
                tmp_pdf.rename(target_pdf)
            else:
                moved_pdf.rename(target_pdf)

    def sync_comments_markdown(
        self,
        folder_name: str,
        *,
        paper_title: str,
        doi: str | None,
        comments: Iterable[dict],
    ) -> Path | None:
        """Write/update data/<folder>/comments.md with threaded comments and replies."""
        if get_settings().use_supabase_storage:
            return None
        self.ensure_paper_folder(folder_name)
        items = list(comments)
        by_parent: dict[str | None, list[dict]] = {}
        for c in items:
            by_parent.setdefault(c.get("parent_id"), []).append(c)

        lines = [
            f"# Comments — {paper_title}",
            "",
        ]
        if doi:
            lines.append(f"- **DOI:** {doi}")
        lines.append(f"- **Total Comments & Replies:** {len(items)}")
        lines.append("")
        lines.append("---")
        lines.append("")

        def _render_thread(parent_id: str | None, depth: int = 0) -> None:
            for c in by_parent.get(parent_id, []):
                author = c.get("author_name") or "Unknown"
                section = c.get("section_ref") or "General"
                quote = (c.get("quote") or "").strip()
                created = c.get("created_at") or ""
                body = (c.get("body_md") or "").strip()
                if depth == 0:
                    lines.append(f"### [{section}] {author} · `{created}`")
                    lines.append("")
                    if quote:
                        lines.append(f'> **Quoted text:** "{quote}"')
                        lines.append("")
                    lines.append(body)
                    lines.append("")
                else:
                    prefix = "> " * depth
                    lines.append(f"{prefix}**Reply by {author}** · `{created}`")
                    for bline in body.splitlines() or [""]:
                        lines.append(f"{prefix}{bline}")
                    lines.append("")
                _render_thread(c.get("id"), depth + 1)

        if not items:
            lines.append("_No comments yet._")
            lines.append("")
        else:
            _render_thread(None, 0)

        out_path = self.comments_md_path(folder_name)
        out_path.write_text("\n".join(lines), encoding="utf-8")
        return out_path

    def _object_key(self, paper_id: str, filename: str) -> str:
        return f"{_validate_segment(paper_id)}/{_validate_segment(filename)}"

    @staticmethod
    def _supabase_auth_headers(key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Support both modern Supabase `sb_secret_...` keys (apikey header only) and legacy JWT service_role keys."""
        clean_key = key.strip()
        headers: dict[str, str] = {"apikey": clean_key}
        if not clean_key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {clean_key}"
        if extra:
            headers.update(extra)
        return headers

    async def save_png(
        self,
        paper_id: str,
        filename: str,
        png_bytes: bytes,
        *,
        folder_name: str | None = None,
    ) -> str:
        key = self._object_key(paper_id, filename)
        settings = get_settings()
        if settings.use_supabase_storage:
            url = (
                f"{settings.supabase_url.rstrip('/')}/storage/v1/object/"
                f"{settings.supabase_figures_bucket}/{key}"
            )
            headers = self._supabase_auth_headers(
                settings.supabase_service_role_key,
                {"Content-Type": "image/png", "x-upsert": "true"},
            )
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, content=png_bytes, headers=headers)
                resp.raise_for_status()
            return f"/api/figures/{key}"

        target_folder = folder_name or paper_id
        dest_dir = self.figures_dir(target_folder)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / _validate_segment(filename)
        dest_path.write_bytes(png_bytes)
        return f"/api/figures/{key}"

    async def read_png(
        self,
        paper_id: str,
        filename: str,
        *,
        folder_name: str | None = None,
    ) -> bytes | None:
        key = self._object_key(paper_id, filename)
        settings = get_settings()
        if settings.use_supabase_storage:
            url = (
                f"{settings.supabase_url.rstrip('/')}/storage/v1/object/authenticated/"
                f"{settings.supabase_figures_bucket}/{key}"
            )
            headers = self._supabase_auth_headers(settings.supabase_service_role_key)
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                return resp.content

        safe_fn = _validate_segment(filename)
        candidates = []
        if folder_name:
            candidates.append(self.figures_dir(folder_name) / safe_fn)
        candidates.append(self.figures_dir(paper_id) / safe_fn)
        # Legacy fallback path
        candidates.append(self.data_root / "figures" / _validate_segment(paper_id) / safe_fn)
        for path in candidates:
            if path.exists():
                return path.read_bytes()
        return None

    async def save_pdf(
        self,
        paper_id: str,
        pdf_bytes: bytes,
        *,
        folder_name: str | None = None,
    ) -> None:
        """Store a paper's PDF in private Supabase Storage (cloud) or local data/<folder>/<folder>.pdf."""
        key = self._object_key(paper_id, "paper.pdf")
        settings = get_settings()
        if settings.use_supabase_storage:
            url = (
                f"{settings.supabase_url.rstrip('/')}/storage/v1/object/"
                f"{settings.supabase_figures_bucket}/{key}"
            )
            headers = self._supabase_auth_headers(
                settings.supabase_service_role_key,
                {"Content-Type": "application/pdf", "x-upsert": "true"},
            )
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(url, content=pdf_bytes, headers=headers)
                resp.raise_for_status()
            return

        target_folder = folder_name or paper_id
        self.ensure_paper_folder(target_folder)
        self.local_pdf_path(target_folder).write_bytes(pdf_bytes)

    async def read_pdf(
        self,
        paper_id: str,
        *,
        folder_name: str | None = None,
    ) -> bytes | None:
        """Read a paper's PDF from private Supabase Storage (cloud) or local data/<folder>/<folder>.pdf."""
        key = self._object_key(paper_id, "paper.pdf")
        settings = get_settings()
        if settings.use_supabase_storage:
            url = (
                f"{settings.supabase_url.rstrip('/')}/storage/v1/object/authenticated/"
                f"{settings.supabase_figures_bucket}/{key}"
            )
            headers = self._supabase_auth_headers(settings.supabase_service_role_key)
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                return resp.content

        candidates = []
        if folder_name:
            candidates.append(self.local_pdf_path(folder_name))
        candidates.append(self.local_pdf_path(paper_id))
        for path in candidates:
            if path.exists():
                return path.read_bytes()
        return None

    async def delete_paper_assets(
        self,
        paper_id: str,
        filenames: list[str] | None = None,
        *,
        folder_name: str | None = None,
    ) -> None:
        safe_id = _validate_segment(paper_id)
        settings = get_settings()
        if settings.use_supabase_storage:
            prefixes = [f"{safe_id}/{_validate_segment(fn)}" for fn in (filenames or [])]
            prefixes.append(f"{safe_id}/paper.pdf")
            url = (
                f"{settings.supabase_url.rstrip('/')}/storage/v1/object/"
                f"{settings.supabase_figures_bucket}"
            )
            headers = self._supabase_auth_headers(
                settings.supabase_service_role_key,
                {"Content-Type": "application/json"},
            )
            async with httpx.AsyncClient(timeout=20.0) as client:
                await client.request("DELETE", url, json={"prefixes": prefixes}, headers=headers)
            return

        for cand in [self.paper_dir(folder_name) if folder_name else None, self.paper_dir(safe_id)]:
            if cand and cand.exists():
                shutil.rmtree(cand, ignore_errors=True)


figure_storage = FigureStorage()
