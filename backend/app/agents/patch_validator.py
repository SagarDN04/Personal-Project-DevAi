"""Patch Validator for DevPilot AI.

Validates generated code changes (CodeChange objects) before any filesystem
operation is attempted.  All path safety checks resolve paths to their
canonical absolute forms and confirm they remain inside the permitted
workspace directory.

Security guarantees:
- Absolute paths in target_file are always rejected.
- Path traversal sequences (../ etc.) are detected before and after resolution.
- Symlinks that escape the workspace are blocked.
- Protected filenames (.env, private keys, .git internals, etc.) are rejected.
- Oversized patches are rejected to prevent patch-bomb attacks.
- MODIFY/DELETE targets must exist; CREATE targets must not overwrite unless
  explicitly flagged (not permitted in Day 5).
"""

import logging
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Set, Tuple

from app.agents.path_safety import (
    assert_not_hardlinked,
    normalize_relative_target,
    resolve_safe_workspace_target,
)

from app.schemas.execution_schema import (
    ChangeType,
    CodeChange,
    PatchValidationResult,
    ValidationStatus,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants & configuration
# ---------------------------------------------------------------------------

# File / directory names that must never be modified
PROTECTED_NAMES: Set[str] = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.staging",
    ".env.production",
    ".env.test",
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    ".git",
    "manifest.json",
    "execution_state.json",
    ".execution.lock",
}

PROTECTED_EXTENSIONS: Set[str] = {
    ".pem",
    ".key",
    ".secret",
    ".p12",
    ".pfx",
    ".crt",
    ".cer",
    ".keystore",
    ".jks",
}

# Any path containing these components is blocked (after normalization)
PROTECTED_DIRS: Set[str] = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "_rollback",
    "executions",
    "plans",
}
_PROTECTED_DIRS_LOWER: Set[str] = {d.lower() for d in PROTECTED_DIRS}
_PROTECTED_NAMES_LOWER: Set[str] = {n.lower() for n in PROTECTED_NAMES}

# Maximum unified diff size (bytes)
MAX_DIFF_SIZE_BYTES = 256 * 1024  # 256 KB
# Maximum new_content size for CREATE (bytes)
MAX_CREATE_SIZE_BYTES = 512 * 1024  # 512 KB

# Pattern to detect obvious path traversal sequences before resolution
_TRAVERSAL_RE = re.compile(r"\.\.[/\\]|[/\\]\.\.")


SAFE_ENV_TEMPLATE_NAMES: Set[str] = {
    ".env.example",
    ".env.sample",
    ".env.template",
}

def check_protected_relative_path(clean_parts: Tuple[str, ...]) -> Optional[str]:
    """Return an error reason if any normalized path part or leaf targets a protected resource."""
    for part in clean_parts:
        if part.rstrip(". ").lower() in _PROTECTED_DIRS_LOWER:
            return f"Target path passes through protected directory '{part}'."

    if not clean_parts:
        return None

    leaf_name = clean_parts[-1].rstrip(". ")
    leaf_lower = leaf_name.lower()
    if leaf_lower in _PROTECTED_NAMES_LOWER:
        return f"Modification of protected file '{leaf_name}' is not permitted."
    if leaf_lower.startswith(".env") and leaf_lower not in SAFE_ENV_TEMPLATE_NAMES:
        return f"Modification of environment file '{leaf_name}' is not permitted."

    suffix = Path(leaf_name).suffix.lower()
    if suffix in PROTECTED_EXTENSIONS:
        return (
            f"Modification of files with extension '{suffix}' "
            f"(credential/certificate file) is not permitted."
        )
    return None


