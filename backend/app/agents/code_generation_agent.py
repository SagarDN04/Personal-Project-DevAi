"""Code Generation Agent for DevPilot AI.

Accepts a planned task and repository context, retrieves relevant files and
symbols from Day 3 code intelligence, and generates implementation changes
using the existing Groq LLM service.

Security invariant: This agent only *generates* code change descriptions and
diffs. It never touches the filesystem directly.
"""

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.agents.patch_validator import check_protected_relative_path
from app.agents.path_safety import (
    normalize_relative_target,
    resolve_safe_workspace_target,
    safe_read_bytes,
)
from app.core.config import Settings, get_settings
from app.schemas.execution_schema import ChangeType, CodeChange
from app.schemas.planning_schema import PlannedTask, RepositoryContext
from app.services.llm_service import LLMService, LLMServiceException, get_llm_service

logger = logging.getLogger(__name__)

# Maximum number of characters we include from a source file as context.
MAX_FILE_CONTEXT_CHARS = 3_000
# Maximum combined prompt characters sent to the LLM.
MAX_PROMPT_CHARS = 12_000
# Maximum files whose full content we embed in the prompt.
MAX_CONTEXT_FILES = 4


class CodeGenerationError(Exception):
    """Raised when code generation fails and no safe fallback is possible."""


@dataclass(frozen=True)
class TargetFileStatus:
    """Live workspace inspection outcome for a single planned target path."""

    path: str
    exists: bool
    is_blocked: bool = False
    note: str = ""


