#!/usr/bin/env python3
"""Seed local dev SQLite DB with the verified Liu et al. (2026) LINC-seq trial breakdown + figures."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.auth import bootstrap_admin_if_needed
from app.database import SessionLocal, init_db
from app.main import _sync_comments_file
from app.models import Comment, GroupKey, Note, Paper, PaperGroup, User
from app.storage import figure_storage, paper_folder_name


async def seed(synthesis_json_path: Path, figures_dir: Path | None = None) -> None:
    init_db()
    db = SessionLocal()
    try:
        bootstrap_admin_if_needed(db)
        admin = db.query(User).filter(User.role == "admin").first()
        assert admin is not None

        data = json.loads(synthesis_json_path.read_text(encoding="utf-8"))
        meta = data["metadata"]

        existing = db.query(Paper).filter(Paper.doi == meta.get("doi")).first()
        if existing:
            print(f"Paper already seeded (id={existing.id}): {existing.title}")
            return

        institutions: list[str] = []
        seen_inst: set[str] = set()
        for a in meta.get("authors") or []:
            for inst in a.get("institutions") or []:
                if inst.lower() not in seen_inst:
                    seen_inst.add(inst.lower())
                    institutions.append(inst)

        paper = Paper(
            title=meta["title"],
            authors_json=meta.get("authors") or [],
            institutions_json=institutions,
            journal=meta.get("journal"),
            journal_abbreviation=meta.get("journal_abbreviation"),
            published_year=meta.get("year"),
            doi=meta.get("doi"),
            arxiv_id=meta.get("arxiv_id"),
            biorxiv_id=meta.get("biorxiv_id"),
            publication_url=f"https://doi.org/{meta['doi']}" if meta.get("doi") else None,
            suggested_local_filename=meta.get("suggested_local_filename", ""),
            paper_type=meta.get("paper_type", "hybrid"),
            domain_tags_json=meta.get("domain_tags") or [],
            topics_json=meta.get("suggested_topics") or [],
            reading_status="reading",
            ingestion_status="ready",
            ingestion_message="Seeded from verified LINC-seq trial breakdown (PDF kept strictly local).",
            synthesis_json=data,
            uploaded_by=admin.id,
        )
        db.add(paper)
        db.commit()
        db.refresh(paper)

        # Save figure PNGs into data/<folder>/figures/ if directory provided
        folder = paper_folder_name(paper.suggested_local_filename, paper.id)
        if figures_dir and figures_dir.exists():
            figs = data.get("figures_and_tables") or []
            updated_figs = []
            for idx, fig in enumerate(figs, start=1):
                fig_copy = dict(fig)
                png_candidate = figures_dir / f"Fig{idx}.png"
                if png_candidate.exists():
                    url = await figure_storage.save_png(
                        paper.id, f"Fig{idx}.png", png_candidate.read_bytes(), folder_name=folder
                    )
                    fig_copy["image_url"] = url
                updated_figs.append(fig_copy)
            data["figures_and_tables"] = updated_figs
            paper.synthesis_json = data
            db.commit()

        # Create example custom group keys
        for gname, gdesc, gcol in [
            ("TCR_Deorphanization", "Platforms & methods for pairing orphan TCRs with cognate pMHC antigens", "#4f46e5"),
            ("Library_on_Library_DMS", "Two-sided deep mutational scanning & co-evolutionary epistasis studies", "#0ea5e9"),
        ]:
            grp = db.query(GroupKey).filter(GroupKey.name == gname).first()
            if not grp:
                grp = GroupKey(name=gname, description=gdesc, color=gcol, created_by=admin.id)
                db.add(grp)
                db.commit()
                db.refresh(grp)
            db.add(PaperGroup(paper_id=paper.id, group_key_id=grp.id, added_by=admin.id))

        # Add a starter shared note & anchored comment
        db.add(
            Note(
                paper_id=paper.id,
                user_id=admin.id,
                title="Relevance to pLM TCR-pMHC Modeling",
                content_md=(
                    "Key insight from **Figure 6J–L**: residue-pair mutual information $\\text{MI}(i,j)$ "
                    "from functional LINC-seq screens mirrors physical `<4 Å` van der Waals contacts in `PDB: 4FTV`.\n\n"
                    "- Worth testing whether fine-tuning a pLM on paired functional LINC-seq counts (`PRJNA1502447`) "
                    "improves out-of-distribution TCR–epitope prediction over binding-only datasets."
                ),
                is_shared=True,
            )
        )
        db.add(
            Comment(
                paper_id=paper.id,
                user_id=admin.id,
                section_ref="Figure 6",
                body_md="Great validation that selective variants (`LVSV`, `VFSS`, `LVGN`) retain >90% CD69 activation on WT Tax while cutting cross-reactivity from 9/11 down to ~2/11 peptides.",
            )
        )
        db.commit()
        _sync_comments_file(db, paper)
        print(f"Seeded paper successfully! ID={paper.id} folder={folder}")
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/seed_trial_paper.py <synthesis.json> [figures_dir]")
        sys.exit(1)
    json_path = Path(sys.argv[1])
    fig_dir = Path(sys.argv[2]) if len(sys.argv) >= 3 else None
    asyncio.run(seed(json_path, fig_dir))
