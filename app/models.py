from __future__ import annotations

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="member", nullable=False)  # admin | member
    api_token: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    papers: Mapped[list[Paper]] = relationship("Paper", back_populates="uploader")
    notes: Mapped[list[Note]] = relationship("Note", back_populates="author")
    comments: Mapped[list[Comment]] = relationship("Comment", back_populates="author")


class InviteCode(Base):
    __tablename__ = "invite_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    max_uses: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    use_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    creator: Mapped[User] = relationship("User")


class GroupKey(Base):
    __tablename__ = "group_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    color: Mapped[str] = mapped_column(String(24), default="#6366f1", nullable=False)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    creator: Mapped[User] = relationship("User")
    paper_links: Mapped[list[PaperGroup]] = relationship(
        "PaperGroup", back_populates="group_key", cascade="all, delete-orphan"
    )


class PaperGroup(Base):
    __tablename__ = "paper_groups"
    __table_args__ = (UniqueConstraint("paper_id", "group_key_id", name="uq_paper_group"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_key_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("group_keys.id", ondelete="CASCADE"), nullable=False, index=True
    )
    added_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    paper: Mapped[Paper] = relationship("Paper", back_populates="group_links")
    group_key: Mapped[GroupKey] = relationship("GroupKey", back_populates="paper_links")
    adder: Mapped[User] = relationship("User")


class Paper(Base):
    __tablename__ = "papers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    institutions_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    journal: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    journal_abbreviation: Mapped[str | None] = mapped_column(String(80), nullable=True)
    published_year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    biorxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    publication_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggested_local_filename: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    paper_type: Mapped[str] = mapped_column(String(32), default="hybrid", nullable=False)  # wet_lab | computational | hybrid
    domain_tags_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    topics_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    reading_status: Mapped[str] = mapped_column(String(24), default="to_read", nullable=False)  # to_read | reading | done | revisit
    ingestion_status: Mapped[str] = mapped_column(String(24), default="ready", nullable=False)  # ready | needs_pdf | error
    ingestion_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    has_pdf: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    synthesis_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    deep_dives_json: Mapped[list | None] = mapped_column(JSON, nullable=True)

    uploaded_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    uploader: Mapped[User] = relationship("User", back_populates="papers")
    group_links: Mapped[list[PaperGroup]] = relationship(
        "PaperGroup", back_populates="paper", cascade="all, delete-orphan"
    )
    notes: Mapped[list[Note]] = relationship(
        "Note", back_populates="paper", cascade="all, delete-orphan", order_by="Note.updated_at.desc()"
    )
    comments: Mapped[list[Comment]] = relationship(
        "Comment", back_populates="paper", cascade="all, delete-orphan", order_by="Comment.created_at.asc()"
    )
    highlights: Mapped[list[Highlight]] = relationship(
        "Highlight", back_populates="paper", cascade="all, delete-orphan", order_by="Highlight.created_at.asc()"
    )
    corrections: Mapped[list[SynthesisCorrection]] = relationship(
        "SynthesisCorrection", back_populates="paper", cascade="all, delete-orphan"
    )


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), default="Study Notes", nullable=False)
    content_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    paper: Mapped[Paper] = relationship("Paper", back_populates="notes")
    author: Mapped[User] = relationship("User", back_populates="notes")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("comments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    section_ref: Mapped[str] = mapped_column(String(80), default="General", nullable=False)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_md: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    paper: Mapped[Paper] = relationship("Paper", back_populates="comments")
    author: Mapped[User] = relationship("User", back_populates="comments")
    replies: Mapped[list[Comment]] = relationship(
        "Comment",
        cascade="all, delete-orphan",
        order_by="Comment.created_at.asc()",
    )


class Highlight(Base):
    __tablename__ = "highlights"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    section_key: Mapped[str] = mapped_column(String(80), default="summary", nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    color: Mapped[str] = mapped_column(String(20), default="yellow", nullable=False)  # yellow | green | blue | pink
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    paper: Mapped[Paper] = relationship("Paper", back_populates="highlights")
    author: Mapped[User] = relationship("User")


class ReadProgress(Base):
    __tablename__ = "read_progress"
    __table_args__ = (UniqueConstraint("paper_id", "user_id", "block_key", name="uq_read_progress"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    block_key: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class UserPaperStatus(Base):
    __tablename__ = "user_paper_statuses"
    __table_args__ = (UniqueConstraint("paper_id", "user_id", name="uq_user_paper_status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    reading_status: Mapped[str] = mapped_column(String(24), default="to_read", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class SynthesisCorrection(Base):
    __tablename__ = "synthesis_corrections"
    __table_args__ = (UniqueConstraint("paper_id", "field_path", name="uq_paper_field_correction"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    field_path: Mapped[str] = mapped_column(String(160), nullable=False)
    original_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    corrected_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    paper: Mapped[Paper] = relationship("Paper", back_populates="corrections")
    author: Mapped[User] = relationship("User")


class AccessRule(Base):
    __tablename__ = "access_rules"
    __table_args__ = (UniqueConstraint("scope_type", "scope_value", name="uq_access_rule_scope"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # "topic" | "group_key"
    scope_value: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    display_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    is_restricted: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allowed_user_ids_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
