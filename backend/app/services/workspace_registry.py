"""Shared Workspace Registry & Canonical Resolution Helper for DevPilot AI.

Provides thread-safe persistence for ``workspaces_registry.json`` alongside
safe canonical workspace resolution and stale-metadata reconciliation inside
``WORKSPACE_DIR``. Never resolves or substitutes a different repository ID
and never follows symlinks or NTFS junctions/reparse points.
"""

import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Set

from app.agents.path_safety import is_symlink_or_reparse_point
from app.core.config import Settings
from app.core.database import LOCAL_WORKSPACE_USER_ID, get_db_session
from app.models.entities import RepositoryRecord
from app.schemas.repository_schema import is_valid_uuid

logger = logging.getLogger(__name__)

_REGISTRY_FILENAME = "workspaces_registry.json"
_REGISTRY_LOCK = threading.Lock()

INTERNAL_METADATA_DIRS: Set[str] = {
    "executions",
    "plans",
    "validations",
    "_rollback",
}
INTERNAL_ROOT_FILES: Set[str] = {
    "devpilot_analysis.json",
    "code_index.json",
    "symbols.json",
    "dependency_graph.json",
    "execution_state.json",
    "manifest.json",
    ".execution.lock",
}


@dataclass(frozen=True)
class WorkspaceResolution:
    """Resolved canonical repository workspace and validation metadata."""

    repository_id: str
    workspace_dir: Path
    project_root: Path
    workspace_rel_path: str
    path_validation: str  # VALID | RECOVERED_FROM_STALE
    reconciled_stale: bool
    source_exists: bool
    diagnostic_note: Optional[str] = None


def workspace_root_path(settings: Settings) -> Path:
    """Return canonical WORKSPACE_DIR path, rejecting symlinked roots."""
    raw = Path(settings.WORKSPACE_DIR)
    if is_symlink_or_reparse_point(raw):
        raise PermissionError(
            "Configured workspace root is an unsafe symlink or reparse point."
        )
    raw.mkdir(parents=True, exist_ok=True)
    return raw.resolve()


def _registry_file(settings: Settings) -> Path:
    return workspace_root_path(settings) / _REGISTRY_FILENAME


def _read_registry_unlocked(settings: Settings) -> Dict[str, Dict[str, Any]]:
    reg_path = _registry_file(settings)
    if not reg_path.is_file() or is_symlink_or_reparse_point(reg_path):
        return {}
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Could not read workspace registry: %s", exc)
        return {}


def _write_registry_unlocked(settings: Settings, registry: Dict[str, Dict[str, Any]]) -> None:
    reg_path = _registry_file(settings)
    if is_symlink_or_reparse_point(reg_path):
        raise PermissionError("Workspace registry path is a symlink or reparse point.")
    reg_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")


