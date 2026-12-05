from __future__ import annotations

import base64
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.auth import (
    bootstrap_admin_if_needed,
    clear_session_cookie,
    generate_api_token,
    generate_invite_code,
    get_current_user,
    get_optional_user,
    hash_password,
    is_invite_valid,
    require_admin,
    set_session_cookie,
    verify_password,
)
from app.config import get_settings
from app.database import SessionLocal, get_db, init_db
from app.models import (
    AccessRule,
    Comment,
    GroupKey,
    Highlight,
    InviteCode,
    Note,
    Paper,
    PaperGroup,
    ReadProgress,
    SynthesisCorrection,
    User,
    UserPaperStatus,
)
from app.services.filename_utils import abbreviate_journal, build_local_pdf_filename
from app.services.gemini_synthesis import normalize_synthesis_output, synthesize_pdf_with_gemini
from app.services.metadata_lookup import (
    resolve_from_link_or_id,
    reverse_lookup_publication,
    try_download_open_access_pdf,
)
from app.services.pdf_figures import extract_figure_pages_png
from app.storage import figure_storage, paper_folder_name


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
TEMPLATE_DIR = APP_DIR / "templates"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        bootstrap_admin_if_needed(db)
    finally:
        db.close()
    yield


app = FastAPI(title="PaperTrack — Research Paper Hub", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Pydantic Request Schemas
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterRequest(BaseModel):
    email: str
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    invite_code: str


class CreateInviteRequest(BaseModel):
    label: str = ""
    max_uses: int = Field(default=1, ge=1, le=100)
    expires_days: int | None = Field(default=30, ge=1, le=365)


class CreateGroupKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    color: str = "#6366f1"


class UpdateGroupKeyRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    color: str | None = None


class HighlightCreateRequest(BaseModel):
    section_key: str = Field(default="summary", max_length=80)
    quote: str = Field(min_length=2, max_length=2000)
    color: str = Field(default="yellow", max_length=20)
    note: str = Field(default="", max_length=1000)


class ToggleReadBlockRequest(BaseModel):
    block_key: str = Field(min_length=1, max_length=160)
    read: bool | None = None


class BulkReadBlocksRequest(BaseModel):
    block_keys: list[str] = Field(default_factory=list)
    read: bool = True


class CorrectionUpsertRequest(BaseModel):
    field_path: str = Field(min_length=2, max_length=160)
    corrected_text: str = Field(min_length=1)
    original_text: str = ""


class IngestLinkRequest(BaseModel):
    url_or_id: str = Field(min_length=3)
    group_key_ids: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    reading_status: str = "to_read"


class ManualPaperRequest(BaseModel):
    title: str = Field(min_length=2)
    authors: list[dict[str, Any]] = Field(default_factory=list)
    institutions: list[str] = Field(default_factory=list)
    journal: str | None = None
    published_year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    publication_url: str | None = None
    paper_type: str = "hybrid"
    domain_tags: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    group_key_ids: list[str] = Field(default_factory=list)
    reading_status: str = "to_read"


class ImportSynthesisRequest(BaseModel):
    synthesis: dict[str, Any]
    publication_url: str | None = None
    group_key_ids: list[str] = Field(default_factory=list)
    group_key_names: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    reading_status: str = "to_read"
    figures_base64: dict[str, str] = Field(default_factory=dict)
    pdf_base64: str | None = None


class UpdatePaperRequest(BaseModel):
    title: str | None = None
    journal: str | None = None
    published_year: int | None = None
    doi: str | None = None
    publication_url: str | None = None
    reading_status: str | None = None
    paper_type: str | None = None
    domain_tags: list[str] | None = None
    topics: list[str] | None = None
    authors: list[dict[str, Any]] | None = None
    institutions: list[str] | None = None
    group_key_ids: list[str] | None = None


class NoteCreateRequest(BaseModel):
    title: str = Field(default="Study Notes", min_length=1, max_length=200)
    content_md: str = ""
    is_shared: bool = False


class NoteUpdateRequest(BaseModel):
    title: str | None = None
    content_md: str | None = None
    is_shared: bool | None = None


class CommentCreateRequest(BaseModel):
    section_ref: str = Field(default="General", max_length=80)
    quote: str | None = Field(default=None, max_length=2000)
    body_md: str = Field(min_length=1)
    parent_id: str | None = None


class DeepDiveCreateRequest(BaseModel):
    mode: str = Field(default="conceptual")
    parent_id: str | None = None
    chained_from: list[str] = Field(default_factory=list)
    chain_context: str | None = None
    question: str = Field(min_length=2)
    verdict: str | None = None
    answer: str = Field(min_length=1)
    paper_connection: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)
    searched_locations: list[str] = Field(default_factory=list)
    caveats_and_gaps: list[str] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    anchor_sections: list[str] = Field(default_factory=list)


class DeepDiveImportRequest(BaseModel):
    entries: list[dict[str, Any]] = Field(default_factory=list)
    merge: bool = False


class AccessRuleUpdateRequest(BaseModel):
    scope_type: str = Field(pattern="^(topic|group_key)$")
    scope_value: str = Field(min_length=1, max_length=200)
    display_label: str = Field(default="", max_length=200)
    is_restricted: bool = True
    allowed_user_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Serialization Helpers
# ---------------------------------------------------------------------------

def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        clean = (item or "").strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)
    return out


def _extract_institutions(authors: list[dict[str, Any]], extra: list[str] | None = None) -> list[str]:
    found: list[str] = list(extra or [])
    for a in authors or []:
        if isinstance(a, dict):
            for inst in a.get("institutions") or []:
                found.append(str(inst))
    return _dedupe(found)


def _serialize_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _serialize_group(
    group: GroupKey,
    paper_count: int | None = None,
    is_restricted: bool = False,
) -> dict[str, Any]:
    data = {
        "id": group.id,
        "name": group.name,
        "description": group.description,
        "color": group.color,
        "created_by": group.created_by,
        "created_by_name": group.creator.display_name if group.creator else "Unknown",
        "created_at": group.created_at.isoformat() if group.created_at else None,
        "is_restricted": is_restricted,
    }
    if paper_count is not None:
        data["paper_count"] = paper_count
    return data


