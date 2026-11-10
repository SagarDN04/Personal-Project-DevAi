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

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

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
        self._backup_dir.mkdir(parents=True, exist_ok=True)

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
        resolved = self._safe_resolve(rel_path)

        if rel_path in self._manifest["modified"]:
            logger.debug("Backup already exists for '%s'; skipping.", rel_path)
            return

        if not resolved.exists():
            raise RollbackError(
                f"Cannot back up '{rel_path}': file does not exist. "
                "Use record_before_create for new files."
            )

        backup_key = self._make_backup_key(rel_path)
        backup_path = self._backup_dir / backup_key
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(resolved), str(backup_path))
        self._manifest["modified"][rel_path] = backup_key
        self._save_manifest()
        logger.debug("Backed up MODIFY target '%s' → '%s'.", rel_path, backup_key)

    def record_before_delete(self, rel_path: str) -> None:
        """Save current content of a file before it is deleted.

        Args:
            rel_path: Path relative to workspace_root.
        """
        self._assert_not_rolled_back()
        resolved = self._safe_resolve(rel_path)

        if rel_path in self._manifest["deleted"]:
            return

        if not resolved.exists():
            raise RollbackError(
                f"Cannot back up '{rel_path}' for delete: file does not exist."
            )

        backup_key = self._make_backup_key(rel_path, prefix="del")
        backup_path = self._backup_dir / backup_key
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(resolved), str(backup_path))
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

        # 1. Restore modified files from backup
        for rel_path, backup_key in self._manifest["modified"].items():
            try:
                target = self._safe_resolve(rel_path)
                backup_path = self._backup_dir / backup_key
                if not backup_path.exists():
                    errors.append(
                        f"Backup missing for modified file '{rel_path}': {backup_key}"
                    )
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(backup_path), str(target))
                files_restored.append(rel_path)
                logger.info("Restored modified file '%s'.", rel_path)
            except Exception as exc:
                errors.append(f"Failed to restore '{rel_path}': {exc}")
                logger.error("Rollback error restoring '%s': %s", rel_path, exc)

        # 2. Restore deleted files from backup
        for rel_path, backup_key in self._manifest["deleted"].items():
            try:
                target = self._safe_resolve(rel_path)
                backup_path = self._backup_dir / backup_key
                if not backup_path.exists():
                    errors.append(
                        f"Backup missing for deleted file '{rel_path}': {backup_key}"
                    )
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(backup_path), str(target))
                files_restored.append(rel_path)
                logger.info("Restored deleted file '%s'.", rel_path)
            except Exception as exc:
                errors.append(f"Failed to restore deleted file '{rel_path}': {exc}")
                logger.error("Rollback error restoring deleted '%s': %s", rel_path, exc)

        # 3. Remove created files
        for rel_path in self._manifest["created"]:
            try:
                target = self._safe_resolve(rel_path)
                if target.exists():
                    target.unlink()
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
        if manifest_path.exists():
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
        manifest_path = self._backup_dir / _MANIFEST_FILENAME
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(self._manifest, f, indent=2)

    # ------------------------------------------------------------------
    # Path safety helpers
    # ------------------------------------------------------------------

    def _safe_resolve(self, rel_path: str) -> Path:
        """Resolve rel_path under workspace_root and verify containment."""
        candidate = (self._workspace_root / rel_path).resolve()
        ws_str = str(self._workspace_root)
        cand_str = str(candidate)
        if not (cand_str == ws_str or cand_str.startswith(ws_str + "\\")):
            raise RollbackError(
                f"Path escape blocked in rollback: '{rel_path}' resolves to "
                f"'{cand_str}', which is outside workspace '{ws_str}'."
            )
        return candidate

    @staticmethod
    def _make_backup_key(rel_path: str, prefix: str = "mod") -> str:
        """Generate a unique backup filename that cannot contain path traversal."""
        safe = rel_path.replace("/", "_").replace("\\", "_").replace("..", "__")
        return f"{prefix}__{safe}"

    def _assert_not_rolled_back(self) -> None:
        if self._manifest.get("rolled_back"):
            raise RollbackError(
                f"Execution '{self._execution_id}' has already been rolled back; "
                "cannot record additional changes."
            )

