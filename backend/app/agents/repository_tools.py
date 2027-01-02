"""Controlled workspace tools for DevPilot AI's repository-aware agent.

Every filesystem and execution tool is strictly confined to the active
repository workspace using path_safety.py and SandboxManager (Docker-only,
zero host fallback). Write and destructive tools are hard-blocked in
read-only analysis mode, and destructive deletions require explicit confirmation.
"""

import json
import logging
import os
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.agents.path_safety import (
    is_symlink_or_reparse_point,
    normalize_relative_target,
    resolve_safe_workspace_target,
    safe_delete_file,
    safe_modify_text,
    safe_read_bytes,
    safe_write_bytes,
)
from app.agents.test_command_detector import TestCommandDetector
from app.core.config import Settings, get_settings
from app.core.security import ActorContext
from app.schemas.validation_schema import TestFramework
from app.services.code_indexer import CodeIndexer, get_code_indexer
from app.services.repository_context_engine import (
    RepositoryAccessError,
    RepositoryContextEngine,
)
from app.services.sandbox_manager import (
    ALLOWED_EXACT_COMMANDS,
    SandboxManager,
    SandboxUnavailableError,
)

logger = logging.getLogger(__name__)

_READ_ONLY_TOOL_NAMES: Set[str] = {
    "list_files",
    "read_file",
    "search_files",
    "search_code",
    "inspect_project",
    "inspect_dependencies",
    "inspect_api",
    "inspect_database",
}

_WRITE_TOOL_NAMES: Set[str] = {
    "create_file",
    "edit_file",
    "delete_file",
    "scaffold_project",
}

_EXECUTION_TOOL_NAMES: Set[str] = {
    "run_tests",
    "run_terminal_command",
}