def register_workspace_entry(
    settings: Settings,
    *,
    repository_id: str,
    project_name: str,
    project_root: Path,
    project_type: str = "imported",
    source_type: str = "imported",
    project_mode: Optional[str] = None,
    lifecycle_state: Optional[str] = None,
    target_local_path: Optional[str] = None,
    owner_user_id: Optional[str] = None,
    organization_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist repository_id -> canonical relative workspace, lifecycle & ownership mapping."""
    if not is_valid_uuid(repository_id):
        raise ValueError(f"Invalid repository ID format: '{repository_id}'")

    ws_root = workspace_root_path(settings)
    rel_root = project_root.resolve().relative_to(ws_root).as_posix()

    with _REGISTRY_LOCK:
        registry = _read_registry_unlocked(settings)
        existing = registry.get(repository_id) or {}
        eff_mode = project_mode or existing.get("project_mode") or (
            "empty_project" if source_type == "empty_local_folder" else "existing_repo"
        )
        eff_state = lifecycle_state or existing.get("lifecycle_state") or "INITIALIZED"
        eff_target = target_local_path if target_local_path is not None else existing.get("target_local_path")

        entry = {
            "repository_id": repository_id,
            "project_name": project_name,
            "workspace_rel_path": rel_root,
            "project_type": project_type,
            "source_type": source_type,
            "project_mode": eff_mode,
            "lifecycle_state": eff_state,
            "target_local_path": eff_target,
            "owner_user_id": owner_user_id or LOCAL_WORKSPACE_USER_ID,
            "organization_id": organization_id,
            "created_at": existing.get("created_at") or datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        registry[repository_id] = entry
        _write_registry_unlocked(settings, registry)
    return entry


def update_workspace_lifecycle(
    settings: Settings,
    repository_id: str,
    *,
    lifecycle_state: Optional[str] = None,
    project_mode: Optional[str] = None,
    target_local_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Safely update lifecycle state and optional local target metadata in workspaces_registry.json."""
    if not is_valid_uuid(repository_id):
        return None
    with _REGISTRY_LOCK:
        registry = _read_registry_unlocked(settings)
        entry = registry.get(repository_id)
        if entry is None:
            return None
        if lifecycle_state is not None:
            entry["lifecycle_state"] = lifecycle_state
        if project_mode is not None:
            entry["project_mode"] = project_mode
        if target_local_path is not None:
            entry["target_local_path"] = target_local_path
        entry["updated_at"] = datetime.now(timezone.utc).isoformat()
        registry[repository_id] = entry
        _write_registry_unlocked(settings, registry)
        return dict(entry)


def validate_empty_local_directory_target(
    raw_path: str,
    settings: Settings,
    *,
    require_empty: bool = True,
) -> Path:
    """Validate an explicit canonical local directory path safely without touching OS roots or symlinks."""
    if not raw_path or not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("Target directory path is empty.")
    if "\x00" in raw_path or "\r" in raw_path or "\n" in raw_path:
        raise PermissionError("Illegal control characters in target directory path.")

    candidate = Path(raw_path.strip())
    if not candidate.is_absolute():
        raise ValueError("Target local directory must be a canonical absolute path.")

    # Reject symlinks/reparse points on the target directory and its existing ancestors
    probe = candidate
    for p in (probe, *probe.parents):
        if is_symlink_or_reparse_point(p):
            raise PermissionError(f"Symlink or reparse point rejected in target path: '{p.name}'.")

    if not candidate.exists() or not candidate.is_dir():
        raise FileNotFoundError(f"Selected local directory does not exist or is not a directory.")

    resolved = candidate.resolve()
    # Block OS system roots & critical system directories
    if resolved == resolved.anchor or len(resolved.parts) <= 1:
        raise PermissionError("Cannot target filesystem root as a project workspace.")
    low_str = str(resolved).lower().rstrip("\\/")
    forbidden_prefixes = (
        "c:\\windows",
        "c:\\program files",
        "c:\\program files (x86)",
        "/etc",
        "/usr",
        "/bin",
        "/sbin",
        "/sys",
        "/proc",
        "/dev",
    )
    if any(low_str == fp or low_str.startswith(fp + "\\") or low_str.startswith(fp + "/") for fp in forbidden_prefixes):
        raise PermissionError("Cannot initialize a project inside a protected OS directory.")

    # Block targeting DevPilot's own internal workspace root or backend directory
    ws_root = workspace_root_path(settings)
    backend_root = Path(__file__).resolve().parent.parent.parent
    for protected_root in (ws_root, backend_root):
        try:
            resolved.relative_to(protected_root)
            raise PermissionError(
                "Target local folder cannot reside inside DevPilot internal workspace or application directories."
            )
        except ValueError:
            pass

    if require_empty:
        entries = [p for p in resolved.iterdir() if p.name not in {".DS_Store", "Thumbs.db"}]
        if entries:
            raise ValueError(
                f"Selected directory '{resolved.name}' is not empty ({len(entries)} existing items). "
                "Use standard folder import for populated directories."
            )

    return resolved


def get_workspace_entry(settings: Settings, repository_id: str) -> Optional[Dict[str, Any]]:
    """Look up a registered workspace entry safely."""
    if not is_valid_uuid(repository_id):
        return None
    with _REGISTRY_LOCK:
        return _read_registry_unlocked(settings).get(repository_id)


def unregister_workspace_entry(settings: Settings, repository_id: str) -> None:
    """Remove a deleted repository from workspaces_registry.json if present."""
    with _REGISTRY_LOCK:
        registry = _read_registry_unlocked(settings)
        if repository_id in registry:
            registry.pop(repository_id, None)
            _write_registry_unlocked(settings, registry)


def detect_project_root_on_disk(workspace_dir: Path, settings: Settings) -> Path:
    """Infer canonical project root inside a repository workspace directory."""
    ignored_dirs = set(settings.IGNORED_DIRS) | INTERNAL_METADATA_DIRS
    if not workspace_dir.is_dir() or is_symlink_or_reparse_point(workspace_dir):
        return workspace_dir

    top_dirs = [
        p
        for p in workspace_dir.iterdir()
        if not is_symlink_or_reparse_point(p)
        and p.is_dir()
        and p.name not in ignored_dirs
    ]
    top_files = [
        p.name
        for p in workspace_dir.iterdir()
        if p.is_file()
        and not p.name.endswith(".tmp")
        and p.name.lower() not in INTERNAL_ROOT_FILES
    ]
    if len(top_dirs) == 1 and not top_files:
        return top_dirs[0]
    return workspace_dir


def _dir_has_non_meta_entries(root: Path) -> bool:
    """Return True if *root* contains at least one file outside DevPilot metadata/tmp."""
    if not root.is_dir() or is_symlink_or_reparse_point(root):
        return False
    for p in root.rglob("*"):
        if is_symlink_or_reparse_point(p) or not p.is_file():
            continue
        rel_parts = set(p.relative_to(root).parts)
        if rel_parts & INTERNAL_METADATA_DIRS:
            continue
        name_low = p.name.lower()
        if name_low.endswith(".tmp") or name_low in INTERNAL_ROOT_FILES:
            continue
        return True
    return False


def _validate_candidate_rel_path(
    rel_path: Optional[str],
    ws_root: Path,
    repo_base_dir: Path,
) -> Optional[Path]:
    """Validate that a stored relative workspace path stays inside repo_base_dir and exists."""
    if not rel_path or not isinstance(rel_path, str):
        return None
    norm = rel_path.replace("\\", "/").strip().lstrip("/")
    if not norm or ".." in norm.split("/") or "\x00" in norm:
        return None
    candidate = ws_root / norm
    if is_symlink_or_reparse_point(candidate):
        return None
    try:
        resolved = candidate.resolve()
        resolved.relative_to(repo_base_dir.resolve())
    except (OSError, ValueError):
        return None
    if not resolved.is_dir():
        return None
    return resolved


def resolve_canonical_workspace(
    settings: Settings,
    repository_id: str,
    *,
    reconcile_stale: bool = True,
) -> WorkspaceResolution:
    """Resolve the verified workspace_dir and project_root for *repository_id*.

    Checks DB RepositoryRecord.workspace_rel_path and workspaces_registry.json,
    enforces canonical WORKSPACE_DIR/<repository_id> containment and symlink
    safety, and safely reconciles stale/missing registry metadata to disk truth.
    """
    if not is_valid_uuid(repository_id):
        raise ValueError(f"Invalid repository ID format: '{repository_id}'")

    ws_root = workspace_root_path(settings)
    repo_base_dir = ws_root / repository_id
    if is_symlink_or_reparse_point(repo_base_dir):
        raise PermissionError(
            f"Workspace directory for repository '{repository_id}' is an unsafe symlink or reparse point."
        )
    resolved_base = repo_base_dir.resolve(strict=False)
    try:
        rel_base = resolved_base.relative_to(ws_root)
    except ValueError as exc:
        raise PermissionError(
            f"Repository workspace '{repository_id}' escapes WORKSPACE_DIR boundary."
        ) from exc
    if not rel_base.parts:
        raise PermissionError("Workspace resolution cannot target WORKSPACE_DIR root.")

    if not repo_base_dir.is_dir():
        raise FileNotFoundError(
            f"Repository workspace '{repository_id}' does not exist."
        )

    reg_entry = get_workspace_entry(settings, repository_id)
    db_rec: Optional[RepositoryRecord] = None
    db_rel_path: Optional[str] = None
    db_owner: Optional[str] = None
    db_org: Optional[str] = None
    db_name: Optional[str] = None
    db_project_type: str = "imported"
    db_source_type: str = "imported"
    try:
        with get_db_session(settings) as session:
            db_rec = session.get(RepositoryRecord, repository_id)
            if db_rec is not None:
                db_rel_path = db_rec.workspace_rel_path
                db_owner = db_rec.owner_user_id
                db_org = db_rec.organization_id
                db_name = db_rec.name
                db_project_type = db_rec.project_type or "imported"
                db_source_type = db_rec.source_type or "imported"
    except Exception as exc:
        logger.debug("DB lookup skipped during workspace resolution: %s", exc)

    disk_project_root = detect_project_root_on_disk(resolved_base, settings)
    disk_rel = disk_project_root.resolve().relative_to(ws_root).as_posix()

    reg_rel = reg_entry.get("workspace_rel_path") if reg_entry else None
    reg_candidate = _validate_candidate_rel_path(reg_rel, ws_root, resolved_base)
    db_candidate = _validate_candidate_rel_path(db_rel_path, ws_root, resolved_base)

    reconciled_stale = False
    stale_reasons = []

    # Choose best verified project_root inside resolved_base
    chosen_root: Optional[Path] = None
    for label, cand, raw_rel in (
        ("registry", reg_candidate, reg_rel),
        ("database", db_candidate, db_rel_path),
    ):
        if cand is not None:
            if cand.resolve() == resolved_base and disk_project_root.resolve() != resolved_base and _dir_has_non_meta_entries(disk_project_root):
                stale_reasons.append(f"{label} pointed to container root instead of '{disk_rel}'")
                reconciled_stale = True
            elif not _dir_has_non_meta_entries(cand) and _dir_has_non_meta_entries(disk_project_root):
                stale_reasons.append(f"{label} pointed to empty path '{raw_rel}' while files exist in '{disk_rel}'")
                reconciled_stale = True
            else:
                chosen_root = cand
                break
        elif raw_rel is not None:
            stale_reasons.append(f"{label} path '{raw_rel}' missing or out of bounds")
            reconciled_stale = True

    if chosen_root is None:
        chosen_root = disk_project_root
    chosen_rel = chosen_root.resolve().relative_to(ws_root).as_posix()

    if reg_entry is None and db_rec is not None:
        stale_reasons.append("missing workspaces_registry entry backfilled")
        reconciled_stale = True

    if reconcile_stale and (reconciled_stale or (reg_entry is None and (db_rec is not None or _dir_has_non_meta_entries(chosen_root)))):
        project_name = db_name or (reg_entry.get("project_name") if reg_entry else None) or chosen_root.name
        try:
            register_workspace_entry(
                settings,
                repository_id=repository_id,
                project_name=project_name,
                project_root=chosen_root,
                project_type=db_project_type,
                source_type=db_source_type,
                owner_user_id=db_owner,
                organization_id=db_org,
            )
        except Exception as exc:
            logger.warning("Could not update workspace registry for '%s': %s", repository_id, exc)

        if db_rec is not None and db_rel_path != chosen_rel:
            try:
                with get_db_session(settings) as session:
                    rec_upd = session.get(RepositoryRecord, repository_id)
                    if rec_upd is not None:
                        rec_upd.workspace_rel_path = chosen_rel
                        rec_upd.updated_at = datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                logger.warning("Could not reconcile DB workspace_rel_path for '%s': %s", repository_id, exc)

    return WorkspaceResolution(
        repository_id=repository_id,
        workspace_dir=resolved_base,
        project_root=chosen_root.resolve(),
        workspace_rel_path=chosen_rel,
        path_validation="RECOVERED_FROM_STALE" if stale_reasons else "VALID",
        reconciled_stale=reconciled_stale,
        source_exists=True,
        diagnostic_note="; ".join(stale_reasons) if stale_reasons else None,
    )