def _load_restricted_rules(db: Session) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (restricted_groups_map, restricted_topics_map) mapping scope_value -> allowed user IDs."""
    rows = db.query(AccessRule).filter(AccessRule.is_restricted.is_(True)).all()
    restricted_groups: dict[str, set[str]] = {}
    restricted_topics: dict[str, set[str]] = {}
    for r in rows:
        allowed = {str(uid) for uid in (r.allowed_user_ids_json or []) if uid}
        if r.scope_type == "group_key":
            restricted_groups[r.scope_value] = allowed
        elif r.scope_type == "topic":
            restricted_topics[r.scope_value.strip().lower()] = allowed
    return restricted_groups, restricted_topics


def _can_user_access_group(user: User, group_id: str, restricted_groups: dict[str, set[str]]) -> bool:
    if user.role == "admin":
        return True
    if group_id not in restricted_groups:
        return True
    return user.id in restricted_groups[group_id]


def _can_user_access_topic(user: User, topic_name: str, restricted_topics: dict[str, set[str]]) -> bool:
    if user.role == "admin":
        return True
    key = (topic_name or "").strip().lower()
    if key not in restricted_topics:
        return True
    return user.id in restricted_topics[key]


def _can_user_access_paper(
    user: User,
    paper: Paper,
    restricted_groups: dict[str, set[str]],
    restricted_topics: dict[str, set[str]],
) -> bool:
    if user.role == "admin":
        return True
    for link in (paper.group_links or []):
        gid = link.group_key_id
        if gid in restricted_groups and user.id not in restricted_groups[gid]:
            return False
    for t in (paper.topics_json or []):
        tkey = str(t).strip().lower()
        if tkey in restricted_topics and user.id not in restricted_topics[tkey]:
            return False
    return True


def _require_paper_access(db: Session, user: User, paper_id: str) -> Paper:
    paper = (
        db.query(Paper)
        .options(joinedload(Paper.group_links))
        .filter(Paper.id == paper_id)
        .first()
    )
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found.")
    if user.role != "admin":
        rg, rt = _load_restricted_rules(db)
        if not _can_user_access_paper(user, paper, rg, rt):
            raise HTTPException(status_code=403, detail="You do not have permission to access this paper.")
    return paper


def _effective_reading_status(paper: Paper, viewer: User, status_map: dict[str, str] | None = None) -> str:
    if status_map is not None and paper.id in status_map:
        return status_map[paper.id]
    if paper.uploaded_by == viewer.id:
        return paper.reading_status or "to_read"
    return "to_read"


def _set_user_reading_status(db: Session, paper_id: str, user_id: str, status_val: str) -> None:
    row = (
        db.query(UserPaperStatus)
        .filter(UserPaperStatus.paper_id == paper_id, UserPaperStatus.user_id == user_id)
        .first()
    )
    if row:
        row.reading_status = status_val
    else:
        db.add(UserPaperStatus(paper_id=paper_id, user_id=user_id, reading_status=status_val))


_MD_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_MD_HR_RE = re.compile(r"^\s*(?:---+|\*\*\*+|___+)\s*$")


def _count_markdown_blocks(text: str | None) -> int:
    if not text or not str(text).strip():
        return 0
    lines = str(text).replace("\r\n", "\n").split("\n")
    count = 0
    in_para = False
    in_quote = False
    in_code = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            in_para = False
            in_quote = False
            continue
        if in_code:
            continue
        if not stripped:
            in_para = False
            in_quote = False
            continue
        if _MD_HEADING_RE.match(line) or _MD_HR_RE.match(line):
            in_para = False
            in_quote = False
            continue
        if _MD_LIST_RE.match(line):
            count += 1
            in_para = False
            in_quote = False
            continue
        if stripped.startswith(">"):
            if not in_quote:
                count += 1
                in_quote = True
            in_para = False
            continue
        if not in_para:
            count += 1
            in_para = True
            in_quote = False
    return count


def _compute_total_read_blocks(paper: Paper) -> int:
    syn = paper.synthesis_json
    if not syn or not isinstance(syn, dict):
        return 0
    cor_map = {c.field_path: c.corrected_text for c in (paper.corrections or [])}

    def field_blocks(path: str, val: Any, is_list: bool = False) -> int:
        if path in cor_map:
            return _count_markdown_blocks(cor_map[path])
        if is_list:
            if not isinstance(val, list):
                return 0
            return sum(1 for item in val if item and str(item).strip())
        return _count_markdown_blocks(val)

    total = 0
    ex = syn.get("executive_summary") or {}
    total += field_blocks("executive_summary.tldr", ex.get("tldr"))
    total += field_blocks("executive_summary.knowledge_gap", ex.get("knowledge_gap"))
    total += field_blocks("executive_summary.hypothesis", ex.get("hypothesis"))
    total += field_blocks("executive_summary.key_contributions", ex.get("key_contributions"), is_list=True)

    meth = syn.get("methodology") or {}
    exp = meth.get("experimental_and_ngs")
    if isinstance(exp, dict):
        total += field_blocks("methodology.experimental_and_ngs.model_systems_and_cohorts", exp.get("model_systems_and_cohorts"))
        total += field_blocks("methodology.experimental_and_ngs.assays_and_readouts", exp.get("assays_and_readouts"), is_list=True)
        total += field_blocks("methodology.experimental_and_ngs.ngs_and_bioinformatics_pipeline", exp.get("ngs_and_bioinformatics_pipeline"))
        total += field_blocks("methodology.experimental_and_ngs.controls_and_statistics", exp.get("controls_and_statistics"))

    comp = meth.get("computational_and_ml")
    if isinstance(comp, dict):
        total += field_blocks("methodology.computational_and_ml.task_formulation", comp.get("task_formulation"))
        total += field_blocks("methodology.computational_and_ml.architecture_and_representations", comp.get("architecture_and_representations"))
        total += field_blocks("methodology.computational_and_ml.training_objective_and_losses", comp.get("training_objective_and_losses"))
        total += field_blocks("methodology.computational_and_ml.datasets_and_leakage_controls", comp.get("datasets_and_leakage_controls"))
        total += field_blocks("methodology.computational_and_ml.baselines_and_metrics", comp.get("baselines_and_metrics"))

    crit = syn.get("critical_appraisal") or {}
    total += field_blocks("critical_appraisal.strengths", crit.get("strengths"), is_list=True)
    total += field_blocks("critical_appraisal.limitations_and_caveats", crit.get("limitations_and_caveats"), is_list=True)
    total += field_blocks("critical_appraisal.open_questions", crit.get("open_questions"), is_list=True)

    res = syn.get("resources") or {}
    for rkey in ("code_repos", "datasets_and_accessions", "model_weights", "key_references"):
        rval = res.get(rkey)
        if isinstance(rval, list):
            total += sum(1 for item in rval if item and str(item).strip())

    for idx, fig in enumerate(syn.get("figures_and_tables") or []):
        if not isinstance(fig, dict):
            continue
        total += field_blocks(f"figures_and_tables.{idx}.goal_and_takeaway", fig.get("goal_and_takeaway"))
        total += field_blocks(f"figures_and_tables.{idx}.experiment_design", fig.get("experiment_design"))
        total += field_blocks(f"figures_and_tables.{idx}.results", fig.get("results"))

    return total


def _load_paper_deep_dives(paper: Paper, db: Session | None = None) -> list[dict[str, Any]]:
    """Return deep dive entries for a paper, auto-reading local data/<folder>/deep_dives.json when present."""
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    local_entries = figure_storage.read_local_deep_dives(folder)
    if local_entries is not None:
        if db is not None and local_entries != (paper.deep_dives_json or []):
            paper.deep_dives_json = local_entries
            db.commit()
        return local_entries
    return list(paper.deep_dives_json or [])


def _next_deep_dive_id(entries: list[dict[str, Any]], parent_id: str | None) -> str:
    existing_ids = {str(e.get("id", "")) for e in entries}
    if parent_id:
        prefix = f"{parent_id}."
        n = 1
        while f"{prefix}{n}" in existing_ids:
            n += 1
        return f"{prefix}{n}"
    n = 1
    while f"DD-{n}" in existing_ids:
        n += 1
    return f"DD-{n}"


def _save_paper_deep_dives(db: Session, paper: Paper, entries: list[dict[str, Any]]) -> None:
    paper.deep_dives_json = entries
    db.commit()
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    figure_storage.write_local_deep_dives(
        folder,
        paper_title=paper.title,
        doi=paper.doi,
        local_pdf=paper.suggested_local_filename or None,
        entries=entries,
    )


def _serialize_paper_summary(
    paper: Paper,
    viewer: User | None = None,
    status_map: dict[str, str] | None = None,
    read_counts_map: dict[str, int] | None = None,
    deep_dives: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    synthesis = paper.synthesis_json or {}
    tldr = (synthesis.get("executive_summary") or {}).get("tldr") or ""
    fig_count = len(synthesis.get("figures_and_tables") or [])
    r_status = _effective_reading_status(paper, viewer, status_map) if viewer else paper.reading_status
    dd_list = deep_dives if deep_dives is not None else _load_paper_deep_dives(paper)

    read_count = int((read_counts_map or {}).get(paper.id, 0))
    total_count = _compute_total_read_blocks(paper)
    if read_count > total_count:
        total_count = read_count
    percent = round((read_count / total_count) * 100) if total_count > 0 else 0
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    has_pdf = bool(getattr(paper, "has_pdf", False)) or (
        not get_settings().use_supabase_storage and figure_storage.local_pdf_path(folder).exists()
    )

    return {
        "id": paper.id,
        "title": paper.title,
        "authors": paper.authors_json or [],
        "institutions": paper.institutions_json or [],
        "journal": paper.journal,
        "journal_abbreviation": paper.journal_abbreviation,
        "published_year": paper.published_year,
        "doi": paper.doi,
        "arxiv_id": paper.arxiv_id,
        "biorxiv_id": paper.biorxiv_id,
        "publication_url": paper.publication_url,
        "paper_code": folder,
        "suggested_local_filename": paper.suggested_local_filename,
        "paper_type": paper.paper_type,
        "domain_tags": paper.domain_tags_json or [],
        "topics": paper.topics_json or [],
        "reading_status": r_status,
        "read_progress": {
            "read_count": read_count,
            "total_count": total_count,
            "percent": percent,
        },
        "has_pdf": has_pdf,
        "ingestion_status": paper.ingestion_status,
        "ingestion_message": paper.ingestion_message,
        "tldr": tldr,
        "figure_count": fig_count,
        "deep_dive_count": len(dd_list),
        "comment_count": len(paper.comments) if paper.comments is not None else 0,
        "group_keys": [
            {
                "id": link.group_key.id,
                "name": link.group_key.name,
                "color": link.group_key.color,
                "added_by_name": link.adder.display_name if link.adder else None,
            }
            for link in (paper.group_links or [])
            if link.group_key
        ],
        "uploaded_by": paper.uploaded_by,
        "uploaded_by_name": paper.uploader.display_name if paper.uploader else "Unknown",
        "created_at": paper.created_at.isoformat() if paper.created_at else None,
        "updated_at": paper.updated_at.isoformat() if paper.updated_at else None,
    }


def _serialize_paper_detail(
    paper: Paper,
    viewer: User,
    read_blocks: list[str] | None = None,
    status_map: dict[str, str] | None = None,
    deep_dives: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    dd_list = deep_dives if deep_dives is not None else _load_paper_deep_dives(paper)
    rb_list = read_blocks if read_blocks is not None else []
    base = _serialize_paper_summary(
        paper,
        viewer=viewer,
        status_map=status_map,
        read_counts_map={paper.id: len(rb_list)},
        deep_dives=dd_list,
    )
    visible_notes = [
        {
            "id": n.id,
            "paper_id": n.paper_id,
            "user_id": n.user_id,
            "author_name": n.author.display_name if n.author else "Unknown",
            "title": n.title,
            "content_md": n.content_md,
            "is_shared": n.is_shared,
            "can_edit": n.user_id == viewer.id or viewer.role == "admin",
            "created_at": n.created_at.isoformat() if n.created_at else None,
            "updated_at": n.updated_at.isoformat() if n.updated_at else None,
        }
        for n in (paper.notes or [])
        if n.is_shared or n.user_id == viewer.id
    ]
    comments = [
        {
            "id": c.id,
            "paper_id": c.paper_id,
            "parent_id": c.parent_id,
            "user_id": c.user_id,
            "author_name": c.author.display_name if c.author else "Unknown",
            "section_ref": c.section_ref,
            "quote": c.quote,
            "body_md": c.body_md,
            "can_delete": c.user_id == viewer.id or viewer.role == "admin",
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in (paper.comments or [])
    ]
    highlights = [
        {
            "id": h.id,
            "paper_id": h.paper_id,
            "user_id": h.user_id,
            "author_name": h.author.display_name if h.author else "Unknown",
            "section_key": h.section_key,
            "quote": h.quote,
            "color": h.color,
            "note": h.note,
            "can_delete": h.user_id == viewer.id,
            "created_at": h.created_at.isoformat() if h.created_at else None,
        }
        for h in (paper.highlights or [])
        if h.user_id == viewer.id
    ]
    corrections_map = {
        cor.field_path: {
            "id": cor.id,
            "field_path": cor.field_path,
            "user_id": cor.user_id,
            "author_name": cor.author.display_name if cor.author else "Unknown",
            "original_text": cor.original_text,
            "corrected_text": cor.corrected_text,
            "can_revert": cor.user_id == viewer.id or viewer.role == "admin",
            "updated_at": cor.updated_at.isoformat() if cor.updated_at else None,
        }
        for cor in (paper.corrections or [])
    }
    base.update(
        {
            "synthesis": paper.synthesis_json,
            "deep_dives": dd_list,
            "corrections": corrections_map,
            "notes": visible_notes,
            "comments": comments,
            "highlights": highlights,
            "read_blocks": rb_list,
            "has_local_pdf": base["has_pdf"],
            "can_delete": paper.uploaded_by == viewer.id or viewer.role == "admin",
        }
    )
    return base


def _sync_paper_groups(db: Session, paper: Paper, group_key_ids: list[str], actor: User) -> None:
    target_ids = set(group_key_ids)
    existing_map = {link.group_key_id: link for link in paper.group_links}

    for gid, link in list(existing_map.items()):
        if gid not in target_ids:
            db.delete(link)

    if target_ids:
        valid_groups = db.query(GroupKey).filter(GroupKey.id.in_(target_ids)).all()
        for grp in valid_groups:
            if grp.id not in existing_map:
                db.add(PaperGroup(paper_id=paper.id, group_key_id=grp.id, added_by=actor.id))


def _sync_comments_file(db: Session, paper: Paper) -> None:
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    rows = (
        db.query(Comment)
        .options(joinedload(Comment.author))
        .filter(Comment.paper_id == paper.id)
        .order_by(Comment.created_at.asc())
        .all()
    )
    serialized = [
        {
            "id": c.id,
            "parent_id": c.parent_id,
            "author_name": c.author.display_name if c.author else "Unknown",
            "section_ref": c.section_ref,
            "quote": c.quote,
            "body_md": c.body_md,
            "created_at": c.created_at.strftime("%Y-%m-%d %H:%M UTC") if c.created_at else "",
        }
        for c in rows
    ]
    figure_storage.sync_comments_markdown(
        folder,
        paper_title=paper.title,
        doi=paper.doi,
        comments=serialized,
    )


async def _apply_pdf_breakdown(
    db: Session,
    paper: Paper,
    pdf_bytes: bytes,
    filename_hint: str,
    known_hint: dict[str, Any] | None = None,
) -> None:
    """Process PDF bytes with Gemini + pypdfium2 figure extraction.

    In local mode, saves PDF under data/<folder>/<folder>.pdf and figures under data/<folder>/figures/.
    In cloud mode (Supabase Storage), raw PDFs are never persisted and are discarded immediately.
    """
    old_folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    synthesis = await synthesize_pdf_with_gemini(
        pdf_bytes,
        filename_hint=filename_hint,
        known_metadata_hint=known_hint,
    )
    meta = synthesis.get("metadata") or {}

    # Reverse-lookup canonical publication link if missing or from local PDF
    ext_meta = await reverse_lookup_publication(
        doi=meta.get("doi") or paper.doi,
        arxiv_id=meta.get("arxiv_id") or paper.arxiv_id,
        title=meta.get("title") or paper.title,
    )

    # Merge extracted + verified external metadata (preferring PDF for full affiliation fidelity)
    title = (meta.get("title") or "").strip() or (ext_meta.title if ext_meta else paper.title)
    authors = meta.get("authors") or (ext_meta.authors if ext_meta else []) or paper.authors_json or []
    institutions = _extract_institutions(
        authors, (ext_meta.institutions if ext_meta else []) + (paper.institutions_json or [])
    )
    journal = meta.get("journal") or (ext_meta.journal if ext_meta else None) or paper.journal
    journal_abbr = meta.get("journal_abbreviation") or abbreviate_journal(journal)
    year = meta.get("year") or (ext_meta.published_year if ext_meta else None) or paper.published_year
    doi = meta.get("doi") or (ext_meta.doi if ext_meta else None) or paper.doi
    arxiv_id = meta.get("arxiv_id") or (ext_meta.arxiv_id if ext_meta else None) or paper.arxiv_id
    biorxiv_id = meta.get("biorxiv_id") or (ext_meta.biorxiv_id if ext_meta else None) or paper.biorxiv_id
    pub_url = (
        paper.publication_url
        or (ext_meta.publication_url if ext_meta else None)
        or (f"https://doi.org/{doi}" if doi else None)
        or (f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else None)
    )

    local_filename = build_local_pdf_filename(
        year=year,
        journal=journal,
        authors=authors,
        title=title,
        journal_abbreviation=journal_abbr,
    )
    meta["suggested_local_filename"] = local_filename
    meta["journal_abbreviation"] = journal_abbr
    if pub_url:
        meta["publication_url"] = pub_url

    new_folder = paper_folder_name(local_filename, paper.id)
    if old_folder != new_folder:
        figure_storage.rename_paper_folder(old_folder, new_folder)
    await figure_storage.save_pdf(paper.id, pdf_bytes, folder_name=new_folder)
    paper.has_pdf = True

    # Extract figure/table PNGs from in-memory PDF and store in per-paper figures/ (or private cloud bucket)
    figures_list = synthesis.get("figures_and_tables") or []
    if figures_list:
        try:
            rendered = extract_figure_pages_png(pdf_bytes, figures_list, scale=2.0)
            for fig in figures_list:
                pending = fig.pop("_pending_filename", None)
                if pending and pending in rendered:
                    fig["image_url"] = await figure_storage.save_png(
                        paper.id, pending, rendered[pending], folder_name=new_folder
                    )
        except Exception as exc:
            # Never fail the entire breakdown if one page cannot be rasterized
            paper.ingestion_message = f"Breakdown ready (figure render note: {exc})"

    paper.title = title or paper.title
    paper.authors_json = authors
    paper.institutions_json = institutions
    paper.journal = journal
    paper.journal_abbreviation = journal_abbr
    paper.published_year = year
    paper.doi = doi
    paper.arxiv_id = arxiv_id
    paper.biorxiv_id = biorxiv_id
    paper.publication_url = pub_url
    paper.suggested_local_filename = local_filename
    paper.paper_type = meta.get("paper_type") or paper.paper_type or "hybrid"
    paper.domain_tags_json = _dedupe((paper.domain_tags_json or []) + (meta.get("domain_tags") or []))
    paper.topics_json = _dedupe((paper.topics_json or []) + (meta.get("suggested_topics") or []))
    paper.synthesis_json = synthesis
    paper.ingestion_status = "ready"
    if not paper.ingestion_message:
        paper.ingestion_message = "Structured breakdown and figures extracted."
    db.commit()
    _sync_comments_file(db, paper)


# ---------------------------------------------------------------------------
# Auth Routes
# ---------------------------------------------------------------------------

@app.get("/api/auth/me")
def api_me(user: User | None = Depends(get_optional_user)):
    settings = get_settings()
    if not user:
        return {
            "authenticated": False,
            "app_name": settings.app_name,
        }
    return {
        "authenticated": True,
        "app_name": settings.app_name,
        "user": _serialize_user(user),
        "gemini_configured": bool(settings.gemini_api_key.strip()),
        "storage_mode": "supabase" if settings.use_supabase_storage else "local",
    }


@app.post("/api/auth/login")
def api_login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    set_session_cookie(response, user.id)
    return {"ok": True, "user": _serialize_user(user)}


@app.post("/api/auth/register")
def api_register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)):
    code_clean = payload.invite_code.strip()
    invite = db.query(InviteCode).filter(InviteCode.code == code_clean).first()
    valid, reason = is_invite_valid(invite)
    if not valid:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)

    email = payload.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")

    user = User(
        email=email,
        display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password),
        role="member",
        api_token=generate_api_token(),
    )
    invite.use_count += 1
    db.add(user)
    db.commit()
    db.refresh(user)
    set_session_cookie(response, user.id)
    return {"ok": True, "user": _serialize_user(user)}


@app.post("/api/auth/logout")
def api_logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@app.post("/api/auth/token")
def api_get_or_rotate_token(
    rotate: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if rotate or not user.api_token:
        user.api_token = generate_api_token()
        db.commit()
    return {"api_token": user.api_token}


# ---------------------------------------------------------------------------
# Admin Invite & Member Routes
# ---------------------------------------------------------------------------

@app.get("/api/admin/invites")
def api_list_invites(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    invites = (
        db.query(InviteCode)
        .options(joinedload(InviteCode.creator))
        .order_by(InviteCode.created_at.desc())
        .all()
    )
    out = []
    for inv in invites:
        valid, reason = is_invite_valid(inv)
        out.append(
            {
                "id": inv.id,
                "code": inv.code,
                "label": inv.label,
                "max_uses": inv.max_uses,
                "use_count": inv.use_count,
                "is_revoked": inv.is_revoked,
                "is_valid": valid,
                "status_reason": reason or "Active",
                "expires_at": inv.expires_at.isoformat() if inv.expires_at else None,
                "created_by_name": inv.creator.display_name if inv.creator else "Admin",
                "created_at": inv.created_at.isoformat() if inv.created_at else None,
            }
        )
    return {"invites": out}


@app.post("/api/admin/invites")
def api_create_invite(
    payload: CreateInviteRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=payload.expires_days)
        if payload.expires_days
        else None
    )
    inv = InviteCode(
        code=generate_invite_code(),
        label=payload.label.strip(),
        max_uses=payload.max_uses,
        expires_at=expires_at,
        created_by=admin.id,
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)
    return {
        "invite": {
            "id": inv.id,
            "code": inv.code,
            "label": inv.label,
            "max_uses": inv.max_uses,
            "use_count": inv.use_count,
            "expires_at": inv.expires_at.isoformat() if inv.expires_at else None,
        }
    }


@app.post("/api/admin/invites/{invite_id}/revoke")
def api_revoke_invite(
    invite_id: str,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    inv = db.query(InviteCode).filter(InviteCode.id == invite_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invite code not found.")
    inv.is_revoked = True
    db.commit()
    return {"ok": True}


@app.get("/api/admin/users")
def api_list_users(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.created_at.asc()).all()
    paper_counts = dict(db.query(Paper.uploaded_by, func.count(Paper.id)).group_by(Paper.uploaded_by).all())
    comment_counts = dict(db.query(Comment.user_id, func.count(Comment.id)).group_by(Comment.user_id).all())
    return {
        "users": [
            {
                **_serialize_user(u),
                "paper_count": paper_counts.get(u.id, 0),
                "comment_count": comment_counts.get(u.id, 0),
            }
            for u in users
        ]
    }


@app.get("/api/admin/permissions")
def api_admin_get_permissions(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    members = db.query(User).filter(User.role != "admin").order_by(User.display_name.asc()).all()
    all_groups = db.query(GroupKey).order_by(GroupKey.name.asc()).all()
    all_papers = db.query(Paper).options(joinedload(Paper.group_links)).all()
    rules = db.query(AccessRule).all()

    rule_map: dict[tuple[str, str], AccessRule] = {
        (r.scope_type, r.scope_value): r for r in rules
    }

    group_counts: dict[str, int] = {}
    topic_counts: dict[str, int] = {}
    topic_labels: dict[str, str] = {}
    for p in all_papers:
        for link in (p.group_links or []):
            group_counts[link.group_key_id] = group_counts.get(link.group_key_id, 0) + 1
        seen_t: set[str] = set()
        for t in (p.topics_json or []):
            clean = str(t).strip()
            low = clean.lower()
            if clean and low not in seen_t:
                seen_t.add(low)
                topic_counts[low] = topic_counts.get(low, 0) + 1
                topic_labels.setdefault(low, clean)

    # Also include any topic that has an existing rule even if 0 papers currently use it
    for r in rules:
        if r.scope_type == "topic" and r.scope_value not in topic_labels:
            topic_labels[r.scope_value] = r.display_label or r.scope_value
            topic_counts.setdefault(r.scope_value, 0)

    group_perms = []
    for g in all_groups:
        rule = rule_map.get(("group_key", g.id))
        group_perms.append(
            {
                "scope_type": "group_key",
                "scope_value": g.id,
                "display_label": g.name,
                "color": g.color,
                "paper_count": group_counts.get(g.id, 0),
                "is_restricted": bool(rule and rule.is_restricted),
                "allowed_user_ids": list(rule.allowed_user_ids_json or []) if rule else [],
            }
        )

    topic_perms = []
    for low in sorted(topic_labels.keys(), key=lambda k: topic_labels[k].lower()):
        rule = rule_map.get(("topic", low))
        topic_perms.append(
            {
                "scope_type": "topic",
                "scope_value": low,
                "display_label": topic_labels[low],
                "paper_count": topic_counts.get(low, 0),
                "is_restricted": bool(rule and rule.is_restricted),
                "allowed_user_ids": list(rule.allowed_user_ids_json or []) if rule else [],
            }
        )

    return {
        "members": [_serialize_user(m) for m in members],
        "group_keys": group_perms,
        "topics": topic_perms,
    }


@app.put("/api/admin/permissions")
def api_admin_set_permission(
    payload: AccessRuleUpdateRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    scope_type = payload.scope_type.strip()
    raw_val = payload.scope_value.strip()
    scope_val = raw_val.lower() if scope_type == "topic" else raw_val
    label = (payload.display_label or raw_val).strip()

    existing = (
        db.query(AccessRule)
        .filter(AccessRule.scope_type == scope_type, AccessRule.scope_value == scope_val)
        .first()
    )

    if not payload.is_restricted:
        if existing:
            db.delete(existing)
            db.commit()
        return {
            "rule": {
                "scope_type": scope_type,
                "scope_value": scope_val,
                "display_label": label,
                "is_restricted": False,
                "allowed_user_ids": [],
            }
        }

    # Filter to valid user IDs
    valid_ids = {
        uid for (uid,) in db.query(User.id).filter(User.id.in_(payload.allowed_user_ids or [])).all()
    }
    clean_allowed = sorted(valid_ids)

    if existing:
        existing.is_restricted = True
        existing.display_label = label
        existing.allowed_user_ids_json = clean_allowed
        existing.updated_by = admin.id
        rule = existing
    else:
        rule = AccessRule(
            scope_type=scope_type,
            scope_value=scope_val,
            display_label=label,
            is_restricted=True,
            allowed_user_ids_json=clean_allowed,
            updated_by=admin.id,
        )
        db.add(rule)
    db.commit()
    db.refresh(rule)
    return {
        "rule": {
            "scope_type": rule.scope_type,
            "scope_value": rule.scope_value,
            "display_label": rule.display_label,
            "is_restricted": rule.is_restricted,
            "allowed_user_ids": list(rule.allowed_user_ids_json or []),
        }
    }


# ---------------------------------------------------------------------------
# Custom Group Keys (Project / Interest Groups)
# ---------------------------------------------------------------------------

@app.get("/api/groups")
def api_list_groups(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    restricted_groups, _ = _load_restricted_rules(db)
    groups = db.query(GroupKey).options(joinedload(GroupKey.creator)).order_by(GroupKey.name.asc()).all()
    counts = dict(
        db.query(PaperGroup.group_key_id, func.count(PaperGroup.paper_id))
        .group_by(PaperGroup.group_key_id)
        .all()
    )
    visible = [g for g in groups if _can_user_access_group(user, g.id, restricted_groups)]
    return {
        "groups": [
            _serialize_group(g, counts.get(g.id, 0), is_restricted=(g.id in restricted_groups))
            for g in visible
        ]
    }


@app.post("/api/groups")
def api_create_group(
    payload: CreateGroupKeyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_name = re.sub(r"\s+", " ", payload.name.strip())
    existing = db.query(GroupKey).filter(func.lower(GroupKey.name) == clean_name.lower()).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"Group key '{clean_name}' already exists.")
    grp = GroupKey(
        name=clean_name,
        description=payload.description.strip(),
        color=payload.color.strip() or "#6366f1",
        created_by=user.id,
    )
    db.add(grp)
    db.commit()
    db.refresh(grp)
    return {"group": _serialize_group(grp, 0)}


@app.patch("/api/groups/{group_id}")
def api_update_group(
    group_id: str,
    payload: UpdateGroupKeyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    grp = db.query(GroupKey).options(joinedload(GroupKey.creator)).filter(GroupKey.id == group_id).first()
    if not grp:
        raise HTTPException(status_code=404, detail="Group key not found.")
    if grp.created_by != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the creator or an admin can edit this group key.")

    if payload.name is not None:
        clean_name = re.sub(r"\s+", " ", payload.name.strip())
        conflict = (
            db.query(GroupKey)
            .filter(func.lower(GroupKey.name) == clean_name.lower(), GroupKey.id != grp.id)
            .first()
        )
        if conflict:
            raise HTTPException(status_code=409, detail=f"Group key '{clean_name}' already exists.")
        grp.name = clean_name
    if payload.description is not None:
        grp.description = payload.description.strip()
    if payload.color is not None and payload.color.strip():
        grp.color = payload.color.strip()

    db.commit()
    db.refresh(grp)
    cnt = db.query(func.count(PaperGroup.paper_id)).filter(PaperGroup.group_key_id == grp.id).scalar() or 0
    return {"group": _serialize_group(grp, cnt)}


@app.delete("/api/groups/{group_id}")
def api_delete_group(
    group_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    grp = db.query(GroupKey).filter(GroupKey.id == group_id).first()
    if not grp:
        raise HTTPException(status_code=404, detail="Group key not found.")
    if grp.created_by != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the creator or an admin can delete this group key.")
    db.delete(grp)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Papers Library & Detail
# ---------------------------------------------------------------------------

@app.get("/api/papers")
def api_list_papers(
    q: str = Query(default=""),
    group_key: str = Query(default=""),
    topic: str = Query(default=""),
    domain: str = Query(default=""),
    journal: str = Query(default=""),
    author: str = Query(default=""),
    institution: str = Query(default=""),
    uploaded_by: str = Query(default=""),
    reading_status: str = Query(default=""),
    sort: str = Query(default="newest"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    all_papers = (
        db.query(Paper)
        .options(
            joinedload(Paper.uploader),
            joinedload(Paper.group_links).joinedload(PaperGroup.group_key),
            joinedload(Paper.group_links).joinedload(PaperGroup.adder),
            joinedload(Paper.comments),
            joinedload(Paper.notes),
            joinedload(Paper.corrections),
        )
        .order_by(Paper.created_at.desc())
        .all()
    )

    restricted_groups, restricted_topics = _load_restricted_rules(db)
    papers = [p for p in all_papers if _can_user_access_paper(user, p, restricted_groups, restricted_topics)]

    # Build library-wide facets strictly from papers visible to this user
    topics_set: set[str] = set()
    domains_set: set[str] = set()
    journals_set: set[str] = set()
    institutions_set: set[str] = set()
    authors_set: set[str] = set()
    uploaders_map: dict[str, str] = {}
    visible_g_counts: dict[str, int] = {}

    for p in papers:
        for link in (p.group_links or []):
            if link.group_key:
                visible_g_counts[link.group_key.id] = visible_g_counts.get(link.group_key.id, 0) + 1
        for t in p.topics_json or []:
            topics_set.add(str(t))
        for d in p.domain_tags_json or []:
            domains_set.add(str(d))
        if p.journal:
            journals_set.add(p.journal)
        for inst in p.institutions_json or []:
            institutions_set.add(str(inst))
        for a in p.authors_json or []:
            if isinstance(a, dict) and a.get("name"):
                authors_set.add(str(a["name"]))
        if p.uploader:
            uploaders_map[p.uploader.id] = p.uploader.display_name

    user_status_rows = (
        db.query(UserPaperStatus.paper_id, UserPaperStatus.reading_status)
        .filter(UserPaperStatus.user_id == user.id)
        .all()
    )
    user_status_map = dict(user_status_rows)

    read_count_rows = (
        db.query(ReadProgress.paper_id, func.count(ReadProgress.id))
        .filter(ReadProgress.user_id == user.id)
        .group_by(ReadProgress.paper_id)
        .all()
    )
    read_counts_map = {pid: int(cnt) for pid, cnt in read_count_rows}

    deep_dives_by_paper = {p.id: _load_paper_deep_dives(p, db=db) for p in papers}

    # Apply filters in Python for seamless JSON array + full-text matching across SQLite & Postgres
    q_low = q.strip().lower()
    filtered: list[Paper] = []
    for p in papers:
        if group_key:
            g_ids = {l.group_key.id for l in p.group_links if l.group_key}
            g_names = {l.group_key.name.lower() for l in p.group_links if l.group_key}
            if group_key not in g_ids and group_key.lower() not in g_names:
                continue
        if topic and topic.lower() not in {str(t).lower() for t in (p.topics_json or [])}:
            continue
        if domain and domain.lower() not in {str(d).lower() for d in (p.domain_tags_json or [])}:
            continue
        if journal and (p.journal or "").lower() != journal.lower():
            continue
        if author:
            a_q = author.strip().lower()
            author_names = [
                str(a.get("name", "")).lower() for a in (p.authors_json or []) if isinstance(a, dict)
            ]
            if not any(a_q == nm or a_q in nm for nm in author_names):
                continue
        if institution and institution.lower() not in {str(i).lower() for i in (p.institutions_json or [])}:
            continue
        if uploaded_by and p.uploaded_by != uploaded_by:
            continue
        if reading_status and _effective_reading_status(p, user, user_status_map) != reading_status:
            continue

        if q_low:
            syn = p.synthesis_json or {}
            tldr = (syn.get("executive_summary") or {}).get("tldr") or ""
            notes_blob = " ".join(
                f"{n.title} {n.content_md}"
                for n in (p.notes or [])
                if n.is_shared or n.user_id == user.id
            )
            dd_blob = " ".join(
                f"{d.get('question', '')} {d.get('answer', '')}"
                for d in deep_dives_by_paper.get(p.id, [])
                if isinstance(d, dict)
            )
            haystack = " ".join(
                [
                    p.title or "",
                    p.journal or "",
                    p.doi or "",
                    p.suggested_local_filename or "",
                    tldr,
                    " ".join(str(x) for x in (p.topics_json or [])),
                    " ".join(str(x) for x in (p.domain_tags_json or [])),
                    " ".join(str(x) for x in (p.institutions_json or [])),
                    " ".join(
                        str(a.get("name", "")) for a in (p.authors_json or []) if isinstance(a, dict)
                    ),
                    " ".join(l.group_key.name for l in p.group_links if l.group_key),
                    notes_blob,
                    dd_blob,
                ]
            ).lower()
            if q_low not in haystack:
                continue

        filtered.append(p)

    if sort == "year_desc":
        filtered.sort(key=lambda x: (x.published_year or 0, x.created_at), reverse=True)
    elif sort == "title":
        filtered.sort(key=lambda x: (x.title or "").lower())

    all_groups = db.query(GroupKey).options(joinedload(GroupKey.creator)).order_by(GroupKey.name.asc()).all()
    visible_groups = [g for g in all_groups if _can_user_access_group(user, g.id, restricted_groups)]

    return {
        "papers": [
            _serialize_paper_summary(
                p,
                viewer=user,
                status_map=user_status_map,
                read_counts_map=read_counts_map,
                deep_dives=deep_dives_by_paper.get(p.id, []),
            )
            for p in filtered
        ],
        "total_in_library": len(papers),
        "facets": {
            "group_keys": [
                _serialize_group(g, visible_g_counts.get(g.id, 0), is_restricted=(g.id in restricted_groups))
                for g in visible_groups
            ],
            "topics": sorted(topics_set),
            "restricted_topics": sorted(restricted_topics.keys()) if user.role == "admin" else [],
            "domains": sorted(domains_set),
            "journals": sorted(journals_set),
            "institutions": sorted(institutions_set),
            "authors": sorted(authors_set),
            "uploaders": [{"id": uid, "name": name} for uid, name in sorted(uploaders_map.items(), key=lambda x: x[1])],
        },
    }


@app.get("/api/papers/{paper_id}")
def api_get_paper(
    paper_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = (
        db.query(Paper)
        .options(
            joinedload(Paper.uploader),
            joinedload(Paper.group_links).joinedload(PaperGroup.group_key),
            joinedload(Paper.group_links).joinedload(PaperGroup.adder),
            joinedload(Paper.notes).joinedload(Note.author),
            joinedload(Paper.comments).joinedload(Comment.author),
            joinedload(Paper.highlights).joinedload(Highlight.author),
            joinedload(Paper.corrections).joinedload(SynthesisCorrection.author),
        )
        .filter(Paper.id == paper_id)
        .first()
    )
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found.")
    if user.role != "admin":
        rg, rt = _load_restricted_rules(db)
        if not _can_user_access_paper(user, paper, rg, rt):
            raise HTTPException(status_code=403, detail="You do not have permission to view this paper.")
    read_rows = (
        db.query(ReadProgress.block_key)
        .filter(ReadProgress.paper_id == paper.id, ReadProgress.user_id == user.id)
        .all()
    )
    read_blocks = [r[0] for r in read_rows]
    st_row = (
        db.query(UserPaperStatus)
        .filter(UserPaperStatus.paper_id == paper.id, UserPaperStatus.user_id == user.id)
        .first()
    )
    status_map = {paper.id: st_row.reading_status} if st_row else {}
    dd_list = _load_paper_deep_dives(paper, db=db)
    return {
        "paper": _serialize_paper_detail(
            paper,
            user,
            read_blocks=read_blocks,
            status_map=status_map,
            deep_dives=dd_list,
        )
    }


# ---------------------------------------------------------------------------
# Ingestion Routes (Link Auto-Download, Ephemeral Local PDF, CLI Sync, Manual)
# ---------------------------------------------------------------------------

@app.post("/api/papers/ingest/link")
async def api_ingest_link(
    payload: IngestLinkRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    resolved = await resolve_from_link_or_id(payload.url_or_id)

    paper = Paper(
        title=resolved.title or payload.url_or_id.strip(),
        authors_json=resolved.authors,
        institutions_json=resolved.institutions,
        journal=resolved.journal,
        journal_abbreviation=resolved.journal_abbreviation,
        published_year=resolved.published_year,
        doi=resolved.doi,
        arxiv_id=resolved.arxiv_id,
        biorxiv_id=resolved.biorxiv_id,
        publication_url=resolved.publication_url,
        suggested_local_filename=resolved.suggested_local_filename,
        topics_json=_dedupe(payload.topics),
        reading_status=payload.reading_status,
        ingestion_status="needs_pdf",
        uploaded_by=user.id,
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)

    if payload.group_key_ids:
        _sync_paper_groups(db, paper, payload.group_key_ids, user)
        db.commit()

    # Attempt automatic open-access PDF download strictly in memory
    pdf_bytes, dl_msg = await try_download_open_access_pdf(resolved.oa_pdf_urls)
    if pdf_bytes:
        settings = get_settings()
        if settings.gemini_api_key.strip():
            try:
                await _apply_pdf_breakdown(
                    db,
                    paper,
                    pdf_bytes,
                    filename_hint=paper.suggested_local_filename or "paper.pdf",
                    known_hint={
                        "title": resolved.title,
                        "doi": resolved.doi,
                        "arxiv_id": resolved.arxiv_id,
                        "journal": resolved.journal,
                        "year": resolved.published_year,
                        "publication_url": resolved.publication_url,
                    },
                )
            except Exception as exc:
                paper.ingestion_status = "needs_pdf"
                paper.ingestion_message = f"Open-access PDF fetched, but Gemini synthesis failed: {exc}"
                db.commit()
        else:
            paper.ingestion_status = "needs_pdf"
            paper.ingestion_message = (
                f"{dl_msg} However, GEMINI_API_KEY is not set on the server yet—configure GEMINI_API_KEY "
                "or run the local CLI sync to generate the structured breakdown."
            )
            db.commit()
    else:
        paper.ingestion_status = "needs_pdf"
        paper.ingestion_message = dl_msg
        db.commit()

    return api_get_paper(paper.id, user=user, db=db)


@app.post("/api/papers/ingest/pdf")
async def api_ingest_pdf(
    file: UploadFile = File(...),
    paper_id: str | None = Form(default=None),
    group_key_ids_json: str = Form(default="[]"),
    topics_json: str = Form(default="[]"),
    reading_status: str = Form(default="to_read"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    pdf_bytes = await file.read()
    settings = get_settings()
    if len(pdf_bytes) > settings.max_pdf_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds max size ({settings.max_pdf_bytes // (1024 * 1024)} MB).",
        )
    if pdf_bytes[:5] != b"%PDF-":
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")

    try:
        group_key_ids = json.loads(group_key_ids_json) if group_key_ids_json else []
        extra_topics = json.loads(topics_json) if topics_json else []
    except json.JSONDecodeError:
        group_key_ids, extra_topics = [], []

    if paper_id:
        paper = db.query(Paper).filter(Paper.id == paper_id).first()
        if not paper:
            raise HTTPException(status_code=404, detail="Target paper not found.")
    else:
        fallback_title = (file.filename or "Uploaded Paper").rsplit(".", 1)[0]
        paper = Paper(
            title=fallback_title,
            topics_json=_dedupe(extra_topics),
            reading_status=reading_status,
            ingestion_status="needs_pdf",
            uploaded_by=user.id,
        )
        db.add(paper)
        db.commit()
        db.refresh(paper)

    if group_key_ids:
        _sync_paper_groups(db, paper, group_key_ids, user)
        db.commit()

    if not settings.gemini_api_key.strip():
        paper.ingestion_status = "needs_pdf"
        paper.ingestion_message = (
            "GEMINI_API_KEY is not configured on this server. Set GEMINI_API_KEY in .env to enable "
            "ephemeral PDF breakdown (the uploaded PDF was discarded and not stored)."
        )
        db.commit()
        raise HTTPException(status_code=503, detail=paper.ingestion_message)

    try:
        known_hint = (
            {
                "title": paper.title,
                "doi": paper.doi,
                "arxiv_id": paper.arxiv_id,
                "journal": paper.journal,
                "year": paper.published_year,
                "publication_url": paper.publication_url,
            }
            if paper_id
            else None
        )
        await _apply_pdf_breakdown(
            db,
            paper,
            pdf_bytes,
            filename_hint=file.filename or "paper.pdf",
            known_hint=known_hint,
        )
    except Exception as exc:
        paper.ingestion_status = "error"
        paper.ingestion_message = f"Gemini breakdown failed (raw PDF discarded): {exc}"
        db.commit()
        raise HTTPException(status_code=502, detail=paper.ingestion_message)

    return api_get_paper(paper.id, user=user, db=db)


@app.post("/api/papers/import-synthesis")
async def api_import_synthesis(
    payload: ImportSynthesisRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Endpoint for local CLI (scripts/local_sync.py) to push synthesis + figure PNGs while keeping PDFs strictly local."""
    synthesis = normalize_synthesis_output(dict(payload.synthesis))
    meta = synthesis.get("metadata") or {}

    authors = meta.get("authors") or []
    institutions = _extract_institutions(authors)
    journal = meta.get("journal")
    j_abbr = meta.get("journal_abbreviation") or abbreviate_journal(journal)
    year = meta.get("year")
    doi = meta.get("doi")
    arxiv_id = meta.get("arxiv_id")
    biorxiv_id = meta.get("biorxiv_id")
    pub_url = (
        payload.publication_url
        or meta.get("publication_url")
        or (f"https://doi.org/{doi}" if doi else None)
        or (f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else None)
    )

    # Reverse-lookup publication URL if still missing
    if not pub_url:
        ext = await reverse_lookup_publication(doi=doi, arxiv_id=arxiv_id, title=meta.get("title"))
        if ext:
            pub_url = ext.publication_url
            doi = doi or ext.doi
            journal = journal or ext.journal
            year = year or ext.published_year

    local_filename = build_local_pdf_filename(
        year=year,
        journal=journal,
        authors=authors,
        title=meta.get("title"),
        journal_abbreviation=j_abbr,
    )
    meta["suggested_local_filename"] = local_filename

    paper = Paper(
        title=meta.get("title") or "Untitled Paper",
        authors_json=authors,
        institutions_json=institutions,
        journal=journal,
        journal_abbreviation=j_abbr,
        published_year=year,
        doi=doi,
        arxiv_id=arxiv_id,
        biorxiv_id=biorxiv_id,
        publication_url=pub_url,
        suggested_local_filename=local_filename,
        paper_type=meta.get("paper_type") or "hybrid",
        domain_tags_json=_dedupe(meta.get("domain_tags") or []),
        topics_json=_dedupe((meta.get("suggested_topics") or []) + payload.topics),
        reading_status=payload.reading_status,
        ingestion_status="ready",
        ingestion_message="Imported via local sync (PDF kept strictly on local disk).",
        synthesis_json=synthesis,
        uploaded_by=user.id,
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)

    # Save any uploaded figure PNGs to per-paper figures/ (or private cloud bucket) and bind image_url
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    if payload.pdf_base64:
        raw_pdf = base64.b64decode(payload.pdf_base64)
        if len(raw_pdf) > get_settings().max_pdf_bytes:
            raise HTTPException(status_code=413, detail="PDF exceeds maximum allowed size.")
        await figure_storage.save_pdf(paper.id, raw_pdf, folder_name=folder)
        paper.has_pdf = True
        db.commit()

    if payload.figures_base64:
        saved_urls: dict[str, str] = {}
        for fname, b64_str in payload.figures_base64.items():
            png_bytes = base64.b64decode(b64_str)
            saved_urls[fname] = await figure_storage.save_png(
                paper.id, fname, png_bytes, folder_name=folder
            )

        updated_figs = []
        for idx, fig in enumerate(synthesis.get("figures_and_tables") or [], start=1):
            fig_copy = dict(fig)
            # Match by explicit filename, image_path basename, or Fig{idx}.png convention
            candidates = [
                Path(fig_copy.get("image_path") or "").name,
                f"Fig{idx}.png",
            ]
            for cand in candidates:
                if cand and cand in saved_urls:
                    fig_copy["image_url"] = saved_urls[cand]
                    break
            else:
                # Try fuzzy match by page_number
                pnum = fig_copy.get("page_number")
                if pnum:
                    for fname, furl in saved_urls.items():
                        if f"_p{pnum}." in fname:
                            fig_copy["image_url"] = furl
                            break
            updated_figs.append(fig_copy)
        synthesis["figures_and_tables"] = updated_figs
        paper.synthesis_json = synthesis
        db.commit()

    # Bind group keys by ID or create/match by name
    resolved_group_ids = list(payload.group_key_ids)
    for gname in payload.group_key_names:
        clean = gname.strip()
        if not clean:
            continue
        grp = db.query(GroupKey).filter(func.lower(GroupKey.name) == clean.lower()).first()
        if not grp:
            grp = GroupKey(name=clean, created_by=user.id)
            db.add(grp)
            db.commit()
            db.refresh(grp)
        resolved_group_ids.append(grp.id)
    if resolved_group_ids:
        _sync_paper_groups(db, paper, resolved_group_ids, user)
        db.commit()

    _sync_comments_file(db, paper)
    return api_get_paper(paper.id, user=user, db=db)


