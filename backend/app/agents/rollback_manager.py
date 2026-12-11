"""Rollback Manager for DevPilot AI.

Records the pre-execution state of every file that will be modified during an
execution run and restores those states on request.

Safety invariants:
- Backup storage is kept exclusively inside the execution workspace's
  _rollback/ subdirectory.
- All restore paths are re-validated against the workspace root before
  writing.
- Rollback is idempotent-safe: a second call after a successful rollback
  returns a clear error rather than silently re-running.
- Created files are tracked and removed (not restored) on rollback.
- Deleted files are tracked with their saved content and recreated on
  rollback.
"""

import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from app.agents.path_safety import (
    assert_not_hardlinked,
    is_symlink_or_reparse_point,
    resolve_safe_workspace_target,
    safe_delete_file,
    safe_read_bytes,
    safe_write_bytes,
)

logger = logging.getLogger(__name__)

# Subdirectory inside the workspace used for rollback snapshots
_ROLLBACK_DIR_NAME = "_rollback"
# Manifest filename that records all backup metadata
_MANIFEST_FILENAME = "manifest.json"


class RollbackError(Exception):
    """Raised when a rollback operation cannot be completed safely."""


class RollbackManager:
    """Records pre-execution file snapshots and restores them on demand.

    One RollbackManager instance corresponds to one execution run.  Its
    backup directory is `{workspace_root}/_rollback/{execution_id}/`.
    """

    def __init__(self, workspace_root: Path, execution_id: str) -> None:
        """
        Args:
            workspace_root: Absolute path to the isolated execution workspace.
            execution_id: Unique ID for this execution run (used to namespace backups).
        """
        self._workspace_root: Path = workspace_root.resolve()
        self._execution_id: str = execution_id
        self._backup_dir: Path = (
            self._workspace_root / _ROLLBACK_DIR_NAME / execution_id
        )
        self._assert_backup_dir_safe()
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        self._assert_backup_dir_safe()

        # Manifest tracking
        # "created": files that did not exist before execution (remove on rollback)
        # "modified": {rel_path → backup_key} files backed up before modification
        # "deleted": {rel_path → backup_key} files backed up before deletion
        self._manifest: Dict = {
            "execution_id": execution_id,
            "created": [],
            "modified": {},
            "deleted": {},
            "rolled_back": False,
        }
        self._load_or_init_manifest()

    # ------------------------------------------------------------------
    # Recording methods  (called before applying each change)
    # ------------------------------------------------------------------

    def record_before_modify(self, rel_path: str) -> None:
        """Save current content of a file before it is modified.

        Args:
            rel_path: Path relative to workspace_root.
        """
        self._assert_not_rolled_back()
        self._assert_backup_dir_safe()

        if rel_path in self._manifest["modified"]:
            logger.debug("Backup already exists for '%s'; skipping.", rel_path)
            return

        try:
            content = safe_read_bytes(
                self._workspace_root, rel_path, error_cls=RollbackError
            )
        except FileNotFoundError as exc:
            raise RollbackError(
                f"Cannot back up '{rel_path}': file does not exist. "
                "Use record_before_create for new files."
            ) from exc

        backup_key = self._make_backup_key(rel_path)
        backup_path = self._backup_dir / backup_key
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(backup_path):
            assert_not_hardlinked(backup_path, backup_key, error_cls=RollbackError)
        backup_path.write_bytes(content)
        self._manifest["modified"][rel_path] = backup_key
        self._save_manifest()
        logger.debug("Backed up MODIFY target '%s' → '%s'.", rel_path, backup_key)

    def record_before_delete(self, rel_path: str) -> None:
        """Save current content of a file before it is deleted.

        Args:
            rel_path: Path relative to workspace_root.
        """
        self._assert_not_rolled_back()
        self._assert_backup_dir_safe()

        if rel_path in self._manifest["deleted"]:
            return

        try:
            content = safe_read_bytes(
                self._workspace_root, rel_path, error_cls=RollbackError
            )
        except FileNotFoundError as exc:
            raise RollbackError(
                f"Cannot back up '{rel_path}' for delete: file does not exist."
            ) from exc

        backup_key = self._make_backup_key(rel_path, prefix="del")
        backup_path = self._backup_dir / backup_key
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(backup_path):
            assert_not_hardlinked(backup_path, backup_key, error_cls=RollbackError)
        backup_path.write_bytes(content)
        self._manifest["deleted"][rel_path] = backup_key
        self._save_manifest()
        logger.debug("Backed up DELETE target '%s' → '%s'.", rel_path, backup_key)

    def record_created(self, rel_path: str) -> None:
        """Mark a file as newly created so it can be removed on rollback.

        Args:
            rel_path: Path relative to workspace_root.
        """
        self._assert_not_rolled_back()
        if rel_path not in self._manifest["created"]:
            self._manifest["created"].append(rel_path)
            self._save_manifest()
            logger.debug("Registered CREATE file '%s' for rollback tracking.", rel_path)

    # ------------------------------------------------------------------
    # Rollback
    # ------------------------------------------------------------------

    def rollback(self) -> Dict:
        """Restore pre-execution state of all recorded files.

        Returns:
            Dict with keys: files_restored, files_removed, errors, rolled_back_at.

        Raises:
            RollbackError: If rollback was already completed.
        """
        if self._manifest.get("rolled_back"):
            raise RollbackError(
                f"Execution '{self._execution_id}' has already been rolled back. "
                "Repeated rollback is not permitted."
            )

        files_restored: List[str] = []
        files_removed: List[str] = []
        errors: List[str] = []

        self._assert_backup_dir_safe()

        # 1. Restore modified files from backup using TOCTOU-hardened safe_write_bytes
        for rel_path, backup_key in self._manifest["modified"].items():
            try:
                backup_path = self._backup_dir / backup_key
                if not backup_path.exists() or is_symlink_or_reparse_point(backup_path):
                    errors.append(
                        f"Backup missing or unsafe for modified file '{rel_path}': {backup_key}"
                    )
                    continue
                safe_write_bytes(
                    self._workspace_root,
                    rel_path,
                    backup_path.read_bytes(),
                    create_parents=True,
                    allow_existing=True,
                    error_cls=RollbackError,
                )
                files_restored.append(rel_path)
                logger.info("Restored modified file '%s'.", rel_path)
            except Exception as exc:
                errors.append(f"Failed to restore '{rel_path}': {exc}")
                logger.error("Rollback error restoring '%s': %s", rel_path, exc)

        # 2. Restore deleted files from backup using TOCTOU-hardened safe_write_bytes
        for rel_path, backup_key in self._manifest["deleted"].items():
            try:
                backup_path = self._backup_dir / backup_key
                if not backup_path.exists() or is_symlink_or_reparse_point(backup_path):
                    errors.append(
                        f"Backup missing or unsafe for deleted file '{rel_path}': {backup_key}"
                    )
                    continue
                safe_write_bytes(
                    self._workspace_root,
                    rel_path,
                    backup_path.read_bytes(),
                    create_parents=True,
                    allow_existing=True,
                    error_cls=RollbackError,
                )
                files_restored.append(rel_path)
                logger.info("Restored deleted file '%s'.", rel_path)
            except Exception as exc:
                errors.append(f"Failed to restore deleted file '{rel_path}': {exc}")
                logger.error("Rollback error restoring deleted '%s': %s", rel_path, exc)

        # 3. Remove created files using TOCTOU-hardened safe_delete_file
        for rel_path in self._manifest["created"]:
            try:
                removed = safe_delete_file(
                    self._workspace_root,
                    rel_path,
                    missing_ok=True,
                    error_cls=RollbackError,
                )
                if removed:
                    files_removed.append(rel_path)
                    logger.info("Removed created file '%s' during rollback.", rel_path)
                else:
                    logger.debug(
                        "Created file '%s' already absent; skipping removal.", rel_path
                    )
            except Exception as exc:
                errors.append(f"Failed to remove created file '{rel_path}': {exc}")
                logger.error(
                    "Rollback error removing created file '%s': %s", rel_path, exc
                )

        # Mark rollback complete regardless of partial errors (best-effort)
        self._manifest["rolled_back"] = True
        self._manifest["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
        self._save_manifest()

        return {
            "files_restored": files_restored,
            "files_removed": files_removed,
            "errors": errors,
            "rolled_back_at": self._manifest["rolled_back_at"],
        }

    # ------------------------------------------------------------------
    # State inspection
    # ------------------------------------------------------------------

    @property
    def is_rolled_back(self) -> bool:
        return bool(self._manifest.get("rolled_back"))

    @property
    def has_snapshots(self) -> bool:
        return bool(
            self._manifest["created"]
            or self._manifest["modified"]
            or self._manifest["deleted"]
        )

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _load_or_init_manifest(self) -> None:
        manifest_path = self._backup_dir / _MANIFEST_FILENAME
        if os.path.lexists(manifest_path):
            assert_not_hardlinked(manifest_path, _MANIFEST_FILENAME, error_cls=RollbackError)
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    self._manifest = json.load(f)
                logger.debug(
                    "Loaded existing rollback manifest for execution '%s'.",
                    self._execution_id,
                )
                return
            except Exception as exc:
                logger.warning(
                    "Could not load rollback manifest, re-initialising: %s", exc
                )
        self._save_manifest()

    def _save_manifest(self) -> None:
        self._assert_backup_dir_safe()
        manifest_path = self._backup_dir / _MANIFEST_FILENAME
        if os.path.lexists(manifest_path):
            assert_not_hardlinked(manifest_path, _MANIFEST_FILENAME, error_cls=RollbackError)
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(self._manifest, f, indent=2)

    # ------------------------------------------------------------------
    # Path safety helpers
    # ------------------------------------------------------------------

    def _assert_backup_dir_safe(self) -> None:
        rollback_parent = self._workspace_root / _ROLLBACK_DIR_NAME
        if is_symlink_or_reparse_point(self._workspace_root):
            raise RollbackError("Symlink detected at workspace root during rollback.")
        if is_symlink_or_reparse_point(rollback_parent):
            raise RollbackError("Symlink detected at '_rollback' directory.")
        if is_symlink_or_reparse_point(self._backup_dir):
            raise RollbackError("Symlink detected at execution rollback backup directory.")

    def _safe_resolve(self, rel_path: str) -> Path:
        """Resolve rel_path under workspace_root using cross-platform symlink-safe containment."""
        return resolve_safe_workspace_target(
            self._workspace_root,
            rel_path,
            check_existing_hardlink=True,
            error_cls=RollbackError,
        )

    @staticmethod
    def _make_backup_key(rel_path: str, prefix: str = "mod") -> str:
        """Generate a unique collision-resistant backup filename without traversal."""
        norm = rel_path.replace("\\", "/")
        digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]
        safe = norm.replace("/", "_").replace("..", "__")
        return f"{prefix}__{digest}__{safe}"

    def _assert_not_rolled_back(self) -> None:
        if self._manifest.get("rolled_back"):
            raise RollbackError(
                f"Execution '{self._execution_id}' has already been rolled back; "
                "cannot record additional changes."
            )