class WorkspaceToolRegistry:
    """Executes controlled workspace tools within an isolated repository."""

    def __init__(
        self,
        repository_id: str,
        *,
        read_only: bool = True,
        confirm_destructive: bool = False,
        settings: Optional[Settings] = None,
        context_engine: Optional[RepositoryContextEngine] = None,
        code_indexer: Optional[CodeIndexer] = None,
        sandbox_manager: Optional[SandboxManager] = None,
        actor: Optional[ActorContext] = None,
        workspace_override: Optional[Path] = None,
    ):
        self.repository_id = repository_id
        self.read_only = read_only
        self.confirm_destructive = confirm_destructive
        self.actor = actor
        self.workspace_override = workspace_override
        self.settings = settings or get_settings()
        self.code_indexer = code_indexer or CodeIndexer(settings=self.settings)
        self.context_engine = context_engine or RepositoryContextEngine(
            settings=self.settings,
            code_indexer=self.code_indexer,
        )
        self._sandbox_manager = sandbox_manager
        self.detector = TestCommandDetector()

        # Verify workspace exists, ownership matches actor, and path is safe immediately
        self.workspace_dir, self.project_root = self.context_engine.resolve_workspace(
            repository_id, actor=self.actor, workspace_override=self.workspace_override
        )

        # Grounded audit trails
        self.accessed_files: List[str] = []
        self._accessed_set: Set[str] = set()
        self.created_files: List[str] = []
        self.modified_files: List[str] = []
        self.deleted_files: List[str] = []
        self.tool_traces: List[Dict[str, Any]] = []

    def _record_accessed(self, paths: List[str]) -> None:
        for path in paths:
            if path not in self._accessed_set:
                self._accessed_set.add(path)
                self.accessed_files.append(path)

    def _get_sandbox_manager(self) -> SandboxManager:
        """Lazily initialize SandboxManager only when sandbox execution is requested."""
        if self._sandbox_manager is None:
            self._sandbox_manager = SandboxManager(
                allowed_workspace_root=Path(self.settings.WORKSPACE_DIR).resolve()
            )
        return self._sandbox_manager

    def get_openai_tool_schemas(self) -> List[Dict[str, Any]]:
        """Return OpenAI/Groq-compatible tool schemas permitted for the current mode."""
        tools: List[Dict[str, Any]] = [
            {
                "type": "function",
                "function": {
                    "name": "inspect_project",
                    "description": (
                        "Inspect the active repository structure, technologies, AST index, "
                        "API endpoints, database models, schemas, frontend components, "
                        "authentication signals, and test files."
                    ),
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "inspect_dependencies",
                    "description": "Inspect internal module dependency graph, external packages, and circular dependencies.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "inspect_api",
                    "description": "Inspect discovered API routes, endpoints, and request/response schemas across supported stacks.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "inspect_database",
                    "description": "Inspect discovered database models, ORM definitions, tables, foreign keys, and relationships.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_files",
                    "description": "List files and subdirectories inside the active repository workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "directory": {
                                "type": "string",
                                "description": "Optional relative subdirectory path (defaults to repository root).",
                            },
                            "pattern": {
                                "type": "string",
                                "description": "Optional case-insensitive substring filter on relative paths.",
                            },
                            "max_entries": {
                                "type": "integer",
                                "description": "Maximum files to return (default 200).",
                            },
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a text file inside the repository workspace with line numbers.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Workspace-relative file path to read.",
                            },
                            "start_line": {
                                "type": "integer",
                                "description": "1-based start line (default 1).",
                            },
                            "end_line": {
                                "type": "integer",
                                "description": "1-based inclusive end line (default 200).",
                            },
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_files",
                    "description": "Search for files and directories in the workspace whose paths match a query.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Filename or path substring to match.",
                            },
                            "directory": {
                                "type": "string",
                                "description": "Optional relative subdirectory to scope search.",
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_code",
                    "description": "Search source and config file contents inside the workspace for a text pattern.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Case-insensitive code/text pattern to search for.",
                            },
                            "path_prefix": {
                                "type": "string",
                                "description": "Optional relative subdirectory to scope search.",
                            },
                            "max_results": {
                                "type": "integer",
                                "description": "Maximum matching lines to return (default 50).",
                            },
                        },
                        "required": ["query"],
                    },
                },
            },
        ]

        if not self.read_only:
            tools.extend(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": "scaffold_project",
                            "description": (
                                "Scaffold a new starter project structure inside an EMPTY workspace "
                                "(supports react_typescript, react_fastapi, node_express, python_django, "
                                "java_spring_boot, python_fastapi, or auto). Refuses to overwrite existing files."
                            ),
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "description": {
                                        "type": "string",
                                        "description": "Description of the requested project and technologies.",
                                    },
                                    "project_type": {
                                        "type": "string",
                                        "description": "Optional template ID or 'auto'.",
                                    },
                                },
                                "required": ["description"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "create_file",
                            "description": "Create a new file inside the repository workspace (fails if file already exists).",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "Workspace-relative path of the new file.",
                                    },
                                    "content": {
                                        "type": "string",
                                        "description": "Full text content to write.",
                                    },
                                },
                                "required": ["path", "content"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "edit_file",
                            "description": "Edit an existing workspace file by replacing an exact target snippet.",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "Workspace-relative path of the existing file.",
                                    },
                                    "target": {
                                        "type": "string",
                                        "description": "Exact existing text to replace.",
                                    },
                                    "replacement": {
                                        "type": "string",
                                        "description": "New text replacing target.",
                                    },
                                },
                                "required": ["path", "target", "replacement"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "create_directory",
                            "description": "Create a nested directory safely inside the workspace.",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "Workspace-relative directory path to create.",
                                    },
                                },
                                "required": ["path"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "validate_code",
                            "description": "Validate syntax of generated Python/JSON files inside the workspace.",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "Workspace-relative file path to validate.",
                                    },
                                },
                                "required": ["path"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "delete_file",
                            "description": "Delete a file inside the workspace (destructive; requires confirm=true).",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "Workspace-relative path of the file to delete.",
                                    },
                                    "confirm": {
                                        "type": "boolean",
                                        "description": "Must be true to confirm permanent file deletion.",
                                    },
                                },
                                "required": ["path", "confirm"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "run_tests",
                            "description": "Run the project's automated test suite inside the isolated Docker sandbox.",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "timeout_seconds": {
                                        "type": "integer",
                                        "description": "Timeout in seconds (1-300, default 120).",
                                    },
                                },
                                "required": [],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "run_terminal_command",
                            "description": (
                                "Run a strictly allowlisted test/verification command inside the "
                                "isolated Docker sandbox (no host shell execution)."
                            ),
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "command": {
                                        "type": "string",
                                        "description": "Allowlisted command string (e.g. 'pytest', 'python -m unittest', 'mvn test', 'gradle test').",
                                    },
                                },
                                "required": ["command"],
                            },
                        },
                    },
                ]
            )
        else:
            # Allow read-only test verification when explicitly invoked if Docker sandbox is available
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": "run_tests",
                        "description": "Inspect/run existing test suite inside the read-only isolated Docker sandbox.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "timeout_seconds": {
                                    "type": "integer",
                                    "description": "Timeout in seconds (1-300, default 120).",
                                },
                            },
                            "required": [],
                        },
                    },
                }
            )

        return tools

    def execute_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Execute a named workspace tool safely and return structured JSON output."""
        args = arguments or {}
        if name in _WRITE_TOOL_NAMES and self.read_only:
            result = {
                "ok": False,
                "error": (
                    f"Tool '{name}' is blocked in read-only analysis mode. "
                    "Analysis-only requests cannot modify repository files."
                ),
            }
            self.tool_traces.append({"tool": name, "ok": False, "detail": "blocked_read_only"})
            return result

        try:
            if name == "inspect_project":
                data = self.context_engine.inspect_project(
                    self.repository_id,
                    workspace_override=self.workspace_override,
                )
                self._record_accessed(data.get("accessed_files", []))
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"inspected {data.get('total_files', 0)} files",
                    }
                )
                return {"ok": True, "result": data}

            if name == "inspect_dependencies":
                data = self.context_engine.inspect_dependencies(
                    self.repository_id,
                    workspace_override=self.workspace_override,
                )
                self._record_accessed(data.get("accessed_files", []))
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"{data.get('internal_dependencies_count', 0)} internal edges",
                    }
                )
                return {"ok": True, "result": data}

            if name == "inspect_api":
                data = self.context_engine.inspect_api(
                    self.repository_id,
                    workspace_override=self.workspace_override,
                )
                self._record_accessed(data.get("accessed_files", []))
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"{len(data.get('api_endpoints', []))} endpoints",
                    }
                )
                return {"ok": True, "result": data}

            if name == "inspect_database":
                data = self.context_engine.inspect_database(
                    self.repository_id,
                    workspace_override=self.workspace_override,
                )
                self._record_accessed(data.get("accessed_files", []))
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"{len(data.get('database_models', []))} models",
                    }
                )
                return {"ok": True, "result": data}

            if name == "list_files":
                data = self.context_engine.list_files(
                    self.repository_id,
                    directory=str(args.get("directory") or ""),
                    pattern=args.get("pattern"),
                    max_entries=int(args.get("max_entries") or 200),
                    workspace_override=self.workspace_override,
                )
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"{len(data['files'])} files in {data['directory']}",
                    }
                )
                return {"ok": True, "result": data}

            if name == "read_file":
                rel_path = str(args.get("path") or "")
                data = self.context_engine.read_file(
                    self.repository_id,
                    path=rel_path,
                    start_line=int(args.get("start_line") or 1),
                    end_line=int(args.get("end_line") or 200),
                    workspace_override=self.workspace_override,
                )
                self._record_accessed([data["path"]])
                self.tool_traces.append({"tool": name, "ok": True, "detail": data["path"]})
                return {"ok": True, "result": data}

            if name == "search_files":
                query = str(args.get("query") or "")
                data = self.context_engine.list_files(
                    self.repository_id,
                    directory=str(args.get("directory") or ""),
                    pattern=query,
                    max_entries=200,
                    workspace_override=self.workspace_override,
                )
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"{len(data['files'])} matches for '{query}'",
                    }
                )
                return {"ok": True, "result": data}

            if name == "search_code":
                query = str(args.get("query") or "")
                data = self.context_engine.search_code(
                    self.repository_id,
                    query=query,
                    path_prefix=str(args.get("path_prefix") or ""),
                    max_results=int(args.get("max_results") or 50),
                    workspace_override=self.workspace_override,
                )
                self._record_accessed([m["path"] for m in data.get("matches", [])])
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"{len(data['matches'])} matches for '{query}'",
                    }
                )
                return {"ok": True, "result": data}

            if name == "scaffold_project":
                from app.services.workspace_manager import WorkspaceManager

                description = str(args.get("description") or "")
                project_type = args.get("project_type")
                wm = WorkspaceManager(
                    settings=self.settings,
                    code_indexer=self.code_indexer,
                )
                created_data = wm.scaffold_into_empty_workspace(
                    repository_id=self.repository_id,
                    description=description,
                    project_type=str(project_type) if project_type else None,
                    actor=self.actor,
                )
                created_files = created_data.get("created_files", [])
                self.created_files.extend(created_files)
                for fpath in created_files:
                    if fpath not in self.modified_files:
                        self.modified_files.append(fpath)
                self._record_accessed(created_files)
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": True,
                        "detail": f"scaffolded {created_data.get('project_type')} ({len(created_files)} files)",
                    }
                )
                return {
                    "ok": True,
                    "result": {
                        "project_type": created_data.get("project_type"),
                        "template_label": created_data.get("template_label"),
                        "created_files": created_files,
                        "indexed_files_count": created_data.get("indexed_files_count", 0),
                        "environment_setup": created_data.get("environment_setup", {}),
                    },
                }

            if name == "create_directory":
                raw_dir = str(args.get("path") or "").rstrip("/\\")
                norm_dir, clean_parts = normalize_relative_target(
                    raw_dir, error_cls=RepositoryAccessError
                )
                if any(self.context_engine._is_ignored_dir_segment(p) for p in clean_parts):
                    raise RepositoryAccessError(
                        f"Creating directory inside protected segment '{norm_dir}' is blocked."
                    )
                target_dir = resolve_safe_workspace_target(
                    self.project_root,
                    norm_dir,
                    check_existing_hardlink=False,
                    error_cls=RepositoryAccessError,
                )
                target_dir.mkdir(parents=True, exist_ok=True)
                self.tool_traces.append({"tool": name, "ok": True, "detail": norm_dir})
                return {"ok": True, "result": {"created_directory": norm_dir}}

            if name == "validate_code":
                rel_path = str(args.get("path") or "")
                norm_rel, _ = normalize_relative_target(
                    rel_path, error_cls=RepositoryAccessError
                )
                raw = safe_read_bytes(
                    self.project_root, norm_rel, error_cls=RepositoryAccessError
                )
                text = raw.decode("utf-8", errors="replace")
                if norm_rel.endswith(".py"):
                    compile(text, norm_rel, "exec")
                elif norm_rel.endswith(".json"):
                    json.loads(text)
                self._record_accessed([norm_rel])
                self.tool_traces.append({"tool": name, "ok": True, "detail": f"valid:{norm_rel}"})
                return {"ok": True, "result": {"path": norm_rel, "valid": True}}

            if name == "create_file":
                rel_path = str(args.get("path") or "")
                content = str(args.get("content") or "")
                norm_rel, _ = normalize_relative_target(
                    rel_path, error_cls=RepositoryAccessError
                )
                if self.context_engine._is_secret_or_binary(norm_rel):
                    raise RepositoryAccessError(
                        f"Creating secret or binary file '{norm_rel}' is blocked."
                    )
                safe_write_bytes(
                    self.project_root,
                    norm_rel,
                    content.encode("utf-8"),
                    create_parents=True,
                    allow_existing=False,
                    error_cls=RepositoryAccessError,
                )
                self.created_files.append(norm_rel)
                self.modified_files.append(norm_rel)
                self._record_accessed([norm_rel])
                self.tool_traces.append({"tool": name, "ok": True, "detail": norm_rel})
                return {"ok": True, "result": {"created": norm_rel, "bytes": len(content.encode("utf-8"))}}

            if name == "edit_file":
                rel_path = str(args.get("path") or "")
                target = str(args.get("target") or "")
                replacement = str(args.get("replacement") or "")
                if not target:
                    raise RepositoryAccessError("edit_file requires a non-empty 'target' string.")
                norm_rel, _ = normalize_relative_target(
                    rel_path, error_cls=RepositoryAccessError
                )
                if self.context_engine._is_secret_or_binary(norm_rel):
                    raise RepositoryAccessError(
                        f"Editing secret or binary file '{norm_rel}' is blocked."
                    )

                def _apply_edit(original_text: str) -> str:
                    normalized_target = target.replace("\r\n", "\n")
                    if normalized_target not in original_text:
                        raise RepositoryAccessError(
                            f"Target text was not found in '{norm_rel}'."
                        )
                    return original_text.replace(normalized_target, replacement, 1)

                safe_modify_text(
                    self.project_root,
                    norm_rel,
                    _apply_edit,
                    error_cls=RepositoryAccessError,
                )
                if norm_rel not in self.modified_files:
                    self.modified_files.append(norm_rel)
                self._record_accessed([norm_rel])
                self.tool_traces.append({"tool": name, "ok": True, "detail": norm_rel})
                return {"ok": True, "result": {"edited": norm_rel}}

            if name == "delete_file":
                rel_path = str(args.get("path") or "")
                explicit_confirm = bool(args.get("confirm", False)) or self.confirm_destructive
                if not explicit_confirm:
                    raise RepositoryAccessError(
                        "Confirmation required before deleting files (pass confirm=true)."
                    )
                norm_rel, _ = normalize_relative_target(
                    rel_path, error_cls=RepositoryAccessError
                )
                deleted = safe_delete_file(
                    self.project_root,
                    norm_rel,
                    missing_ok=False,
                    error_cls=RepositoryAccessError,
                )
                self.deleted_files.append(norm_rel)
                if norm_rel not in self.modified_files:
                    self.modified_files.append(norm_rel)
                self.tool_traces.append({"tool": name, "ok": True, "detail": norm_rel})
                return {"ok": True, "result": {"deleted": norm_rel, "removed": deleted}}

            if name == "run_tests":
                timeout_seconds = int(args.get("timeout_seconds") or 120)
                framework, command = self.detector.detect(self.project_root)
                if framework == TestFramework.UNKNOWN or not command:
                    self.tool_traces.append(
                        {"tool": name, "ok": False, "detail": "no_framework_detected"}
                    )
                    return {
                        "ok": False,
                        "error": "No supported test framework detected in workspace.",
                    }
                sandbox_res = self._get_sandbox_manager().run(
                    workspace_path=self.project_root,
                    command=command,
                    framework=framework,
                    timeout_seconds=timeout_seconds,
                )
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": sandbox_res.exit_code == 0,
                        "detail": f"{framework.value} exit={sandbox_res.exit_code}",
                    }
                )
                return {
                    "ok": sandbox_res.exit_code == 0,
                    "result": {
                        "framework": framework.value,
                        "command": command,
                        "exit_code": sandbox_res.exit_code,
                        "timed_out": sandbox_res.timed_out,
                        "oom_killed": sandbox_res.oom_killed,
                        "duration_seconds": sandbox_res.duration_seconds,
                        "stdout": sandbox_res.stdout[-8000:],
                        "stderr": sandbox_res.stderr[-4000:],
                    },
                }

            if name == "run_terminal_command":
                raw_cmd = str(args.get("command") or "").strip()
                if not raw_cmd:
                    raise SandboxUnavailableError("Command cannot be empty.")
                try:
                    tokens = shlex.split(raw_cmd)
                except ValueError as exc:
                    raise SandboxUnavailableError(f"Invalid command syntax: {exc}") from exc

                matched_framework: Optional[TestFramework] = None
                for fw, cmd_list in ALLOWED_EXACT_COMMANDS.items():
                    if tokens in cmd_list:
                        matched_framework = fw
                        break

                if matched_framework is None:
                    raise SandboxUnavailableError(
                        f"Command '{raw_cmd}' is blocked. Only allowlisted Docker sandbox "
                        "commands are permitted (no host shell execution)."
                    )

                timeout_seconds = int(args.get("timeout_seconds") or 120)
                sandbox_res = self._get_sandbox_manager().run(
                    workspace_path=self.project_root,
                    command=tokens,
                    framework=matched_framework,
                    timeout_seconds=timeout_seconds,
                )
                self.tool_traces.append(
                    {
                        "tool": name,
                        "ok": sandbox_res.exit_code == 0,
                        "detail": f"{raw_cmd} exit={sandbox_res.exit_code}",
                    }
                )
                return {
                    "ok": sandbox_res.exit_code == 0,
                    "result": {
                        "framework": matched_framework.value,
                        "command": tokens,
                        "exit_code": sandbox_res.exit_code,
                        "timed_out": sandbox_res.timed_out,
                        "oom_killed": sandbox_res.oom_killed,
                        "duration_seconds": sandbox_res.duration_seconds,
                        "stdout": sandbox_res.stdout[-8000:],
                        "stderr": sandbox_res.stderr[-4000:],
                    },
                }

            return {"ok": False, "error": f"Unknown tool: '{name}'"}

        except (RepositoryAccessError, SandboxUnavailableError, FileNotFoundError, PermissionError, ValueError) as exc:
            self.tool_traces.append({"tool": name, "ok": False, "detail": str(exc)})
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            logger.exception("Unexpected error in tool '%s': %s", name, exc)
            self.tool_traces.append({"tool": name, "ok": False, "detail": str(exc)})
            return {"ok": False, "error": f"Tool execution error: {str(exc)}"}

    def execute_tool_json(self, name: str, raw_arguments: str) -> str:
        """Parse JSON tool arguments from an LLM tool_call and return JSON string output."""
        try:
            parsed = json.loads(raw_arguments) if raw_arguments else {}
            if not isinstance(parsed, dict):
                parsed = {}
        except json.JSONDecodeError as exc:
            return json.dumps({"ok": False, "error": f"Invalid JSON tool arguments: {exc}"})

        output = self.execute_tool(name, parsed)
        return json.dumps(output, default=str)