class CodeGenerationAgent:
    """Generates structured code changes for a single planned task.

    Limitations documented:
    - Only generates changes for tasks assigned to 'Developer Agent'.
    - LLM output is parsed with best-effort JSON extraction; malformed output
      results in a safe error result rather than a crash.
    - Does not execute or evaluate generated code.
    - Context window is bounded; large files are truncated before being sent.
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        llm_service: Optional[LLMService] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service()
        self.last_error: Optional[str] = None
        self.last_outcome: Optional[str] = None
        self.no_changes_reason: Optional[str] = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def generate_changes(
        self,
        task: PlannedTask,
        repo_context: RepositoryContext,
        workspace_path: str,
        indexed_file_contents: Optional[dict] = None,
        retry_feedback: Optional[str] = None,
    ) -> List[CodeChange]:
        """Generate code changes for a single planned task (delegates to generate_task_changes)."""
        return self.generate_task_changes(
            task=task,
            repo_context=repo_context,
            workspace_path=workspace_path,
            indexed_file_contents=indexed_file_contents,
            retry_feedback=retry_feedback,
        )

    def generate_task_changes(
        self,
        task: PlannedTask,
        repo_context: RepositoryContext,
        workspace_path: str,
        indexed_file_contents: Optional[dict] = None,
        retry_feedback: Optional[str] = None,
    ) -> List[CodeChange]:
        """Generate code changes for a single planned task.

        Args:
            task: The PlannedTask to implement.
            repo_context: Repository metadata and symbol summaries.
            workspace_path: Absolute path to the isolated workspace copy.
            indexed_file_contents: Optional mapping of relative-path → content
                for files that should be provided as context.

        Returns:
            List of CodeChange objects (may be empty on graceful failure).
        """
        self.last_error = None
        self.last_outcome = None
        self.no_changes_reason = None
        logger.info(
            "CodeGenerationAgent: generating changes for task %s ('%s').",
            task.task_id,
            task.title,
        )

        target_statuses, file_contexts = self._inspect_workspace_context(
            task=task,
            repo_context=repo_context,
            workspace_path=workspace_path,
            indexed_file_contents=indexed_file_contents,
        )
        prompt = self._build_prompt(
            task=task,
            repo_context=repo_context,
            file_contexts=file_contexts,
            target_statuses=target_statuses,
            retry_feedback=retry_feedback,
        )

        # Enforce prompt size limit safely
        if len(prompt) > MAX_PROMPT_CHARS:
            prompt = prompt[:MAX_PROMPT_CHARS] + "\n...[context truncated]"

        try:
            raw_response = self.llm_service.generate_response(
                prompt=prompt,
                system_prompt=self._system_prompt(),
                temperature=0.2,
                max_tokens=4096,
            )
            if raw_response is None or not str(raw_response).strip():
                self.last_outcome = "EMPTY_LLM_RESPONSE"
                self.last_error = f"Empty LLM response returned for task {task.task_id}."
                return []

            changes = self._parse_llm_response(raw_response, task.task_id)
            if changes:
                self.last_outcome = "CHANGES"
            elif self.last_outcome == "NO_CHANGES_REQUIRED":
                self.last_error = None
            else:
                self.last_outcome = "NO_ACTIONABLE_PATCH"
                self.last_error = "Implementation task produced zero actionable code patches."
            logger.info(
                "CodeGenerationAgent: parsed %d change(s) for task %s (outcome=%s).",
                len(changes),
                task.task_id,
                self.last_outcome,
            )
            return changes

        except CodeGenerationError as exc:
            self.last_outcome = "MALFORMED_LLM_RESPONSE"
            self.last_error = f"Malformed LLM response: {exc}"
            logger.error("CodeGenerationAgent: malformed output for task %s: %s", task.task_id, exc)
            return self._fallback_change(task, str(exc))

        except LLMServiceException as exc:
            self.last_outcome = "LLM_ERROR"
            self.last_error = f"LLM service failure: {exc}"
            logger.error(
                "CodeGenerationAgent: LLM error for task %s: %s", task.task_id, exc
            )
            return self._fallback_change(task, str(exc))

        except Exception as exc:
            self.last_outcome = "LLM_ERROR"
            self.last_error = f"Generation error: {exc}"
            logger.exception(
                "CodeGenerationAgent: unexpected error for task %s: %s",
                task.task_id,
                exc,
            )
            return self._fallback_change(task, f"Unexpected generation error: {exc}")

    # ------------------------------------------------------------------
    # Prompt construction
    # ------------------------------------------------------------------

    @staticmethod
    def _system_prompt() -> str:
        return (
            "You are a senior software engineer implementing planned code changes. "
            "Output ONLY a JSON array of change objects — no markdown fences, no prose. "
            "Each object must have these exact keys:\n"
            '  "task_id": string,\n'
            '  "change_type": "CREATE" | "MODIFY" | "DELETE",\n'
            '  "target_file": string (relative path, forward slashes, no leading slash),\n'
            '  "unified_diff": string (standard unified diff for MODIFY; empty string otherwise),\n'
            '  "new_content": string | null (full file content for CREATE; null otherwise),\n'
            '  "explanation": string,\n'
            '  "expected_result": string,\n'
            '  "validation_notes": [string]\n\n'
            "If workspace inspection proves the requirement is already satisfied and no changes are needed, "
            'output ONLY: [{"no_changes_required": true, "reason": "<verified reason>"}].\n'
            "Rules:\n"
            "- Only use MODIFY on files explicitly marked [EXISTS] in Target Files Status, using exact lines from Existing File Contents.\n"
            "- Never emit MODIFY or DELETE for files marked [DOES NOT EXIST - use CREATE if creation is intended].\n"
            "- Only use CREATE when creating a new file marked [DOES NOT EXIST - use CREATE if creation is intended] AND creation is required by the task. Never invent missing file contents.\n"
            "- Never use CREATE on a file that already exists.\n"
            "- Never reference or modify .env files, private keys, or secrets.\n"
            "- Keep unified diffs minimal and correct — context lines must match existing code.\n"
            "- One object per file changed.\n"
            "- Respond with valid JSON only."
        )

    def _build_prompt(
        self,
        task: PlannedTask,
        repo_context: RepositoryContext,
        file_contexts: List[Tuple[str, str]],
        target_statuses: Optional[List[TargetFileStatus]] = None,
        retry_feedback: Optional[str] = None,
    ) -> str:
        sections: List[str] = []

        sections.append(
            f"## Task: {task.task_id} — {task.title}\n"
            f"Description: {task.description}\n"
            f"Expected outcome: {task.expected_outcome}\n"
            f"Target files hint: {', '.join(task.target_files) or 'none specified'}"
        )

        sections.append(
            f"## Repository Context\n"
            f"Name: {repo_context.repository_name}\n"
            f"Languages: {', '.join(repo_context.languages)}\n"
            f"Total indexed files: {repo_context.total_files}"
        )

        if target_statuses is None and task.target_files:
            existing_map = {p for p, _ in file_contexts}
            target_statuses = [
                TargetFileStatus(
                    path=rel,
                    exists=rel in existing_map,
                    note=(
                        "[EXISTS in workspace - use MODIFY if modification is requested, or DELETE if removal is requested]"
                        if rel in existing_map
                        else "[DOES NOT EXIST - use CREATE if creation is intended]"
                    ),
                )
                for rel in dict.fromkeys(task.target_files)
            ]

        if target_statuses:
            status_lines = ["## Target Files Status (live isolated execution workspace)"]
            for st in target_statuses:
                status_lines.append(f"- {st.path}: {st.note}")
            sections.append("\n".join(status_lines))

        if file_contexts:
            ctx_block = "## Existing File Contents (live workspace snapshot)\n"
            for rel_path, content in file_contexts:
                ctx_block += f"\n### {rel_path} [EXISTS]\n```\n{content}\n```\n"
            sections.append(ctx_block)

        if retry_feedback:
            sections.append(
                f"## Previous Attempt Feedback (FIX THIS ON RETRY)\n{retry_feedback}"
            )

        sections.append(
            "## Instructions\n"
            "Generate ONLY the changes required to fulfil this task. "
            "Use MODIFY with an accurate unified diff for existing files, and use CREATE ONLY when creating an authorized missing file. "
            "Never emit MODIFY for a missing file or CREATE for an existing file, and do not modify files unrelated to the task. "
            "Output a JSON array as described in the system prompt."
        )

        prompt = "\n\n".join(sections)
        if len(prompt) > MAX_PROMPT_CHARS and file_contexts:
            # Trim large file contents first so target status annotations & instructions remain intact
            overage = len(prompt) - MAX_PROMPT_CHARS + 128
            trimmed_contexts: List[Tuple[str, str]] = []
            for rel_path, content in file_contexts:
                if overage > 0 and len(content) > 400:
                    cut = min(overage, len(content) - 400)
                    overage -= cut
                    trimmed_contexts.append(
                        (rel_path, content[: len(content) - cut] + "\n...[truncated]")
                    )
                else:
                    trimmed_contexts.append((rel_path, content))
            sections[3] = "## Existing File Contents (live workspace snapshot)\n" + "".join(
                f"\n### {rp} [EXISTS]\n```\n{ct}\n```\n"
                for rp, ct in trimmed_contexts
            )
            prompt = "\n\n".join(sections)

        return prompt

    # ------------------------------------------------------------------
    # File context gathering (live workspace + path_safety)
    # ------------------------------------------------------------------

    def _inspect_single_workspace_path(
        self,
        ws: Path,
        raw_rel_path: str,
    ) -> Tuple[TargetFileStatus, Optional[str]]:
        """Safely inspect a single path in the live isolated workspace."""
        try:
            clean_rel, clean_parts = normalize_relative_target(
                raw_rel_path, error_cls=PermissionError
            )
        except PermissionError as exc:
            logger.warning("Path rejected in prompt context gathering: %s (%s)", raw_rel_path, exc)
            return (
                TargetFileStatus(
                    path=raw_rel_path,
                    exists=False,
                    is_blocked=True,
                    note="[BLOCKED PATH - invalid or unsafe path; do not generate changes]",
                ),
                None,
            )

        protection_error = check_protected_relative_path(clean_parts)
        if protection_error:
            logger.warning("Protected path blocked in prompt context gathering: %s", clean_rel)
            return (
                TargetFileStatus(
                    path=clean_rel,
                    exists=False,
                    is_blocked=True,
                    note=f"[BLOCKED PATH - protected resource ({protection_error}); do not generate changes]",
                ),
                None,
            )

        try:
            candidate = resolve_safe_workspace_target(
                ws,
                clean_rel,
                check_existing_hardlink=True,
                error_cls=PermissionError,
            )
        except PermissionError as exc:
            logger.warning("Workspace escape/symlink blocked in context gathering: %s (%s)", clean_rel, exc)
            return (
                TargetFileStatus(
                    path=clean_rel,
                    exists=False,
                    is_blocked=True,
                    note="[BLOCKED PATH - workspace containment or symlink violation; do not generate changes]",
                ),
                None,
            )

        if not os.path.lexists(candidate):
            return (
                TargetFileStatus(
                    path=clean_rel,
                    exists=False,
                    is_blocked=False,
                    note=(
                        "[DOES NOT EXIST - use CREATE if creation is intended] "
                        "(Do NOT emit MODIFY or DELETE for this missing file; do not assume its content)"
                    ),
                ),
                None,
            )

        if candidate.is_dir():
            return (
                TargetFileStatus(
                    path=clean_rel,
                    exists=False,
                    is_blocked=True,
                    note="[DIRECTORY - cannot apply file CREATE/MODIFY/DELETE directly]",
                ),
                None,
            )

        if candidate.is_file():
            try:
                raw_bytes = safe_read_bytes(ws, clean_rel, error_cls=PermissionError)
                text = raw_bytes.decode("utf-8", errors="replace")
                return (
                    TargetFileStatus(
                        path=clean_rel,
                        exists=True,
                        is_blocked=False,
                        note=(
                            "[EXISTS in workspace - use MODIFY with unified diff if editing, or DELETE if removing; do NOT use CREATE]"
                        ),
                    ),
                    text[:MAX_FILE_CONTEXT_CHARS],
                )
            except Exception as exc:
                logger.debug("Could not read context file %s: %s", clean_rel, exc)
                return (
                    TargetFileStatus(
                        path=clean_rel,
                        exists=True,
                        is_blocked=True,
                        note="[EXISTS but unreadable safely - do not fabricate content]",
                    ),
                    None,
                )

        return (
            TargetFileStatus(
                path=clean_rel,
                exists=False,
                is_blocked=True,
                note="[UNSUPPORTED FILE TYPE - do not generate changes]",
            ),
            None,
        )

    def _inspect_workspace_context(
        self,
        task: PlannedTask,
        repo_context: Optional[RepositoryContext],
        workspace_path: str,
        indexed_file_contents: Optional[dict] = None,
    ) -> Tuple[List[TargetFileStatus], List[Tuple[str, str]]]:
        """Inspect target files and supporting files against the live execution workspace."""
        ws = Path(workspace_path)
        target_statuses: List[TargetFileStatus] = []
        contexts: List[Tuple[str, str]] = []
        seen: set = set()

        for raw_rel_path in task.target_files:
            key = raw_rel_path.replace("\\", "/").strip()
            if key in seen:
                continue
            seen.add(key)

            status, content = self._inspect_single_workspace_path(ws, raw_rel_path)
            target_statuses.append(status)
            if status.exists and content is not None and len(contexts) < MAX_CONTEXT_FILES:
                contexts.append((status.path, content))

        # Fill remaining context slots with live workspace files from repo_context/indexed_file_contents
        supporting_paths: List[str] = []
        if repo_context and repo_context.indexed_files:
            supporting_paths.extend(repo_context.indexed_files)
        if indexed_file_contents:
            supporting_paths.extend(indexed_file_contents.keys())

        for raw_rel_path in supporting_paths:
            if len(contexts) >= MAX_CONTEXT_FILES:
                break
            key = raw_rel_path.replace("\\", "/").strip()
            if key in seen:
                continue
            seen.add(key)

            status, content = self._inspect_single_workspace_path(ws, raw_rel_path)
            if status.exists and content is not None:
                contexts.append((status.path, content))

        return target_statuses, contexts

    def _gather_file_contexts(
        self,
        task: PlannedTask,
        workspace_path: str,
        indexed_file_contents: Optional[dict],
    ) -> List[Tuple[str, str]]:
        """Collect live contents of existing safe target files from the workspace."""
        _, contexts = self._inspect_workspace_context(
            task=task,
            repo_context=None,
            workspace_path=workspace_path,
            indexed_file_contents=indexed_file_contents,
        )
        return contexts

    # ------------------------------------------------------------------
    # LLM response parsing
    # ------------------------------------------------------------------

    def _parse_llm_response(
        self, raw: str, task_id: str
    ) -> List[CodeChange]:
        """Extract and validate JSON array from LLM output."""
        # Strip markdown code fences if present
        text = re.sub(r"^```[a-z]*\n?", "", raw.strip(), flags=re.MULTILINE)
        text = re.sub(r"\n?```$", "", text.strip(), flags=re.MULTILINE)
        text = text.strip()

        # Find outermost JSON array
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end == -1 or end <= start:
            raise CodeGenerationError(
                f"LLM response did not contain a JSON array for task {task_id}."
            )

        json_str = text[start : end + 1]
        try:
            raw_list = json.loads(json_str)
        except json.JSONDecodeError as exc:
            raise CodeGenerationError(
                f"Malformed JSON in LLM response for task {task_id}: {exc}"
            ) from exc

        if not isinstance(raw_list, list):
            raise CodeGenerationError(
                f"LLM response root is not a JSON array for task {task_id}."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        changes: List[CodeChange] = []

        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                logger.warning("Skipping non-dict item at index %d for task %s.", idx, task_id)
                continue
            if item.get("no_changes_required") is True:
                self.last_outcome = "NO_CHANGES_REQUIRED"
                self.no_changes_reason = str(
                    item.get("reason") or item.get("explanation") or "Verified that no code changes are required."
                )
                continue
            try:
                raw_type = str(item.get("change_type") or "MODIFY").strip().upper()
                notes_val = item.get("validation_notes")
                validation_notes = (
                    [str(n) for n in notes_val]
                    if isinstance(notes_val, list)
                    else ([str(notes_val)] if notes_val else [])
                )
                change = CodeChange(
                    task_id=str(item.get("task_id") or task_id),
                    change_type=ChangeType(raw_type),
                    target_file=str(item.get("target_file") or "").strip(),
                    unified_diff=str(item.get("unified_diff") or ""),
                    new_content=item.get("new_content"),
                    explanation=str(item.get("explanation") or "No explanation provided."),
                    expected_result=str(item.get("expected_result") or ""),
                    validation_notes=validation_notes,
                    generated_at=now_iso,
                )
                if not change.target_file:
                    logger.warning("Skipping change with empty target_file at index %d.", idx)
                    continue
                changes.append(change)
            except Exception as exc:
                logger.warning(
                    "Skipping malformed change item %d for task %s: %s", idx, task_id, exc
                )

        return changes

    # ------------------------------------------------------------------
    # Fallback / error result
    # ------------------------------------------------------------------

    @staticmethod
    def _fallback_change(task: PlannedTask, reason: str) -> List[CodeChange]:
        """Return an empty list — the caller handles the failure downstream."""
        logger.warning(
            "CodeGenerationAgent fallback for task %s: %s", task.task_id, reason
        )
        return []


# ---------------------------------------------------------------------------
# Dependency injection
# ---------------------------------------------------------------------------

_code_gen_agent_instance: Optional[CodeGenerationAgent] = None


def get_code_generation_agent() -> CodeGenerationAgent:
    """FastAPI dependency provider for CodeGenerationAgent."""
    global _code_gen_agent_instance
    if _code_gen_agent_instance is None:
        _code_gen_agent_instance = CodeGenerationAgent()
    return _code_gen_agent_instance

