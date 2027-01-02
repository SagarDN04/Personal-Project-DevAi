"""Workspace Manager Service for DevPilot AI.

Coordinates unique workspace allocation, persistent repository-to-workspace
mapping, collision-free intelligent project scaffolding, AST indexing
registration, and security boundary enforcement.
"""

import json
import logging
import os
import threading
import uuid
import venv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends

from app.agents.path_safety import (
    is_symlink_or_reparse_point,
    normalize_relative_target,
    safe_write_bytes,
)
from app.core.config import Settings, get_settings
from app.core.database import LOCAL_WORKSPACE_USER_ID
from app.core.security import ActorContext, verify_repository_ownership
from app.schemas.repository_schema import is_valid_uuid
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService, get_llm_service
from app.services.project_scaffolder import ProjectScaffolder, ScaffoldPlan
from app.services.repository_service import RepositorySecurityError, RepositoryService
from app.services.workspace_registry import (
    _REGISTRY_FILENAME,
    get_workspace_entry,
    register_workspace_entry,
    resolve_canonical_workspace,
    unregister_workspace_entry,
)

logger = logging.getLogger(__name__)

_REGISTRY_FILENAME = "workspaces_registry.json"
_REGISTRY_LOCK = threading.Lock()


class WorkspaceManager:
    """Manages isolated project workspaces, registry mappings, and autonomous initialization."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        llm_service: Optional[LLMService] = None,
        repository_service: Optional[RepositoryService] = None,
        code_indexer: Optional[CodeIndexer] = None,
        scaffolder: Optional[ProjectScaffolder] = None,
    ):
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service()
        self.repository_service = repository_service or RepositoryService(
            settings=self.settings,
            llm_service=self.llm_service,
        )
        self.code_indexer = code_indexer or CodeIndexer(settings=self.settings)
        self.scaffolder = scaffolder or ProjectScaffolder()

    def _workspace_root(self) -> Path:
        root_raw = Path(self.settings.WORKSPACE_DIR)
        if is_symlink_or_reparse_point(root_raw):
            raise RepositorySecurityError(
                f"WORKSPACE_DIR is a symlink or reparse point: '{root_raw}'"
            )
        root_raw.mkdir(parents=True, exist_ok=True)
        return root_raw.resolve()

    def _registry_path(self) -> Path:
        return self._workspace_root() / _REGISTRY_FILENAME

    def _read_registry(self) -> Dict[str, Dict[str, Any]]:
        reg_path = self._registry_path()
        if not reg_path.is_file() or is_symlink_or_reparse_point(reg_path):
            return {}
        try:
            data = json.loads(reg_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Could not read workspace registry: %s", exc)
            return {}

    def _write_registry(self, registry: Dict[str, Dict[str, Any]]) -> None:
        reg_path = self._registry_path()
        if is_symlink_or_reparse_point(reg_path):
            raise RepositorySecurityError("Workspace registry path is a symlink or reparse point.")
        reg_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")

    def register_workspace(
        self,
        *,
        repository_id: str,
        project_name: str,
        project_root: Path,
        project_type: str,
        source_type: str = "scaffolded",
        owner_user_id: Optional[str] = None,
        organization_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist repository_id -> relative workspace & ownership mapping in workspaces_registry.json."""
        return register_workspace_entry(
            self.settings,
            repository_id=repository_id,
            project_name=project_name,
            project_root=project_root,
            project_type=project_type,
            source_type=source_type,
            owner_user_id=owner_user_id,
            organization_id=organization_id,
        )

    def get_workspace_mapping(self, repository_id: str) -> Optional[Dict[str, Any]]:
        """Look up registered workspace metadata for *repository_id*, reconciling if stale."""
        if not is_valid_uuid(repository_id):
            return None
        ws_dir = self._workspace_root() / repository_id
        if ws_dir.is_dir() and not is_symlink_or_reparse_point(ws_dir):
            try:
                resolve_canonical_workspace(self.settings, repository_id, reconcile_stale=True)
            except Exception:
                pass
        return get_workspace_entry(self.settings, repository_id)

    def unregister_workspace(self, repository_id: str) -> None:
        """Remove a deleted repository from workspaces_registry.json if present."""
        unregister_workspace_entry(self.settings, repository_id)

    def allocate_unique_workspace(self, project_name: str) -> tuple[str, Path, Path, str]:
        """Allocate a collision-free repository_id and isolated project_root directory."""
        clean_name = self.repository_service._sanitize_folder_name(project_name)
        ws_root = self._workspace_root()

        for _ in range(5):
            repo_id = str(uuid.uuid4())
            workspace_dir = ws_root / repo_id
            if not os.path.lexists(workspace_dir):
                break
        else:
            raise RuntimeError("Could not allocate a unique repository workspace ID.")

        workspace_dir.mkdir(parents=True, exist_ok=False)
        if is_symlink_or_reparse_point(workspace_dir):
            raise RepositorySecurityError("Allocated workspace directory is a symlink or reparse point.")

        project_root = workspace_dir / clean_name
        project_root.mkdir(parents=True, exist_ok=False)
        if is_symlink_or_reparse_point(project_root):
            raise RepositorySecurityError("Allocated project root is a symlink or reparse point.")

        return repo_id, workspace_dir, project_root, clean_name

    def _write_scaffold_files(self, project_root: Path, files: Dict[str, str]) -> List[str]:
        """Write scaffold files strictly inside *project_root* without overwriting existing files."""
        created: List[str] = []
        for raw_rel, content in files.items():
            norm_rel, _ = normalize_relative_target(
                raw_rel, error_cls=RepositorySecurityError
            )
            safe_write_bytes(
                project_root,
                norm_rel,
                content.encode("utf-8"),
                create_parents=True,
                allow_existing=False,
                error_cls=RepositorySecurityError,
            )
            created.append(norm_rel)
        return created

    def _maybe_prepare_python_venv(
        self,
        project_root: Path,
        template_id: str,
        authorize_env_init: bool,
    ) -> Optional[str]:
        """Optionally create an isolated Python .venv without downloading/executing untrusted packages."""
        if not authorize_env_init:
            return None
        if template_id not in {"python_fastapi", "python_django", "react_fastapi"}:
            return None

        venv_target = (
            project_root / "backend" / ".venv"
            if template_id == "react_fastapi"
            else project_root / ".venv"
        )
        if os.path.lexists(venv_target):
            return None
        venv.create(str(venv_target), with_pip=False)
        return venv_target.relative_to(project_root).as_posix()

    def create_project(
        self,
        *,
        project_name: str,
        description: str,
        project_type: Optional[str] = None,
        authorize_env_init: bool = False,
        owner_user_id: Optional[str] = None,
        organization_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create, scaffold, register, scan, and AST-index an autonomous new project."""
        clean_name = self.repository_service._sanitize_folder_name(project_name)
        plan: ScaffoldPlan = self.scaffolder.generate_scaffold(
            project_name=clean_name,
            description=description,
            project_type=project_type,
        )

        repo_id, workspace_dir, project_root, safe_name = self.allocate_unique_workspace(
            clean_name
        )

        try:
            created_files = self._write_scaffold_files(project_root, plan.files)
            venv_rel = self._maybe_prepare_python_venv(
                project_root=project_root,
                template_id=plan.template_id,
                authorize_env_init=authorize_env_init,
            )

            analysis = self.repository_service._finalize_workspace_ingestion(
                repo_id=repo_id,
                workspace_dir=workspace_dir,
                project_root=project_root,
                inferred_name=safe_name,
                owner_user_id=owner_user_id,
                organization_id=organization_id,
                project_type=plan.template_id,
                source_type="autonomous_scaffold",
            )

            self.register_workspace(
                repository_id=repo_id,
                project_name=safe_name,
                project_root=project_root,
                project_type=plan.template_id,
                source_type="autonomous_scaffold",
                owner_user_id=owner_user_id,
                organization_id=organization_id,
            )

            code_index = self.code_indexer.index_repository(repo_id, force_reindex=True)

            env_setup = dict(plan.environment_setup)
            if venv_rel:
                env_setup["venv_created"] = venv_rel

            return {
                **analysis,
                "project_type": plan.template_id,
                "template_label": plan.template_label,
                "created_files": created_files,
                "indexed_files_count": code_index.total_files_indexed,
                "environment_setup": env_setup,
            }
        except Exception as exc:
            logger.error("Autonomous project creation failed for '%s': %s", project_name, exc)
            self.unregister_workspace(repo_id)
            self.repository_service._cleanup_failed_workspace(workspace_dir)
            raise

    def scaffold_into_empty_workspace(
        self,
        *,
        repository_id: str,
        description: str,
        project_type: Optional[str] = None,
        actor: Optional[ActorContext] = None,
    ) -> Dict[str, Any]:
        """Scaffold a starter project inside an existing EMPTY workspace without replacing existing files."""
        if not is_valid_uuid(repository_id):
            raise ValueError(f"Invalid repository ID format: '{repository_id}'")

        existing_rec = None
        if actor is not None:
            existing_rec = verify_repository_ownership(
                repository_id=repository_id,
                actor=actor,
                settings=self.settings,
                action="scaffold_into_empty_workspace",
            )

        ws_root = self._workspace_root()
        workspace_dir = ws_root / repository_id
        if is_symlink_or_reparse_point(workspace_dir) or not workspace_dir.is_dir():
            raise FileNotFoundError(f"Repository workspace '{repository_id}' does not exist.")

        ignored_dirs = set(self.settings.IGNORED_DIRS)
        top_dirs = [
            p
            for p in workspace_dir.iterdir()
            if not is_symlink_or_reparse_point(p)
            and p.is_dir()
            and p.name not in ignored_dirs
            and p.name not in {"executions", "plans", "validations", "_rollback"}
        ]
        project_root = top_dirs[0] if len(top_dirs) == 1 else workspace_dir
        project_name = project_root.name if project_root != workspace_dir else "devpilot-project"

        # Safety check: refuse to overwrite an existing non-empty project
        existing_entries = [
            p
            for p in project_root.rglob("*")
            if p.is_file()
            and p.name
            not in {
                "devpilot_analysis.json",
                "code_index.json",
                "symbols.json",
                "dependency_graph.json",
            }
        ]
        if existing_entries:
            raise RepositorySecurityError(
                "Workspace already contains project files; refusing to overwrite existing files with starter templates."
            )

        plan = self.scaffolder.generate_scaffold(
            project_name=project_name,
            description=description,
            project_type=project_type,
        )
        created_files = self._write_scaffold_files(project_root, plan.files)

        eff_owner = (
            existing_rec.owner_user_id
            if existing_rec is not None
            else (actor.user_id if actor is not None else None)
        )
        eff_org = existing_rec.organization_id if existing_rec is not None else None
        analysis = self.repository_service._finalize_workspace_ingestion(
            repo_id=repository_id,
            workspace_dir=workspace_dir,
            project_root=project_root,
            inferred_name=project_name,
            owner_user_id=eff_owner,
            organization_id=eff_org,
            project_type=plan.template_id,
            source_type="autonomous_scaffold",
        )
        self.register_workspace(
            repository_id=repository_id,
            project_name=project_name,
            project_root=project_root,
            project_type=plan.template_id,
            source_type="autonomous_scaffold",
            owner_user_id=eff_owner,
            organization_id=eff_org,
        )
        code_index = self.code_indexer.index_repository(repository_id, force_reindex=True)

        return {
            **analysis,
            "project_type": plan.template_id,
            "template_label": plan.template_label,
            "created_files": created_files,
            "indexed_files_count": code_index.total_files_indexed,
            "environment_setup": plan.environment_setup,
        }


_workspace_manager_instance: Optional[WorkspaceManager] = None


def get_workspace_manager(
    settings: Settings = Depends(get_settings),
) -> WorkspaceManager:
    """FastAPI dependency provider for WorkspaceManager."""
    global _workspace_manager_instance
    if _workspace_manager_instance is None or _workspace_manager_instance.settings != settings:
        _workspace_manager_instance = WorkspaceManager(settings=settings)
    return _workspace_manager_instance
