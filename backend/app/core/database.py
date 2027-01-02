"""Database engine, concurrency-safe SQLite/PostgreSQL sessions, and migrations.

Provides isolated per-workspace-configuration SQLAlchemy engines so tests
with custom `WORKSPACE_DIR` or `DATABASE_URL` never collide with live data.
Zero mock/demo projects are ever seeded automatically.
"""

import json
import logging
import secrets
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, Optional, Set, Tuple

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.models.entities import Base, RepositoryRecord, User
from app.schemas.repository_schema import is_valid_uuid

logger = logging.getLogger(__name__)

# Deterministic local system identity used ONLY when ALLOW_ANONYMOUS_LOCAL_ACCESS=True
LOCAL_WORKSPACE_USER_ID = "00000000-0000-0000-0000-000000000001"
LOCAL_WORKSPACE_USER_EMAIL = "local@devpilot.local"

_ENGINE_CACHE: Dict[str, Tuple[Engine, sessionmaker]] = {}
_ENGINE_LOCK = threading.Lock()
_INITIALIZED_URLS: Set[str] = set()


def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    """Enforce foreign keys and WAL concurrency pragmas on every SQLite connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def _build_engine_and_factory(db_url: str) -> Tuple[Engine, sessionmaker]:
    connect_args = {"check_same_thread": False, "timeout": 15} if db_url.startswith("sqlite") else {}
    engine = create_engine(
        db_url,
        connect_args=connect_args,
        pool_pre_ping=True,
        future=True,
    )
    if db_url.startswith("sqlite"):
        event.listen(engine, "connect", _configure_sqlite_connection)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine, factory


def get_engine_and_sessionmaker(settings: Optional[Settings] = None) -> Tuple[Engine, sessionmaker]:
    """Return initialized (Engine, sessionmaker) for the configured database URL."""
    cfg = settings or get_settings()
    db_url = cfg.resolved_database_url
    with _ENGINE_LOCK:
        cached = _ENGINE_CACHE.get(db_url)
        if cached is None:
            cached = _build_engine_and_factory(db_url)
            _ENGINE_CACHE[db_url] = cached
        engine, factory = cached
        if db_url not in _INITIALIZED_URLS:
            _run_schema_migrations(engine, factory, cfg)
            _INITIALIZED_URLS.add(db_url)
        return engine, factory


def _run_schema_migrations(engine: Engine, factory: sessionmaker, settings: Settings) -> None:
    """Create tables idempotently and run lightweight additive migrations without deleting user data."""
    Base.metadata.create_all(bind=engine)

    # Idempotent additive column check for future-proof schema evolution
    inspector = inspect(engine)
    if "repositories" in inspector.get_table_names():
        existing_cols = {c["name"] for c in inspector.get_columns("repositories")}
        with engine.begin() as conn:
            if "project_type" not in existing_cols:
                conn.execute(text("ALTER TABLE repositories ADD COLUMN project_type VARCHAR(64) DEFAULT 'imported' NOT NULL"))
            if "source_type" not in existing_cols:
                conn.execute(text("ALTER TABLE repositories ADD COLUMN source_type VARCHAR(64) DEFAULT 'upload' NOT NULL"))

    # Ensure local anonymous workspace identity user row exists (never seeds projects)
    with factory() as session:
        local_user = session.get(User, LOCAL_WORKSPACE_USER_ID)
        if local_user is None:
            local_user = User(
                id=LOCAL_WORKSPACE_USER_ID,
                email=LOCAL_WORKSPACE_USER_EMAIL,
                username="local-workspace",
                password_hash=f"locked${secrets.token_hex(32)}",
                is_active=True,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            session.add(local_user)
            session.commit()

        # Backfill legitimate pre-existing disk workspaces lacking DB ownership records
        _backfill_legacy_disk_repositories(session, settings)


def _backfill_legacy_disk_repositories(session: Session, settings: Settings) -> None:
    """Register legitimate existing on-disk repositories missing a DB record under local-workspace."""
    ws_dir = Path(settings.WORKSPACE_DIR)
    if not ws_dir.is_dir():
        return

    registry: Dict[str, dict] = {}
    reg_file = ws_dir / "workspaces_registry.json"
    if reg_file.is_file():
        try:
            loaded = json.loads(reg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                registry = loaded
        except Exception:
            registry = {}

    changed = False
    for entry in ws_dir.iterdir():
        if not entry.is_dir() or not is_valid_uuid(entry.name):
            continue
        meta_path = entry / "devpilot_analysis.json"
        if not meta_path.is_file():
            continue
        if session.get(RepositoryRecord, entry.name) is not None:
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        reg_entry = registry.get(entry.name, {})
        owner_id = reg_entry.get("owner_user_id") or LOCAL_WORKSPACE_USER_ID
        if session.get(User, owner_id) is None:
            owner_id = LOCAL_WORKSPACE_USER_ID
        now_iso = datetime.now(timezone.utc).isoformat()
        rec = RepositoryRecord(
            id=entry.name,
            name=str(meta.get("repository_name") or entry.name),
            owner_user_id=owner_id,
            organization_id=reg_entry.get("organization_id"),
            workspace_rel_path=str(reg_entry.get("project_root") or entry.name),
            project_type=str(reg_entry.get("project_type") or "imported"),
            source_type=str(reg_entry.get("source_type") or "upload"),
            status=str(meta.get("status") or "analysis_completed"),
            languages_json=json.dumps(meta.get("languages") or []),
            frameworks_json=json.dumps(meta.get("frameworks") or []),
            file_count=int(meta.get("file_count") or 0),
            summary=str(meta.get("summary") or ""),
            created_at=str(reg_entry.get("created_at") or now_iso),
            updated_at=now_iso,
        )
        session.add(rec)
        changed = True

    if changed:
        session.commit()


@contextmanager
def get_db_session(settings: Optional[Settings] = None) -> Iterator[Session]:
    """Context manager yielding a transactional SQLAlchemy Session."""
    _, factory = get_engine_and_sessionmaker(settings)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_database_cache() -> None:
    """Dispose cached engines/factories (intended for isolated test teardown)."""
    with _ENGINE_LOCK:
        for engine, _ in _ENGINE_CACHE.values():
            try:
                engine.dispose()
            except Exception:
                pass
        _ENGINE_CACHE.clear()
        _INITIALIZED_URLS.clear()
