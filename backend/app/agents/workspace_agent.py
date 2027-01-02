"""Workspace-aware Autonomous Engineering Agent for DevPilot AI.

Transforms chat interactions inside an imported repository into an
Antigravity-style tool-using engineering workflow:
- Automatically inspects the active repository workspace via RepositoryContextEngine.
- Runs a bounded multi-turn tool-calling loop with Groq LLM using controlled
  tools (list_files, read_file, search_files, search_code, inspect_project,
  create_file, edit_file, delete_file, run_tests, run_terminal_command).
- Enforces strict read-only guarantees on analysis-only requests.
- Provides a grounded deterministic local report fallback if Groq is unavailable.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.agents.repository_tools import WorkspaceToolRegistry
from app.core.config import Settings, get_settings
from app.core.security import ActorContext
from app.services.llm_service import (
    LLMAuthenticationError,
    LLMConfigError,
    LLMConnectionError,
    LLMRateLimitError,
    LLMService,
    LLMServiceException,
    get_llm_service,
)

logger = logging.getLogger(__name__)

_MAX_TOOL_ITERATIONS = 10

_CODING_VERBS_RE = re.compile(
    r"\b(implement|create|add|edit|modify|fix|update|refactor|write|delete|remove|patch|scaffold|build)\b",
    re.IGNORECASE,
)
_ANALYSIS_ONLY_RE = re.compile(
    r"\b(analyze|analyse|inspect|explain|review|audit|summarize|summarise|overview|describe|understand|architecture|list|show|find|check|what|how|why)\b",
    re.IGNORECASE,
)
_PLAN_ONLY_RE = re.compile(r"\b(development plan|roadmap|suggest|recommend|propose)\b", re.IGNORECASE)


@dataclass
class WorkspaceAgentResult:
    """Grounded output returned after running the workspace agent."""

    response: str
    mode_used: str
    accessed_files: List[str] = field(default_factory=list)
    modified_files: List[str] = field(default_factory=list)
    tools_used: List[Dict[str, Any]] = field(default_factory=list)


class WorkspaceAgent:
    """Coordinates repository inspection, tool calling, and coding/analysis workflows."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        llm_service: Optional[LLMService] = None,
    ):
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service()

    @staticmethod
    def resolve_mode(prompt: str, requested_mode: str = "auto") -> str:
        """Determine whether the request runs in read-only 'analyze' or writable 'code' mode."""
        if requested_mode in {"analyze", "code"}:
            return requested_mode

        text = prompt.strip()
        has_coding_verb = bool(_CODING_VERBS_RE.search(text))
        has_analysis_verb = bool(_ANALYSIS_ONLY_RE.search(text))

        # "Analyze ... and produce a development plan" is explicitly analysis-only
        if has_analysis_verb and not has_coding_verb:
            return "analyze"
        if _PLAN_ONLY_RE.search(text) and not re.search(
            r"\b(implement|edit|modify|fix|create file|write code|patch)\b",
            text,
            re.IGNORECASE,
        ):
            return "analyze"
        if has_coding_verb:
            return "code"
        return "analyze"

    @staticmethod
    def _build_system_prompt(
        *,
        mode: str,
        active_file: Optional[str],
        initial_inspection: Dict[str, Any],
    ) -> str:
        """Build strict repository-grounded instructions for the LLM."""
        summary_payload = {
            "repository_id": initial_inspection.get("repository_id"),
            "repository_name": initial_inspection.get("repository_name"),
            "total_files": initial_inspection.get("total_files"),
            "directories": initial_inspection.get("directories", [])[:60],
            "files": initial_inspection.get("files", [])[:150],
            "technologies": initial_inspection.get("technologies", []),
            "config_files": initial_inspection.get("config_files", []),
            "test_files": initial_inspection.get("test_files", []),
            "api_endpoints": initial_inspection.get("api_endpoints", [])[:40],
            "database_models": initial_inspection.get("database_models", [])[:25],
            "schemas": initial_inspection.get("schemas", [])[:35],
            "frontend_components": initial_inspection.get("frontend_components", [])[:35],
            "auth_findings": initial_inspection.get("auth_findings", [])[:20],
            "security_performance_notes": initial_inspection.get("security_performance_notes", [])[:20],
            "ast_summary": initial_inspection.get("ast_summary", {}),
            "doc_snippets": initial_inspection.get("doc_snippets", {}),
        }

        mode_instruction = (
            "MODE: READ-ONLY ANALYSIS. You MUST NOT modify, create, or delete any files. "
            "Produce a comprehensive, prioritized engineering analysis covering directory structure, "
            "frontend & backend architecture, API routes, database models/relationships, "
            "authentication & authorization, test coverage, security & performance risks, and a prioritized development plan."
            if mode == "analyze"
            else (
                "MODE: AUTONOMOUS CODING. Inspect relevant existing files and dependencies with read_file/search_code first, "
                "make precise changes via create_file/edit_file (only use delete_file with confirm=true if clearly requested), "
                "run automated tests via run_tests, diagnose any failures, and report modified files and exact test results."
                + (
                    " Note: This workspace is currently EMPTY; call scaffold_project(description, project_type) to initialize a starter structure before customizing files."
                    if initial_inspection.get("total_files", 0) == 0
                    else ""
                )
            )
        )

        active_note = (
            f"\nActive file currently open in editor: {active_file}"
            if active_file
            else ""
        )

        return (
            "You are DevPilot AI, a repository-aware autonomous software engineering agent.\n"
            "You have direct tool access to the user's imported repository workspace.\n"
            "CRITICAL RULES:\n"
            "1. NEVER ask the user to paste a directory listing or file contents—use your workspace tools (`read_file`, `list_files`, `search_files`, `search_code`, `inspect_project`) to inspect files directly.\n"
            "2. NEVER claim to have read or analyzed files that were not returned by `inspect_project` or `read_file`.\n"
            "3. Cite exact observed file paths, symbol names, endpoints, models, and test outputs.\n"
            f"4. {mode_instruction}{active_note}\n\n"
            "Initial Repository Inspection Snapshot (verified from workspace on disk):\n"
            f"```json\n{json.dumps(summary_payload, indent=2)}\n```"
        )

    @staticmethod
    def _build_grounded_fallback_report(
        *,
        prompt: str,
        mode: str,
        inspection: Dict[str, Any],
        extra_note: Optional[str] = None,
    ) -> str:
        """Produce a grounded deterministic architecture report from inspected workspace files."""
        repo_name = inspection.get("repository_name", "Repository")
        techs = ", ".join(inspection.get("technologies") or []) or "None detected"
        dirs = inspection.get("directories") or []
        files = inspection.get("files") or []
        endpoints = inspection.get("api_endpoints") or []
        models = inspection.get("database_models") or []
        schemas = inspection.get("schemas") or []
        components = inspection.get("frontend_components") or []
        auth_findings = inspection.get("auth_findings") or []
        test_files = inspection.get("test_files") or []
        sec_notes = inspection.get("security_performance_notes") or []
        ast = inspection.get("ast_summary") or {}

        lines: List[str] = [
            f"## Repository Analysis: {repo_name}",
            f"- **Detected Technologies:** {techs}",
            f"- **Workspace Scope:** {inspection.get('total_files', 0)} non-ignored files across {len(dirs)} directories "
            f"({ast.get('total_functions', 0)} functions, {ast.get('total_classes', 0)} classes, {ast.get('dependency_edges', 0)} dependency edges).",
        ]

        if extra_note:
            lines.append(f"- **Diagnostic Note:** {extra_note}")

        lines.append("\n### Directory & File Overview")
        for fpath in files[:35]:
            lines.append(f"- `{fpath}`")
        if len(files) > 35:
            lines.append(f"- ...and {len(files) - 35} additional files")

        if components:
            lines.append("\n### Frontend Components")
            for comp in components[:15]:
                lines.append(f"- `{comp['name']}` (`{comp['file']}`)")

        if endpoints:
            lines.append("\n### API Endpoints")
            for ep in endpoints[:25]:
                lines.append(f"- `{ep['method']} {ep['path']}` (`{ep['file']}`)")

        if models or schemas:
            lines.append("\n### Database Models & Schemas")
            for m in models[:15]:
                rel_str = f" | relationships: {', '.join(m['relationships'])}" if m.get("relationships") else ""
                fk_str = f" | foreign keys: {', '.join(m['foreign_keys'])}" if m.get("foreign_keys") else ""
                lines.append(f"- Model `{m['name']}` (table `{m.get('table') or 'inferred'}` in `{m['file']}`){fk_str}{rel_str}")
            for s in schemas[:15]:
                lines.append(f"- Schema `{s['name']}` (`{s['file']}`)")

        lines.append("\n### Authentication & Security")
        if auth_findings:
            for item in auth_findings[:10]:
                lines.append(f"- `{item['file']}`: {item['signals']}")
        else:
            lines.append("- No authentication/authorization handlers detected in inspected files.")

        for note in sec_notes[:10]:
            lines.append(f"- Risk ({note['file']}): {note['note']}")

        lines.append("\n### Test Coverage")
        if test_files:
            for tf in test_files[:15]:
                lines.append(f"- `{tf}`")
        else:
            lines.append("- No automated test files detected.")

        if mode == "code":
            lines.append(
                "\n### Coding Mode Status\n"
                "LLM inference was unavailable to author edits automatically for: "
                f"`{prompt}`. Use the Planning Council / Execution pipeline or verify Groq configuration in `backend/.env`."
            )
        else:
            lines.append(
                "\n### Prioritized Next Steps\n"
                "1. Review authentication guards on API endpoints and restrict CORS origins if wildcarded.\n"
                "2. Verify SQLAlchemy foreign keys/indexes and add migration versioning if missing.\n"
                "3. Expand unit and integration test coverage for core API routes and frontend workflows."
            )

        return "\n".join(lines)

    def run(
        self,
        *,
        repository_id: str,
        prompt: str,
        active_file: Optional[str] = None,
        mode: str = "auto",
        history: Optional[List[Dict[str, str]]] = None,
        confirm_destructive: bool = False,
        actor: Optional[ActorContext] = None,
    ) -> WorkspaceAgentResult:
        """Execute a repository-aware engineering turn with controlled tools."""
        resolved_mode = self.resolve_mode(prompt, requested_mode=mode)
        read_only = resolved_mode == "analyze"

        registry = WorkspaceToolRegistry(
            repository_id=repository_id,
            read_only=read_only,
            confirm_destructive=confirm_destructive,
            settings=self.settings,
            actor=actor,
        )

        # Always ground the session with real filesystem inspection first
        inspect_output = registry.execute_tool("inspect_project", {})
        inspection = inspect_output.get("result", {})

        if active_file:
            # Proactively read the active file if present and safe
            registry.execute_tool("read_file", {"path": active_file, "start_line": 1, "end_line": 200})

        if not self.llm_service._settings.is_groq_configured:
            if resolved_mode == "code" and inspection.get("total_files", 0) == 0:
                scaffold_res = registry.execute_tool(
                    "scaffold_project",
                    {"description": prompt, "project_type": "auto"},
                )
                if scaffold_res.get("ok"):
                    sc_data = scaffold_res["result"]
                    created_list = sc_data.get("created_files", [])
                    summary = (
                        f"Initialized **{sc_data.get('template_label')}** (`{sc_data.get('project_type')}`) "
                        f"with {len(created_list)} files and indexed {sc_data.get('indexed_files_count', 0)} files:\n"
                        + "\n".join(f"- `{f}`" for f in created_list[:25])
                    )
                    return WorkspaceAgentResult(
                        response=summary,
                        mode_used=resolved_mode,
                        accessed_files=list(registry.accessed_files),
                        modified_files=list(registry.modified_files),
                        tools_used=list(registry.tool_traces),
                    )

            fallback = self._build_grounded_fallback_report(
                prompt=prompt,
                mode=resolved_mode,
                inspection=inspection,
                extra_note="Groq API key not configured; generated grounded report directly from workspace inspection.",
            )
            return WorkspaceAgentResult(
                response=fallback,
                mode_used=resolved_mode,
                accessed_files=list(registry.accessed_files),
                modified_files=list(registry.modified_files),
                tools_used=list(registry.tool_traces),
            )

        system_prompt = self._build_system_prompt(
            mode=resolved_mode,
            active_file=active_file,
            initial_inspection=inspection,
        )
        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for item in (history or [])[-8:]:
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": prompt})

        tools = registry.get_openai_tool_schemas()

        try:
            for iteration in range(_MAX_TOOL_ITERATIONS):
                assistant_msg = self.llm_service.generate_chat_completion(
                    messages=messages,
                    tools=tools,
                    tool_choice="auto",
                    temperature=0.2,
                )

                tool_calls = getattr(assistant_msg, "tool_calls", None) or []
                content_text = getattr(assistant_msg, "content", None) or ""

                if not tool_calls:
                    return WorkspaceAgentResult(
                        response=content_text or "Completed repository inspection.",
                        mode_used=resolved_mode,
                        accessed_files=list(registry.accessed_files),
                        modified_files=list(registry.modified_files),
                        tools_used=list(registry.tool_traces),
                    )

                serialized_calls = []
                for tc in tool_calls:
                    serialized_calls.append(
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments or "{}",
                            },
                        }
                    )

                messages.append(
                    {
                        "role": "assistant",
                        "content": content_text,
                        "tool_calls": serialized_calls,
                    }
                )

                for tc in tool_calls:
                    tool_output_json = registry.execute_tool_json(
                        tc.function.name,
                        tc.function.arguments or "{}",
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": tool_output_json,
                        }
                    )

                logger.debug("WorkspaceAgent iteration %d executed %d tool(s).", iteration + 1, len(tool_calls))

            # Final synthesis pass without tools if max iterations reached
            final_msg = self.llm_service.generate_chat_completion(
                messages=messages,
                tools=None,
                temperature=0.2,
            )
            return WorkspaceAgentResult(
                response=getattr(final_msg, "content", None)
                or self._build_grounded_fallback_report(
                    prompt=prompt,
                    mode=resolved_mode,
                    inspection=inspection,
                ),
                mode_used=resolved_mode,
                accessed_files=list(registry.accessed_files),
                modified_files=list(registry.modified_files),
                tools_used=list(registry.tool_traces),
            )

        except (LLMAuthenticationError, LLMRateLimitError):
            raise
        except (LLMConfigError, LLMConnectionError, LLMServiceException) as exc:
            logger.warning("Groq tool loop failed (%s); returning grounded local analysis.", exc.message)
            fallback = self._build_grounded_fallback_report(
                prompt=prompt,
                mode=resolved_mode,
                inspection=inspection,
                extra_note=f"Groq service fallback ({exc.message})",
            )
            return WorkspaceAgentResult(
                response=fallback,
                mode_used=resolved_mode,
                accessed_files=list(registry.accessed_files),
                modified_files=list(registry.modified_files),
                tools_used=list(registry.tool_traces),
            )
