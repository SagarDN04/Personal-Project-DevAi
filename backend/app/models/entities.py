"""Relational database schema for multi-user, multi-project DevPilot AI."""

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Base(DeclarativeBase):
    """Declarative base class for all DevPilot AI entities."""


class User(Base):
    """Registered DevPilot AI platform user."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(100), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)

    repositories: Mapped[List["RepositoryRecord"]] = relationship(
        back_populates="owner_user",
        cascade="all, delete-orphan",
    )
    memberships: Mapped[List["OrganizationMember"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class Organization(Base):
    """Team/organization namespace supporting shared authorized repositories."""

    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(160), unique=True, index=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)

    members: Mapped[List["OrganizationMember"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    repositories: Mapped[List["RepositoryRecord"]] = relationship(
        back_populates="organization",
    )


class OrganizationMember(Base):
    """Membership linking users and organizations with explicit role boundaries."""

    __tablename__ = "organization_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_member"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organization_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), default="member", nullable=False)
    joined_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)

    organization: Mapped["Organization"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(back_populates="memberships")


class RepositoryRecord(Base):
    """Persistent repository metadata and strict user/organization ownership record."""

    __tablename__ = "repositories"
    __table_args__ = (
        Index("ix_repositories_owner_updated", "owner_user_id", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    organization_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        ForeignKey("organizations.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    workspace_rel_path: Mapped[str] = mapped_column(String(500), nullable=False)
    project_type: Mapped[str] = mapped_column(String(64), default="imported", nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), default="upload", nullable=False)
    status: Mapped[str] = mapped_column(String(64), default="analysis_completed", nullable=False)
    languages_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    frameworks_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    file_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)

    owner_user: Mapped["User"] = relationship(back_populates="repositories")
    organization: Mapped[Optional["Organization"]] = relationship(back_populates="repositories")
    conversations: Mapped[List["ConversationMessage"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    executions: Mapped[List["ExecutionHistoryRecord"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    validations: Mapped[List["ValidationHistoryRecord"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )


class ConversationMessage(Base):
    """Per-repository, per-user AI conversation thread message."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        Index("ix_conv_repo_user_id", "repository_id", "user_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    mode_used: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    accessed_files_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    modified_files_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)

    repository: Mapped["RepositoryRecord"] = relationship(back_populates="conversations")


class ExecutionHistoryRecord(Base):
    """Persistent execution lifecycle tracking per repository and owner."""

    __tablename__ = "execution_records"
    __table_args__ = (
        Index("ix_exec_repo_started", "repository_id", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    plan_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    total_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    files_changed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)
    completed_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    repository: Mapped["RepositoryRecord"] = relationship(back_populates="executions")


class ValidationHistoryRecord(Base):
    """Persistent sandbox validation & quality gate history per repository."""

    __tablename__ = "validation_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    repository_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    execution_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    framework: Mapped[str] = mapped_column(String(32), nullable=False)
    passed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    errors: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)
    completed_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    repository: Mapped["RepositoryRecord"] = relationship(back_populates="validations")


class AuditLog(Base):
    """Immutable audit log of repository access, modifications, and authorization checks."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    repository_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), default=_utc_iso, nullable=False)
