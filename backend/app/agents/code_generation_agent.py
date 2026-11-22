"""Code Generation Agent for DevPilot AI.

Accepts a planned task and repository context, retrieves relevant files and
symbols from Day 3 code intelligence, and generates implementation changes
using the existing Groq LLM service.

Security invariant: This agent only *generates* code change descriptions and
diffs. It never touches the filesystem directly.
"""

import json
import logging
import re
from datetime import datetime, timezone
from typing import List, Optional, Tuple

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

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def generate_changes(
        self,
        task: PlannedTask,
        repo_context: RepositoryContext,
        workspace_path: str,
        indexed_file_contents: Optional[dict] = None,
    ) -> List[CodeChange]:
        """Generate code changes for a single planned task (delegates to generate_task_changes)."""
        return self.generate_task_changes(
            task=task,
            repo_context=repo_context,
            workspace_path=workspace_path,
            indexed_file_contents=indexed_file_contents,
        )

    def generate_task_changes(
        self,
        task: PlannedTask,
        repo_context: RepositoryContext,
        workspace_path: str,
        indexed_file_contents: Optional[dict] = None,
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
        logger.info(
            "CodeGenerationAgent: generating changes for task %s ('%s').",
            task.task_id,
            task.title,
        )

        file_contexts = self._gather_file_contexts(
            task, workspace_path, indexed_file_contents
        )
        prompt = self._build_prompt(task, repo_context, file_contexts)

        # Enforce prompt size limit
        if len(prompt) > MAX_PROMPT_CHARS:
            prompt = prompt[:MAX_PROMPT_CHARS] + "\n...[context truncated]"

        try:
            raw_response = self.llm_service.generate_response(
                prompt=prompt,
                system_prompt=self._system_prompt(),
                temperature=0.2,
                max_tokens=4096,
            )
            changes = self._parse_llm_response(raw_response, task.task_id)
            if not changes:
                self.last_error = "LLM returned zero actionable changes."
            logger.info(
                "CodeGenerationAgent: parsed %d change(s) for task %s.",
                len(changes),
                task.task_id,
            )
            return changes

        except LLMServiceException as exc:
            self.last_error = f"LLM service failure: {exc}"
            logger.error(
                "CodeGenerationAgent: LLM error for task %s: %s", task.task_id, exc
            )
            return self._fallback_change(task, str(exc))

        except Exception as exc:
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
            "Rules:\n"
            "- Never invent file paths that don't exist for MODIFY or DELETE.\n"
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

        if file_contexts:
            ctx_block = "## Existing File Contents (for context only)\n"
            for rel_path, content in file_contexts:
                ctx_block += f"\n### {rel_path}\n```\n{content}\n```\n"
            sections.append(ctx_block)

        sections.append(
            "## Instructions\n"
            "Generate ONLY the changes required to fulfil this task. "
            "Do not modify files unrelated to the task. "
            "Output a JSON array as described in the system prompt."
        )

        return "\n\n".join(sections)

    # ------------------------------------------------------------------
    # File context gathering
    # ------------------------------------------------------------------

    def _gather_file_contexts(
        self,
        task: PlannedTask,
        workspace_path: str,
        indexed_file_contents: Optional[dict],
    ) -> List[Tuple[str, str]]:
        """Collect content of relevant files to include in the prompt."""
        from pathlib import Path

        ws = Path(workspace_path)
        contexts: List[Tuple[str, str]] = []
        seen: set = set()

        candidates = list(task.target_files)[:MAX_CONTEXT_FILES]

        for rel_path in candidates:
            if rel_path in seen:
                continue
            seen.add(rel_path)

            # Try pre-loaded content first
            if indexed_file_contents and rel_path in indexed_file_contents:
                content = indexed_file_contents[rel_path][:MAX_FILE_CONTEXT_CHARS]
                contexts.append((rel_path, content))
                continue

            # Try reading from workspace (only inside workspace boundary)
            try:
                candidate = (ws / rel_path).resolve()
                if not str(candidate).startswith(str(ws.resolve())):
                    logger.warning(
                        "Path escape attempt blocked in context gathering: %s", rel_path
                    )
                    continue
                if candidate.is_file():
                    text = candidate.read_text(encoding="utf-8", errors="replace")
                    contexts.append((rel_path, text[:MAX_FILE_CONTEXT_CHARS]))
            except Exception as exc:
                logger.debug(
                    "Could not read context file %s: %s", rel_path, exc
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
            try:
                change = CodeChange(
                    task_id=item.get("task_id", task_id),
                    change_type=ChangeType(item.get("change_type", "MODIFY")),
                    target_file=str(item.get("target_file", "")).strip(),
                    unified_diff=str(item.get("unified_diff", "")),
                    new_content=item.get("new_content"),
                    explanation=str(item.get("explanation", "No explanation provided.")),
                    expected_result=str(item.get("expected_result", "")),
                    validation_notes=item.get("validation_notes", []),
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

