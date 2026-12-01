#!/usr/bin/env python3
"""Deterministic logger & Markdown renderer for the paper_deep_dive skill.

Maintains a structured `deep_dives.json` file supporting:
  - Two deep-dive modes: `conceptual` (substantive scientific deep dives) and
    `paper_audit` (evidence-check audits of what the paper reports/tests)
  - Arbitrarily nested sub-question trees (`parent_id`)
  - Sequential/cross-branch chains (`chained_from`)
and renders a canonical `## Deep Dive` section into standalone `deep_dives.md`
and/or in-place inside an existing paper breakdown Markdown file.

Zero external dependencies (Python 3.10+ standard library only).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VALID_MODES = ("conceptual", "paper_audit")
VALID_VERDICTS = (
    "Explicitly Reported",
    "Partially Reported",
    "Inferred from Figures / Data / Code",
    "Not Mentioned in Paper",
)
ID_PATTERN = re.compile(r"^DD-[0-9]+(\.[0-9]+)*$")
START_MARKER = "<!-- DEEP_DIVE_START -->"
END_MARKER = "<!-- DEEP_DIVE_END -->"


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_display_time(iso_str: str | None) -> str:
    if not iso_str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return iso_str


def _id_sort_key(entry_id: str) -> tuple[int, ...]:
    if not entry_id.startswith("DD-"):
        return (10**9,)
    try:
        return tuple(int(part) for part in entry_id[3:].split("."))
    except ValueError:
        return (10**9,)


def _load_log(json_path: Path) -> dict[str, Any]:
    if json_path.exists():
        return json.loads(json_path.read_text(encoding="utf-8"))
    return {
        "paper": {
            "title": "Untitled Paper",
            "doi": None,
            "arxiv_id": None,
            "biorxiv_id": None,
            "local_pdf": None,
            "folder_name": json_path.parent.name if json_path.parent.name else None,
        },
        "updated_at": _utcnow_iso(),
        "entries": [],
    }


def _save_log(json_path: Path, data: dict[str, Any]) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _next_id(entries: list[dict[str, Any]], parent_id: str | None) -> str:
    existing_ids = {e["id"] for e in entries}
    if parent_id is None:
        max_root = 0
        for eid in existing_ids:
            parts = _id_sort_key(eid)
            if len(parts) == 1 and parts[0] < 10**9:
                max_root = max(max_root, parts[0])
        candidate = f"DD-{max_root + 1}"
        while candidate in existing_ids:
            max_root += 1
            candidate = f"DD-{max_root + 1}"
        return candidate

    prefix = f"{parent_id}."
    max_child = 0
    for eid in existing_ids:
        if eid.startswith(prefix):
            rest = eid[len(prefix):]
            if "." not in rest and rest.isdigit():
                max_child = max(max_child, int(rest))
    candidate = f"{parent_id}.{max_child + 1}"
    while candidate in existing_ids:
        max_child += 1
        candidate = f"{parent_id}.{max_child + 1}"
    return candidate


def _build_index(entries: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str | None, list[dict[str, Any]]]]:
    by_id: dict[str, dict[str, Any]] = {e["id"]: e for e in entries}
    children: dict[str | None, list[dict[str, Any]]] = {}
    for e in entries:
        pid = e.get("parent_id")
        if pid and pid not in by_id:
            pid = None
        children.setdefault(pid, []).append(e)
    for pid in children:
        children[pid].sort(key=lambda item: _id_sort_key(item["id"]))
    return by_id, children


def _lineage_path(entry_id: str, by_id: dict[str, dict[str, Any]]) -> list[str]:
    path: list[str] = []
    seen: set[str] = set()
    cur: str | None = entry_id
    while cur and cur in by_id and cur not in seen:
        seen.add(cur)
        path.append(cur)
        cur = by_id[cur].get("parent_id")
    path.reverse()
    return path


def _entry_badge(entry: dict[str, Any]) -> str:
    mode = entry.get("mode") or ("paper_audit" if entry.get("verdict") else "conceptual")
    if mode == "paper_audit" and entry.get("verdict"):
        return str(entry["verdict"])
    return "Conceptual"


def _validate_and_normalize_entry(
    raw_entry: dict[str, Any],
    existing_entries: list[dict[str, Any]],
    *,
    allow_existing_id: str | None = None,
) -> dict[str, Any]:
    existing_by_id = {e["id"]: e for e in existing_entries if e["id"] != allow_existing_id}

    question = str(raw_entry.get("question") or "").strip()
    if not question:
        raise ValueError("Entry must include a non-empty 'question'.")

    answer = str(raw_entry.get("answer") or "").strip()
    if not answer:
        raise ValueError("Entry must include a non-empty 'answer'.")

    raw_verdict = raw_entry.get("verdict")
    verdict = str(raw_verdict).strip() if raw_verdict is not None else None
    if verdict == "":
        verdict = None

    raw_mode = raw_entry.get("mode")
    if raw_mode is None or str(raw_mode).strip() == "":
        mode = "paper_audit" if verdict else "conceptual"
    else:
        mode = str(raw_mode).strip()
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid mode {mode!r}. Must be one of: {', '.join(VALID_MODES)}")

    if mode == "paper_audit":
        if not verdict or verdict not in VALID_VERDICTS:
            raise ValueError(
                f"In 'paper_audit' mode, 'verdict' is required and must be one of: {', '.join(VALID_VERDICTS)}"
            )
    else:
        # Conceptual deep dives do not carry paper-audit coverage verdicts
        verdict = None

    parent_id = raw_entry.get("parent_id")
    if parent_id is not None:
        parent_id = str(parent_id).strip() or None
    if parent_id and parent_id not in existing_by_id:
        raise ValueError(f"parent_id {parent_id!r} not found in existing entries: {sorted(existing_by_id)}")

    chained_from_raw = raw_entry.get("chained_from") or []
    if isinstance(chained_from_raw, str):
        chained_from_raw = [chained_from_raw]
    chained_from = [str(x).strip() for x in chained_from_raw if str(x).strip()]
    for cid in chained_from:
        if cid not in existing_by_id:
            raise ValueError(f"chained_from ID {cid!r} not found in existing entries: {sorted(existing_by_id)}")

    if allow_existing_id:
        entry_id = allow_existing_id
    else:
        entry_id = raw_entry.get("id")
        if entry_id:
            entry_id = str(entry_id).strip()
            if not ID_PATTERN.match(entry_id):
                raise ValueError(f"Entry id {entry_id!r} must match pattern DD-N or DD-N.M...")
            if entry_id in existing_by_id:
                raise ValueError(f"Entry id {entry_id!r} already exists.")
        else:
            entry_id = _next_id(existing_entries, parent_id)

    evidence = raw_entry.get("evidence") or []
    if not isinstance(evidence, list):
        raise ValueError("'evidence' must be a list of citation objects.")
    norm_evidence = []
    for ev in evidence:
        if not isinstance(ev, dict):
            raise ValueError("Each item in 'evidence' must be an object.")
        quote = str(ev.get("quote") or "").strip()
        section = str(ev.get("section") or "").strip()
        if not quote or not section:
            raise ValueError("Each evidence item requires non-empty 'quote' and 'section'.")
        norm_evidence.append(
            {
                "quote": quote,
                "section": section,
                "page": ev.get("page"),
                "figure_or_table": ev.get("figure_or_table"),
                "source_type": ev.get("source_type") or "main_text",
            }
        )

    searched_locations = [str(x).strip() for x in (raw_entry.get("searched_locations") or []) if str(x).strip()]
    if mode == "paper_audit" and verdict == "Not Mentioned in Paper" and not searched_locations:
        raise ValueError(
            "In 'paper_audit' mode with verdict 'Not Mentioned in Paper', 'searched_locations' must list the sections/pages/terms checked."
        )
    if mode == "conceptual":
        searched_locations = []

    references = [str(x).strip() for x in (raw_entry.get("references") or []) if str(x).strip()]
    caveats_and_gaps = [str(x).strip() for x in (raw_entry.get("caveats_and_gaps") or []) if str(x).strip()]
    suggested_followups = [str(x).strip() for x in (raw_entry.get("suggested_followups") or []) if str(x).strip()]
    anchor_sections = [str(x).strip() for x in (raw_entry.get("anchor_sections") or []) if str(x).strip()]

    paper_connection = raw_entry.get("paper_connection")
    if paper_connection is not None:
        paper_connection = str(paper_connection).strip() or None

    chain_context = raw_entry.get("chain_context")
    if chain_context is not None:
        chain_context = str(chain_context).strip() or None

    asked_by = raw_entry.get("asked_by")
    if asked_by is not None:
        asked_by = str(asked_by).strip() or None

    return {
        "id": entry_id,
        "mode": mode,
        "parent_id": parent_id,
        "chained_from": chained_from,
        "chain_context": chain_context,
        "question": question,
        "verdict": verdict,
        "answer": answer,
        "paper_connection": paper_connection,
        "evidence": norm_evidence,
        "references": references,
        "searched_locations": searched_locations,
        "caveats_and_gaps": caveats_and_gaps,
        "suggested_followups": suggested_followups,
        "anchor_sections": anchor_sections,
        "asked_by": asked_by,
        "created_at": str(raw_entry.get("created_at") or _utcnow_iso()),
    }


def render_deep_dive_section(data: dict[str, Any]) -> str:
    """Render the canonical `## Deep Dive` Markdown block (wrapped with embed markers)."""
    entries = data.get("entries") or []
    by_id, children = _build_index(entries)

    lines: list[str] = [START_MARKER, "## Deep Dive", ""]

    if not entries:
        lines.append("_No deep-dive questions logged yet._")
        lines.append(END_MARKER)
        return "\n".join(lines) + "\n"

    # 1. Deep Dive Map (nested tree + chain annotations)
    lines.append("### Deep Dive Map")

    def _render_map(parent_id: str | None, depth: int) -> None:
        for e in children.get(parent_id, []):
            indent = "  " * depth
            badge = _entry_badge(e)
            chain_note = ""
            if e.get("chained_from"):
                refs = ", ".join(f"`{cid}`" for cid in e["chained_from"])
                chain_note = f", *chained from {refs}*"
            lines.append(f"{indent}- **`{e['id']}`** (`{badge}`{chain_note}) — {e['question']}")
            _render_map(e["id"], depth + 1)

    _render_map(None, 0)
    lines.extend(["", "---", ""])

    # 2. Full entries in DFS pre-order so nested children stay grouped under their parent
    rendered_blocks: list[str] = []

    def _render_entries(parent_id: str | None, depth: int) -> None:
        for e in children.get(parent_id, []):
            block: list[str] = []
            mode = e.get("mode") or ("paper_audit" if e.get("verdict") else "conceptual")
            hashes = "#" * min(3 + depth, 6)
            prefix = "↳ " if depth > 0 else ""
            block.append(f"{hashes} {prefix}{e['id']}: {e['question']}")

            if depth > 0:
                path = " → ".join(f"`{pid}`" for pid in _lineage_path(e["id"], by_id))
                block.append(f"- **Lineage:** {path} (Parent: `{e['parent_id']}`)")
            if e.get("chained_from"):
                refs = ", ".join(f"`{cid}`" for cid in e["chained_from"])
                block.append(f"- **Chained From:** {refs}")
            if e.get("chain_context"):
                block.append(f"- **Chain Context:** {e['chain_context']}")

            block.append(f"- **Mode:** `{mode}`")
            if mode == "paper_audit" and e.get("verdict"):
                block.append(f"- **Verdict:** `{e['verdict']}`")

            if e.get("anchor_sections"):
                anchors = ", ".join(f"`{a}`" for a in e["anchor_sections"])
                block.append(f"- **Anchors:** {anchors}")

            logged_str = f"`{_format_display_time(e.get('created_at'))}`"
            if e.get("asked_by"):
                logged_str += f" · asked by {e['asked_by']}"
            block.append(f"- **Logged:** {logged_str}")

            block.extend(["", "**Answer:**", e["answer"].strip()])

            if e.get("paper_connection"):
                block.extend(["", "**Paper Context:**", e["paper_connection"].strip()])

            if e.get("evidence"):
                ev_heading = "**Verbatim Evidence & Citations:**" if mode == "paper_audit" else "**Relevant Paper Details:**"
                block.extend(["", ev_heading])
                for ev in e["evidence"]:
                    loc_parts = []
                    if ev.get("page") is not None and str(ev.get("page")).strip():
                        loc_parts.append(f"p. {ev['page']}")
                    if ev.get("figure_or_table"):
                        loc_parts.append(f"`{ev['figure_or_table']}`")
                    if ev.get("source_type") and ev["source_type"] != "main_text":
                        loc_parts.append(ev["source_type"])
                    loc_suffix = f" ({', '.join(loc_parts)})" if loc_parts else ""
                    block.append(f"- `{ev['section']}`{loc_suffix}: *\"{ev['quote']}\"*")

            if e.get("references"):
                block.extend(["", "**Key Literature & References:**"])
                for ref in e["references"]:
                    block.append(f"- {ref}")

            if mode == "paper_audit" and e.get("searched_locations"):
                block.extend(["", "**Searched Locations:**"])
                for loc in e["searched_locations"]:
                    block.append(f"- {loc}")

            if e.get("caveats_and_gaps"):
                cav_heading = "**Caveats & Gaps:**" if mode == "paper_audit" else "**Key Nuances & Caveats:**"
                block.extend(["", cav_heading])
                for cav in e["caveats_and_gaps"]:
                    block.append(f"- {cav}")

            if e.get("suggested_followups"):
                block.extend(["", "**Suggested Follow-Ups:**"])
                for fq in e["suggested_followups"]:
                    block.append(f"- {fq}")

            rendered_blocks.append("\n".join(block))
            _render_entries(e["id"], depth + 1)

    _render_entries(None, 0)
    lines.append("\n\n---\n\n".join(rendered_blocks))
    lines.append(END_MARKER)
    return "\n".join(lines) + "\n"


def render_standalone_markdown(data: dict[str, Any]) -> str:
    """Render standalone `deep_dives.md` mirroring `comments.md` conventions."""
    paper = data.get("paper") or {}
    title = paper.get("title") or "Untitled Paper"
    entries = data.get("entries") or []

    header = [f"# Deep Dive — {title}", ""]
    if paper.get("doi"):
        header.append(f"- **DOI:** {paper['doi']}")
    if paper.get("arxiv_id"):
        header.append(f"- **arXiv:** {paper['arxiv_id']}")
    if paper.get("local_pdf"):
        header.append(f"- **Local PDF:** `{paper['local_pdf']}`")
    header.append(f"- **Total Deep Dive Entries:** {len(entries)}")
    header.append(f"- **Last Updated:** `{_format_display_time(data.get('updated_at'))}`")
    header.extend(["", "---", "", ""])
    return "\n".join(header) + render_deep_dive_section(data)


def upsert_embedded_markdown(target_md: Path, section_md: str) -> None:
    """Insert or update the `## Deep Dive` section inside an existing Markdown file."""
    if not target_md.exists():
        target_md.parent.mkdir(parents=True, exist_ok=True)
        target_md.write_text(section_md, encoding="utf-8")
        return

    content = target_md.read_text(encoding="utf-8")
    clean_section = section_md.rstrip("\n")

    if START_MARKER in content and END_MARKER in content:
        pattern = re.compile(
            re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER),
            flags=re.DOTALL,
        )
        updated = pattern.sub(lambda _m: clean_section, content, count=1)
        target_md.write_text(updated.rstrip("\n") + "\n", encoding="utf-8")
        return

    heading_match = re.search(r"^## Deep Dive\s*$", content, flags=re.MULTILINE)
    if heading_match:
        start = heading_match.start()
        next_h2 = re.search(r"^## [^\n]+$", content[heading_match.end():], flags=re.MULTILINE)
        if next_h2:
            end = heading_match.end() + next_h2.start()
            updated = content[:start].rstrip("\n") + "\n\n" + clean_section + "\n\n" + content[end:].lstrip("\n")
        else:
            updated = content[:start].rstrip("\n") + "\n\n" + clean_section + "\n"
        target_md.write_text(updated, encoding="utf-8")
        return

    sep = "\n\n" if content.strip() else ""
    target_md.write_text(content.rstrip("\n") + sep + clean_section + "\n", encoding="utf-8")


def _read_entry_input(args: argparse.Namespace) -> dict[str, Any]:
    if args.entry_file:
        raw_text = Path(args.entry_file).read_text(encoding="utf-8")
    elif args.entry_json:
        raw_text = args.entry_json
    elif args.stdin:
        raw_text = sys.stdin.read()
    else:
        raise ValueError("Provide one of --entry-file, --entry-json, or --stdin.")
    return json.loads(raw_text)


def _sync_outputs(args: argparse.Namespace, json_path: Path, data: dict[str, Any]) -> tuple[Path | None, Path | None]:
    md_path: Path | None = None
    if not args.no_md:
        md_path = Path(args.md) if args.md else json_path.with_suffix(".md")
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_standalone_markdown(data), encoding="utf-8")

    embedded_path: Path | None = None
    if args.embed_in:
        embedded_path = Path(args.embed_in)
        upsert_embedded_markdown(embedded_path, render_deep_dive_section(data))
    return md_path, embedded_path


def _cmd_list(args: argparse.Namespace) -> int:
    json_path = Path(args.json)
    if not json_path.exists():
        print("No deep dive log found yet.")
        return 0
    data = _load_log(json_path)
    entries = data.get("entries") or []
    paper = data.get("paper") or {}
    print(f"Paper: {paper.get('title') or 'Untitled Paper'}")
    print(f"Entries: {len(entries)}")
    if not entries:
        return 0
    _, children = _build_index(entries)

    def _walk(parent_id: str | None, depth: int) -> None:
        for e in children.get(parent_id, []):
            indent = "  " * depth
            badge = _entry_badge(e)
            chain = f" [chained from: {', '.join(e['chained_from'])}]" if e.get("chained_from") else ""
            print(f"{indent}- {e['id']} ({badge}){chain}: {e['question']}")
            _walk(e["id"], depth + 1)

    _walk(None, 0)
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    json_path = Path(args.json)
    if not json_path.exists():
        print(f"Error: {json_path} does not exist.", file=sys.stderr)
        return 1
    data = _load_log(json_path)
    by_id, _ = _build_index(data.get("entries") or [])
    if args.id not in by_id:
        print(f"Error: entry {args.id!r} not found.", file=sys.stderr)
        return 1

    if not args.with_lineage:
        print(json.dumps(by_id[args.id], indent=2, ensure_ascii=False))
        return 0

    collected: list[str] = []
    seen: set[str] = set()

    def _collect(eid: str) -> None:
        if eid in seen or eid not in by_id:
            return
        seen.add(eid)
        e = by_id[eid]
        if e.get("parent_id"):
            _collect(e["parent_id"])
        for cid in e.get("chained_from") or []:
            _collect(cid)
        collected.append(eid)

    _collect(args.id)
    out = {
        "target_id": args.id,
        "lineage_entries": [by_id[eid] for eid in collected],
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def _cmd_add(args: argparse.Namespace) -> int:
    json_path = Path(args.json)
    data = _load_log(json_path)

    paper = data.setdefault("paper", {})
    if args.paper_title:
        paper["title"] = args.paper_title
    if args.doi:
        paper["doi"] = args.doi
    if args.arxiv_id:
        paper["arxiv_id"] = args.arxiv_id
    if args.local_pdf:
        paper["local_pdf"] = args.local_pdf
    if args.folder_name:
        paper["folder_name"] = args.folder_name

    raw_entry = _read_entry_input(args)
    entries = data.setdefault("entries", [])
    norm_entry = _validate_and_normalize_entry(raw_entry, entries)
    entries.append(norm_entry)
    data["updated_at"] = _utcnow_iso()

    _save_log(json_path, data)
    md_path, embedded_path = _sync_outputs(args, json_path, data)

    print(
        json.dumps(
            {
                "id": norm_entry["id"],
                "mode": norm_entry["mode"],
                "parent_id": norm_entry["parent_id"],
                "chained_from": norm_entry["chained_from"],
                "verdict": norm_entry["verdict"],
                "json_path": str(json_path),
                "md_path": str(md_path) if md_path else None,
                "embedded_in": str(embedded_path) if embedded_path else None,
            },
            indent=2,
        )
    )
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    json_path = Path(args.json)
    if not json_path.exists():
        print(f"Error: {json_path} does not exist.", file=sys.stderr)
        return 1
    data = _load_log(json_path)
    entries = data.setdefault("entries", [])
    idx = next((i for i, e in enumerate(entries) if e["id"] == args.id), None)
    if idx is None:
        print(f"Error: entry {args.id!r} not found.", file=sys.stderr)
        return 1

    raw_entry = _read_entry_input(args)
    # Preserve existing lineage/question if omitted in update payload
    merged = {
        "parent_id": entries[idx].get("parent_id"),
        "chained_from": entries[idx].get("chained_from", []),
        "chain_context": entries[idx].get("chain_context"),
        "question": entries[idx].get("question"),
        **raw_entry,
    }
    norm_entry = _validate_and_normalize_entry(merged, entries, allow_existing_id=args.id)
    entries[idx] = norm_entry
    data["updated_at"] = _utcnow_iso()

    _save_log(json_path, data)
    md_path, embedded_path = _sync_outputs(args, json_path, data)

    print(
        json.dumps(
            {
                "updated_id": norm_entry["id"],
                "mode": norm_entry["mode"],
                "verdict": norm_entry["verdict"],
                "json_path": str(json_path),
                "md_path": str(md_path) if md_path else None,
                "embedded_in": str(embedded_path) if embedded_path else None,
            },
            indent=2,
        )
    )
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    json_path = Path(args.json)
    if not json_path.exists():
        print(f"Error: {json_path} does not exist.", file=sys.stderr)
        return 1
    data = _load_log(json_path)
    _sync_outputs(args, json_path, data)
    print("Rendered deep dive Markdown successfully.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Log and render paper deep-dive Q&A trees and chains.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List existing deep-dive entries as a tree + chain map.")
    p_list.add_argument("--json", required=True, help="Path to deep_dives.json")
    p_list.set_defaults(func=_cmd_list)

    p_show = sub.add_parser("show", help="Show a specific deep-dive entry (optionally with ancestor & chain lineage).")
    p_show.add_argument("--json", required=True, help="Path to deep_dives.json")
    p_show.add_argument("--id", required=True, help="Entry ID (e.g., DD-1 or DD-1.1)")
    p_show.add_argument("--with-lineage", action="store_true", help="Include all ancestors and chained_from entries.")
    p_show.set_defaults(func=_cmd_show)

    p_add = sub.add_parser("add", help="Validate and append/nest/chain a new deep-dive entry and sync Markdown.")
    p_add.add_argument("--json", required=True, help="Path to deep_dives.json")
    p_add.add_argument("--entry-file", help="Path to JSON file containing the new entry")
    p_add.add_argument("--entry-json", help="Inline JSON string for the new entry")
    p_add.add_argument("--stdin", action="store_true", help="Read new entry JSON from stdin")
    p_add.add_argument("--md", help="Output path for standalone deep_dives.md (defaults to <json>.md)")
    p_add.add_argument("--no-md", action="store_true", help="Skip writing standalone deep_dives.md")
    p_add.add_argument("--embed-in", help="Insert or update `## Deep Dive` in-place inside a target Markdown file")
    p_add.add_argument("--paper-title", help="Paper title metadata")
    p_add.add_argument("--doi", help="Paper DOI metadata")
    p_add.add_argument("--arxiv-id", help="Paper arXiv ID metadata")
    p_add.add_argument("--local-pdf", help="Standardized local PDF filename")
    p_add.add_argument("--folder-name", help="Paper folder name under data/")
    p_add.set_defaults(func=_cmd_add)

    p_upd = sub.add_parser("update", help="Replace/refine an existing deep-dive entry by ID and re-render Markdown.")
    p_upd.add_argument("--json", required=True, help="Path to deep_dives.json")
    p_upd.add_argument("--id", required=True, help="Existing entry ID to update (e.g., DD-1)")
    p_upd.add_argument("--entry-file", help="Path to JSON file containing the updated entry")
    p_upd.add_argument("--entry-json", help="Inline JSON string for the updated entry")
    p_upd.add_argument("--stdin", action="store_true", help="Read updated entry JSON from stdin")
    p_upd.add_argument("--md", help="Output path for standalone deep_dives.md (defaults to <json>.md)")
    p_upd.add_argument("--no-md", action="store_true", help="Skip writing standalone deep_dives.md")
    p_upd.add_argument("--embed-in", help="Insert or update `## Deep Dive` in-place inside a target Markdown file")
    p_upd.set_defaults(func=_cmd_update)

    p_render = sub.add_parser("render", help="Re-render Markdown from an existing deep_dives.json.")
    p_render.add_argument("--json", required=True, help="Path to deep_dives.json")
    p_render.add_argument("--md", help="Output path for standalone deep_dives.md (defaults to <json>.md)")
    p_render.add_argument("--no-md", action="store_true", help="Skip writing standalone deep_dives.md")
    p_render.add_argument("--embed-in", help="Insert or update `## Deep Dive` in-place inside a target Markdown file")
    p_render.set_defaults(func=_cmd_render)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"Validation error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