class PatchValidator:
    """Validates CodeChange objects against security and correctness rules.

    Every check runs against the resolved absolute path.  String-matching
    alone is never the final arbiter of path safety.
    """

    def __init__(self, workspace_root: Path) -> None:
        """
        Args:
            workspace_root: Absolute Path to the isolated execution workspace.
                            All target files must resolve to paths underneath this root.
        """
        self._workspace_root: Path = workspace_root.resolve()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def validate(
        self, change: CodeChange, plan_task_ids: Optional[Set[str]] = None
    ) -> PatchValidationResult:
        """Validate a single CodeChange.

        Args:
            change: The code change to validate.
            plan_task_ids: Optional set of task IDs from the approved plan.
                           When provided, task_id membership is verified.

        Returns:
            PatchValidationResult with status VALID, INVALID, or REJECTED.
        """
        now_iso = datetime.now(timezone.utc).isoformat()
        warnings: List[str] = []

        # 1. Task ID membership check
        if plan_task_ids is not None and change.task_id not in plan_task_ids:
            return self._reject(
                change,
                now_iso,
                f"task_id '{change.task_id}' is not part of the approved plan.",
            )

        # 2. target_file non-empty & cross-platform lexical normalization (blocks '/', '\', UNC, drives, '..', '.')
        try:
            clean_rel, clean_parts = normalize_relative_target(
                change.target_file, error_cls=PermissionError
            )
        except PermissionError as exc:
            return self._reject(change, now_iso, str(exc))

        # 3 & 4. Protected directory, filename, and extension check (case-insensitive)
        protection_error = check_protected_relative_path(clean_parts)
        if protection_error:
            return self._reject(change, now_iso, protection_error)

        # 5. Canonical workspace containment + fail-closed symlink/junction/hardlink check
        try:
            resolved = resolve_safe_workspace_target(
                self._workspace_root,
                clean_rel,
                check_existing_hardlink=True,
                error_cls=PermissionError,
            )
        except PermissionError as exc:
            return self._reject(change, now_iso, str(exc))
        except Exception as exc:
            return self._reject(change, now_iso, f"Path resolution failed: {exc}")

        # 6. Re-verify protected filename / extension / dir on resolved canonical path
        protection_error = self._check_protected(resolved)
        if protection_error:
            return self._reject(change, now_iso, protection_error)

        for part in resolved.relative_to(self._workspace_root).parts:
            if part.rstrip(". ").lower() in _PROTECTED_DIRS_LOWER:
                return self._reject(
                    change,
                    now_iso,
                    f"Target path passes through protected directory '{part}'.",
                )

        # 7. Change-type specific checks
        try:
            type_error = self._check_change_type_rules(change, resolved, warnings)
        except PermissionError as exc:
            return self._reject(change, now_iso, str(exc))
        if type_error:
            return self._reject(change, now_iso, type_error)

        # 8. Size limits
        size_error = self._check_size_limits(change)
        if size_error:
            return self._reject(change, now_iso, size_error)

        return PatchValidationResult(
            task_id=change.task_id,
            target_file=change.target_file,
            change_type=change.change_type,
            status=ValidationStatus.VALID,
            rejection_reason=None,
            warnings=warnings,
            resolved_path=None,  # Do not expose resolved path in API responses
            validated_at=now_iso,
        )

    def validate_batch(
        self,
        changes: List[CodeChange],
        plan_task_ids: Optional[Set[str]] = None,
    ) -> List[PatchValidationResult]:
        """Validate a list of changes and return one result per change."""
        return [self.validate(c, plan_task_ids) for c in changes]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _check_symlink_escape(self, path: Path) -> None:
        """Verify no path component from workspace_root to *path* is a symlink or reparse point."""
        try:
            rel_path = path.relative_to(self._workspace_root)
        except ValueError as exc:
            raise PermissionError(
                f"Path '{path}' is not under workspace root '{self._workspace_root}'."
            ) from exc

        resolve_safe_workspace_target(
            self._workspace_root,
            rel_path.as_posix(),
            check_existing_hardlink=False,
            error_cls=PermissionError,
        )

    def _check_protected(self, resolved: Path) -> Optional[str]:
        """Return an error string if the resolved path hits a protected name or extension."""
        name = resolved.name.rstrip(". ")
        suffix = Path(name).suffix.lower()

        if name.lower() in _PROTECTED_NAMES_LOWER:
            return f"Modification of protected file '{name}' is not permitted."

        # Also block any .env.* variant (except safe example/sample/template files)
        if name.lower().startswith(".env") and name.lower() not in SAFE_ENV_TEMPLATE_NAMES:
            return f"Modification of environment file '{name}' is not permitted."

        if suffix in PROTECTED_EXTENSIONS:
            return (
                f"Modification of files with extension '{suffix}' "
                f"(credential/certificate file) is not permitted."
            )

        return None

    def _check_change_type_rules(
        self, change: CodeChange, resolved: Path, warnings: List[str]
    ) -> Optional[str]:
        """Return error string if change-type specific rules are violated."""
        if change.change_type == ChangeType.MODIFY:
            if not os.path.lexists(resolved):
                return (
                    f"MODIFY target '{change.target_file}' does not exist in workspace. "
                    "Cannot patch a nonexistent file."
                )
            st = assert_not_hardlinked(resolved, change.target_file, error_cls=PermissionError)
            if not stat.S_ISREG(st.st_mode):
                return (
                    f"MODIFY target '{change.target_file}' is not a regular file."
                )
            if not change.unified_diff.strip():
                return "MODIFY change has an empty unified_diff — nothing to apply."

            # Header verification: reject patches whose diff header targets a different file
            header_mismatch = self._validate_diff_header_target(
                change.unified_diff, change.target_file
            )
            if header_mismatch:
                return header_mismatch

        elif change.change_type == ChangeType.DELETE:
            if not os.path.lexists(resolved):
                return (
                    f"DELETE target '{change.target_file}' does not exist in workspace."
                )
            assert_not_hardlinked(resolved, change.target_file, error_cls=PermissionError)

        elif change.change_type == ChangeType.CREATE:
            if os.path.lexists(resolved):
                assert_not_hardlinked(resolved, change.target_file, error_cls=PermissionError)
                return (
                    f"CREATE target '{change.target_file}' already exists in workspace. "
                    "CREATE must not overwrite existing files; use MODIFY instead."
                )
            if change.new_content is None:
                return "CREATE change must provide new_content."

        return None

    @staticmethod
    def _validate_diff_header_target(
        diff_text: str, declared_target: str
    ) -> Optional[str]:
        """Verify that diff header lines (--- and +++) match the declared target file."""
        norm_declared = declared_target.replace("\\", "/").strip().lstrip("/")

        for line in diff_text.splitlines():
            if line.startswith("--- ") or line.startswith("+++ "):
                raw_path = line[4:].strip()
                # Split off timestamp or extra attributes
                if "\t" in raw_path:
                    raw_path = raw_path.split("\t", 1)[0].strip()
                elif " " in raw_path:
                    raw_path = raw_path.split(" ", 1)[0].strip()

                raw_path = raw_path.strip("\"'")
                if raw_path in ("/dev/null", "dev/null"):
                    continue

                # Strip git a/ or b/ prefixes
                if raw_path.startswith("a/") or raw_path.startswith("b/"):
                    clean_path = raw_path[2:]
                else:
                    clean_path = raw_path

                clean_path = clean_path.replace("\\", "/").strip().lstrip("/")

                if clean_path and clean_path != norm_declared:
                    # Allow matching if one is a suffix of the other (subpath match)
                    if not (norm_declared.endswith(clean_path) or clean_path.endswith(norm_declared)):
                        return (
                            f"Patch header mismatch: diff header targets '{clean_path}' "
                            f"but declared target_file is '{declared_target}'."
                        )
        return None

    def _check_size_limits(self, change: CodeChange) -> Optional[str]:
        """Enforce patch and file size limits."""
        if change.change_type == ChangeType.MODIFY:
            diff_bytes = len(change.unified_diff.encode("utf-8"))
            if diff_bytes > MAX_DIFF_SIZE_BYTES:
                return (
                    f"Unified diff exceeds maximum allowed size "
                    f"({diff_bytes} bytes > {MAX_DIFF_SIZE_BYTES} bytes limit)."
                )

        elif change.change_type == ChangeType.CREATE and change.new_content is not None:
            content_bytes = len(change.new_content.encode("utf-8"))
            if content_bytes > MAX_CREATE_SIZE_BYTES:
                return (
                    f"New file content exceeds maximum allowed size "
                    f"({content_bytes} bytes > {MAX_CREATE_SIZE_BYTES} bytes limit)."
                )

        return None

    # ------------------------------------------------------------------
    # Result builders
    # ------------------------------------------------------------------

    @staticmethod
    def _reject(
        change: CodeChange, validated_at: str, reason: str
    ) -> PatchValidationResult:
        logger.warning(
            "PatchValidator: REJECTED change for task '%s', file '%s': %s",
            change.task_id,
            change.target_file,
            reason,
        )
        return PatchValidationResult(
            task_id=change.task_id,
            target_file=change.target_file,
            change_type=change.change_type,
            status=ValidationStatus.REJECTED,
            rejection_reason=reason,
            warnings=[],
            resolved_path=None,
            validated_at=validated_at,
        )