@app.post("/api/papers/manual")
def api_create_manual_paper(
    payload: ManualPaperRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    institutions = _extract_institutions(payload.authors, payload.institutions)
    j_abbr = abbreviate_journal(payload.journal) if payload.journal else None
    local_filename = build_local_pdf_filename(
        year=payload.published_year,
        journal=payload.journal,
        authors=payload.authors,
        title=payload.title,
        journal_abbreviation=j_abbr,
    )
    paper = Paper(
        title=payload.title.strip(),
        authors_json=payload.authors,
        institutions_json=institutions,
        journal=payload.journal,
        journal_abbreviation=j_abbr,
        published_year=payload.published_year,
        doi=payload.doi,
        arxiv_id=payload.arxiv_id,
        publication_url=payload.publication_url or (f"https://doi.org/{payload.doi}" if payload.doi else None),
        suggested_local_filename=local_filename,
        paper_type=payload.paper_type,
        domain_tags_json=_dedupe(payload.domain_tags),
        topics_json=_dedupe(payload.topics),
        reading_status=payload.reading_status,
        ingestion_status="needs_pdf",
        ingestion_message="Added manually. Upload a local PDF anytime to generate the structured breakdown.",
        uploaded_by=user.id,
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)

    if payload.group_key_ids:
        _sync_paper_groups(db, paper, payload.group_key_ids, user)
        db.commit()

    _sync_comments_file(db, paper)
    return api_get_paper(paper.id, user=user, db=db)


@app.patch("/api/papers/{paper_id}")
def api_update_paper(
    paper_id: str,
    payload: UpdatePaperRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)

    # Per-user reading status (never overwrites other users' read/unread status)
    if payload.reading_status is not None:
        _set_user_reading_status(db, paper.id, user.id, payload.reading_status)
    if payload.topics is not None:
        paper.topics_json = _dedupe(payload.topics)
    if payload.domain_tags is not None:
        paper.domain_tags_json = _dedupe(payload.domain_tags)
    if payload.group_key_ids is not None:
        _sync_paper_groups(db, paper, payload.group_key_ids, user)

    # Core bibliographic edits
    if payload.title is not None:
        paper.title = payload.title.strip()
    if payload.journal is not None:
        paper.journal = payload.journal.strip() or None
        paper.journal_abbreviation = abbreviate_journal(paper.journal) if paper.journal else None
    if payload.published_year is not None:
        paper.published_year = payload.published_year
    if payload.doi is not None:
        paper.doi = payload.doi.strip() or None
    if payload.publication_url is not None:
        paper.publication_url = payload.publication_url.strip() or None
    if payload.paper_type is not None:
        paper.paper_type = payload.paper_type
    if payload.authors is not None:
        paper.authors_json = payload.authors
        paper.institutions_json = _extract_institutions(payload.authors, payload.institutions)
    elif payload.institutions is not None:
        paper.institutions_json = _dedupe(payload.institutions)

    old_folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    paper.suggested_local_filename = build_local_pdf_filename(
        year=paper.published_year,
        journal=paper.journal,
        authors=paper.authors_json,
        title=paper.title,
        journal_abbreviation=paper.journal_abbreviation,
    )
    new_folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    if old_folder != new_folder:
        figure_storage.rename_paper_folder(old_folder, new_folder)
    db.commit()
    _sync_comments_file(db, paper)
    return api_get_paper(paper.id, user=user, db=db)


@app.delete("/api/papers/{paper_id}/groups/{group_id}")
def api_remove_group_from_paper(
    paper_id: str,
    group_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_paper_access(db, user, paper_id)
    link = (
        db.query(PaperGroup)
        .filter(PaperGroup.paper_id == paper_id, PaperGroup.group_key_id == group_id)
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="Group assignment not found on this paper.")
    db.delete(link)
    db.commit()
    return api_get_paper(paper_id, user=user, db=db)


@app.delete("/api/papers/{paper_id}")
async def api_delete_paper(
    paper_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)
    if paper.uploaded_by != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the uploader or an admin can delete this paper.")

    # Extract any stored figure filenames for cleanup
    fig_filenames: list[str] = []
    for fig in (paper.synthesis_json or {}).get("figures_and_tables") or []:
        url = fig.get("image_url") or ""
        if url.startswith(f"/api/figures/{paper.id}/"):
            fig_filenames.append(url.rsplit("/", 1)[-1])

    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    await figure_storage.delete_paper_assets(paper.id, fig_filenames, folder_name=folder)
    db.delete(paper)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Notes & Comments (with full user attribution)
# ---------------------------------------------------------------------------

@app.post("/api/papers/{paper_id}/notes")
def api_create_note(
    paper_id: str,
    payload: NoteCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_paper_access(db, user, paper_id)
    note = Note(
        paper_id=paper_id,
        user_id=user.id,
        title=payload.title.strip(),
        content_md=payload.content_md,
        is_shared=payload.is_shared,
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    return {
        "note": {
            "id": note.id,
            "paper_id": note.paper_id,
            "user_id": note.user_id,
            "author_name": user.display_name,
            "title": note.title,
            "content_md": note.content_md,
            "is_shared": note.is_shared,
            "can_edit": True,
            "created_at": note.created_at.isoformat(),
            "updated_at": note.updated_at.isoformat(),
        }
    }


@app.patch("/api/notes/{note_id}")
def api_update_note(
    note_id: str,
    payload: NoteUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    note = db.query(Note).options(joinedload(Note.author)).filter(Note.id == note_id).first()
    if not note:
        raise HTTPException(status_code=404, detail="Note not found.")
    if note.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="You can only edit your own notes.")
    if payload.title is not None:
        note.title = payload.title.strip() or "Study Notes"
    if payload.content_md is not None:
        note.content_md = payload.content_md
    if payload.is_shared is not None:
        note.is_shared = payload.is_shared
    db.commit()
    db.refresh(note)
    return {
        "note": {
            "id": note.id,
            "paper_id": note.paper_id,
            "user_id": note.user_id,
            "author_name": note.author.display_name if note.author else user.display_name,
            "title": note.title,
            "content_md": note.content_md,
            "is_shared": note.is_shared,
            "can_edit": True,
            "created_at": note.created_at.isoformat(),
            "updated_at": note.updated_at.isoformat(),
        }
    }


@app.delete("/api/notes/{note_id}")
def api_delete_note(
    note_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    note = db.query(Note).filter(Note.id == note_id).first()
    if not note:
        raise HTTPException(status_code=404, detail="Note not found.")
    if note.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the note author or an admin can delete this note.")
    db.delete(note)
    db.commit()
    return {"ok": True}


@app.post("/api/papers/{paper_id}/comments")
def api_create_comment(
    paper_id: str,
    payload: CommentCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)

    section_ref = payload.section_ref.strip() or "General"
    quote = (payload.quote or "").strip() or None
    parent_id = (payload.parent_id or "").strip() or None
    if parent_id:
        parent = (
            db.query(Comment)
            .filter(Comment.id == parent_id, Comment.paper_id == paper_id)
            .first()
        )
        if not parent:
            raise HTTPException(status_code=404, detail="Parent comment not found on this paper.")
        section_ref = parent.section_ref
        quote = None

    comment = Comment(
        paper_id=paper_id,
        parent_id=parent_id,
        user_id=user.id,
        section_ref=section_ref,
        quote=quote,
        body_md=payload.body_md.strip(),
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    _sync_comments_file(db, paper)
    return {
        "comment": {
            "id": comment.id,
            "paper_id": comment.paper_id,
            "parent_id": comment.parent_id,
            "user_id": comment.user_id,
            "author_name": user.display_name,
            "section_ref": comment.section_ref,
            "quote": comment.quote,
            "body_md": comment.body_md,
            "can_delete": True,
            "created_at": comment.created_at.isoformat(),
        }
    }


@app.delete("/api/comments/{comment_id}")
def api_delete_comment(
    comment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comment = db.query(Comment).filter(Comment.id == comment_id).first()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found.")
    if comment.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the comment author or an admin can delete this comment.")
    paper = db.query(Paper).filter(Paper.id == comment.paper_id).first()
    db.delete(comment)
    db.commit()
    if paper:
        _sync_comments_file(db, paper)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Highlights & Local PDF Viewer (Strictly Authenticated)
# ---------------------------------------------------------------------------

@app.post("/api/papers/{paper_id}/highlights")
def api_create_highlight(
    paper_id: str,
    payload: HighlightCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_paper_access(db, user, paper_id)
    color = payload.color.strip().lower()
    if color not in {"yellow", "green", "blue", "pink"}:
        color = "yellow"
    hl = Highlight(
        paper_id=paper_id,
        user_id=user.id,
        section_key=payload.section_key.strip() or "summary",
        quote=payload.quote.strip(),
        color=color,
        note=payload.note.strip(),
    )
    db.add(hl)
    db.commit()
    db.refresh(hl)
    return {
        "highlight": {
            "id": hl.id,
            "paper_id": hl.paper_id,
            "user_id": hl.user_id,
            "author_name": user.display_name,
            "section_key": hl.section_key,
            "quote": hl.quote,
            "color": hl.color,
            "note": hl.note,
            "can_delete": True,
            "created_at": hl.created_at.isoformat(),
        }
    }


@app.delete("/api/highlights/{highlight_id}")
def api_delete_highlight(
    highlight_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    hl = db.query(Highlight).filter(Highlight.id == highlight_id).first()
    if not hl:
        raise HTTPException(status_code=404, detail="Highlight not found.")
    if hl.user_id != user.id:
        raise HTTPException(status_code=403, detail="You can only delete your own highlights.")
    db.delete(hl)
    db.commit()
    return {"ok": True}


@app.post("/api/papers/{paper_id}/read-blocks/toggle")
def api_toggle_read_block(
    paper_id: str,
    payload: ToggleReadBlockRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_paper_access(db, user, paper_id)
    key = payload.block_key.strip()
    existing = (
        db.query(ReadProgress)
        .filter(
            ReadProgress.paper_id == paper_id,
            ReadProgress.user_id == user.id,
            ReadProgress.block_key == key,
        )
        .first()
    )
    should_read = (existing is None) if payload.read is None else payload.read
    if should_read and not existing:
        db.add(ReadProgress(paper_id=paper_id, user_id=user.id, block_key=key))
        db.commit()
    elif not should_read and existing:
        db.delete(existing)
        db.commit()

    read_rows = (
        db.query(ReadProgress.block_key)
        .filter(ReadProgress.paper_id == paper_id, ReadProgress.user_id == user.id)
        .all()
    )
    return {"read_blocks": [r[0] for r in read_rows]}


@app.post("/api/papers/{paper_id}/read-blocks/bulk")
def api_bulk_read_blocks(
    paper_id: str,
    payload: BulkReadBlocksRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_paper_access(db, user, paper_id)
    keys = [k.strip() for k in payload.block_keys if k and k.strip()]
    if keys:
        existing_rows = (
            db.query(ReadProgress)
            .filter(
                ReadProgress.paper_id == paper_id,
                ReadProgress.user_id == user.id,
                ReadProgress.block_key.in_(keys),
            )
            .all()
        )
        existing_map = {r.block_key: r for r in existing_rows}
        if payload.read:
            for k in keys:
                if k not in existing_map:
                    db.add(ReadProgress(paper_id=paper_id, user_id=user.id, block_key=k))
        else:
            for r in existing_rows:
                db.delete(r)
        db.commit()

    read_rows = (
        db.query(ReadProgress.block_key)
        .filter(ReadProgress.paper_id == paper_id, ReadProgress.user_id == user.id)
        .all()
    )
    return {"read_blocks": [r[0] for r in read_rows]}


@app.put("/api/papers/{paper_id}/corrections")
def api_upsert_correction(
    paper_id: str,
    payload: CorrectionUpsertRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)
    fp = payload.field_path.strip()
    existing = (
        db.query(SynthesisCorrection)
        .filter(SynthesisCorrection.paper_id == paper_id, SynthesisCorrection.field_path == fp)
        .first()
    )
    if existing:
        existing.user_id = user.id
        existing.corrected_text = payload.corrected_text.strip()
        cor = existing
    else:
        cor = SynthesisCorrection(
            paper_id=paper_id,
            user_id=user.id,
            field_path=fp,
            original_text=payload.original_text,
            corrected_text=payload.corrected_text.strip(),
        )
        db.add(cor)
    db.commit()
    db.refresh(cor)
    return {
        "correction": {
            "id": cor.id,
            "field_path": cor.field_path,
            "user_id": cor.user_id,
            "author_name": user.display_name,
            "original_text": cor.original_text,
            "corrected_text": cor.corrected_text,
            "can_revert": True,
            "updated_at": cor.updated_at.isoformat() if cor.updated_at else None,
        }
    }


@app.delete("/api/papers/{paper_id}/corrections")
def api_revert_correction(
    paper_id: str,
    field_path: str = Query(..., min_length=2),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cor = (
        db.query(SynthesisCorrection)
        .filter(
            SynthesisCorrection.paper_id == paper_id,
            SynthesisCorrection.field_path == field_path.strip(),
        )
        .first()
    )
    if not cor:
        raise HTTPException(status_code=404, detail="Correction not found.")
    if cor.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the correction author or an admin can revert it.")
    db.delete(cor)
    db.commit()
    return {"ok": True}


@app.post("/api/papers/{paper_id}/deep-dives")
def api_add_deep_dive(
    paper_id: str,
    payload: DeepDiveCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)
    entries = list(_load_paper_deep_dives(paper, db=db))
    existing_ids = {str(e.get("id", "")) for e in entries}

    parent_id = (payload.parent_id or "").strip() or None
    if parent_id and parent_id not in existing_ids:
        raise HTTPException(status_code=400, detail=f"Parent deep dive '{parent_id}' does not exist.")

    mode = payload.mode.strip().lower()
    if mode not in {"conceptual", "paper_audit"}:
        mode = "conceptual"

    new_id = _next_deep_dive_id(entries, parent_id)
    chained = [c.strip() for c in payload.chained_from if c and c.strip() in existing_ids]
    entry: dict[str, Any] = {
        "id": new_id,
        "mode": mode,
        "parent_id": parent_id,
        "chained_from": chained,
        "chain_context": (payload.chain_context or "").strip() or None,
        "question": payload.question.strip(),
        "verdict": (payload.verdict or "").strip() or None if mode == "paper_audit" else None,
        "answer": payload.answer.strip(),
        "paper_connection": (payload.paper_connection or "").strip() or None,
        "evidence": payload.evidence or [],
        "references": [r.strip() for r in payload.references if r and r.strip()],
        "searched_locations": [s.strip() for s in payload.searched_locations if s and s.strip()] if mode == "paper_audit" else [],
        "caveats_and_gaps": [c.strip() for c in payload.caveats_and_gaps if c and c.strip()],
        "suggested_followups": [f.strip() for f in payload.suggested_followups if f and f.strip()],
        "anchor_sections": [a.strip() for a in payload.anchor_sections if a and a.strip()],
        "asked_by": user.display_name,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    entries.append(entry)
    _save_paper_deep_dives(db, paper, entries)
    return {"entry": entry, "deep_dives": entries}


@app.post("/api/papers/{paper_id}/deep-dives/import")
def api_import_deep_dives(
    paper_id: str,
    payload: DeepDiveImportRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)
    incoming = [e for e in payload.entries if isinstance(e, dict) and e.get("question") and e.get("answer")]
    if not incoming:
        raise HTTPException(status_code=400, detail="No valid deep dive entries found in payload.")

    if payload.merge:
        entries = list(_load_paper_deep_dives(paper, db=db))
        by_id = {str(e.get("id", "")): i for i, e in enumerate(entries)}
        for item in incoming:
            eid = str(item.get("id") or "").strip()
            if not eid:
                eid = _next_deep_dive_id(entries, item.get("parent_id"))
                item["id"] = eid
            if eid in by_id:
                entries[by_id[eid]] = item
            else:
                by_id[eid] = len(entries)
                entries.append(item)
    else:
        entries = incoming

    _save_paper_deep_dives(db, paper, entries)
    return {"deep_dives": entries}


@app.delete("/api/papers/{paper_id}/deep-dives/{entry_id}")
def api_delete_deep_dive(
    paper_id: str,
    entry_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)
    entries = list(_load_paper_deep_dives(paper, db=db))
    target = next((e for e in entries if str(e.get("id")) == entry_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Deep dive entry not found.")
    if user.role != "admin" and target.get("asked_by") != user.display_name:
        raise HTTPException(status_code=403, detail="Only an admin or the entry author can delete this deep dive.")

    # Remove target and any nested descendants
    to_remove = {entry_id}
    changed = True
    while changed:
        changed = False
        for e in entries:
            eid = str(e.get("id", ""))
            if eid not in to_remove and str(e.get("parent_id") or "") in to_remove:
                to_remove.add(eid)
                changed = True
    remaining = [e for e in entries if str(e.get("id", "")) not in to_remove]
    for e in remaining:
        if isinstance(e.get("chained_from"), list):
            e["chained_from"] = [c for c in e["chained_from"] if c not in to_remove]
    _save_paper_deep_dives(db, paper, remaining)
    return {"ok": True, "deep_dives": remaining}


@app.get("/api/papers/{paper_id}/pdf")
@app.get("/api/papers/{paper_id}/local-pdf")
async def api_get_paper_pdf(
    paper_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Serve the paper's PDF inline to any authenticated user with access (works in both cloud & local modes)."""
    paper = _require_paper_access(db, user, paper_id)
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    pdf_bytes = await figure_storage.read_pdf(paper.id, folder_name=folder)
    if pdf_bytes is None:
        raise HTTPException(status_code=404, detail="PDF file not available for this paper yet.")
    dl_name = paper.suggested_local_filename or f"{folder}.pdf"
    if not dl_name.lower().endswith(".pdf"):
        dl_name = f"{dl_name}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{dl_name}"',
            "Cache-Control": "private, max-age=3600",
        },
    )


@app.post("/api/papers/{paper_id}/pdf")
async def api_upload_paper_pdf(
    paper_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload or replace the shared PDF for an existing paper (stored privately in Supabase or local data/)."""
    paper = _require_paper_access(db, user, paper_id)
    pdf_bytes = await file.read()
    settings = get_settings()
    if not pdf_bytes or len(pdf_bytes) > settings.max_pdf_bytes:
        raise HTTPException(
            status_code=400,
            detail=f"PDF must be non-empty and under {settings.max_pdf_bytes // (1024 * 1024)} MB.",
        )
    if not pdf_bytes[:5].startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Uploaded file does not appear to be a valid PDF.")
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    await figure_storage.save_pdf(paper.id, pdf_bytes, folder_name=folder)
    paper.has_pdf = True
    db.commit()
    return api_get_paper(paper.id, user=user, db=db)


# ---------------------------------------------------------------------------
# Private Authenticated Figure Serving (Strictly Password-Gated)
# ---------------------------------------------------------------------------

@app.get("/api/figures/{paper_id}/{filename}")
async def api_get_figure(
    paper_id: str,
    filename: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    paper = _require_paper_access(db, user, paper_id)
    folder = paper_folder_name(paper.suggested_local_filename, paper.id)
    try:
        png_bytes = await figure_storage.read_png(paper_id, filename, folder_name=folder)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid figure path.")
    if png_bytes is None:
        raise HTTPException(status_code=404, detail="Figure not found.")
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


# ---------------------------------------------------------------------------
# Health & PWA Shell Routes
# ---------------------------------------------------------------------------

@app.get("/api/health")
def api_health():
    return {"status": "ok"}


@app.get("/manifest.json")
def pwa_manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def pwa_sw():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/icon.svg")
def pwa_icon():
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")


@app.get("/", response_class=HTMLResponse)
def index_page():
    return HTMLResponse((TEMPLATE_DIR / "index.html").read_text(encoding="utf-8"))
