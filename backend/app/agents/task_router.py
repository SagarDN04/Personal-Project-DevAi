"""Task Router Agent for DevPilot AI.

Validates task dependencies, computes topological execution stages,
ensures correct specialized agent assignments, and guarantees valid ordering.
"""

import logging
import re
from collections import defaultdict, deque
from typing import Dict, List, Set, Tuple

from app.schemas.planning_schema import PlannedTask

logger = logging.getLogger(__name__)

VALID_TASK_TYPES: Set[str] = {
    "ANALYSIS",
    "DOCUMENTATION",
    "PLANNING",
    "IMPLEMENTATION",
    "TESTING",
    "VALIDATION",
}

_READ_ONLY_ANALYSIS_VERBS_RE = re.compile(
    r"\b(inspect|analyze|analyse|audit|examine|discover|catalog|map|identify|list files|read\s+readme|overview|summarize|summarise|understand|check structure|architecture)\b",
    re.IGNORECASE,
)
_MUTATION_VERBS_RE = re.compile(
    r"\b(implement|create|add\s+(?:endpoint|route|model|service|feature|test|file|component)|modify|edit|fix|patch|refactor|write\s+(?:code|test)|generate\s+code|build|migrate|delete)\b",
    re.IGNORECASE,
)
_DOC_VERBS_RE = re.compile(
    r"\b(readme|documentation|document\b|api\s+docs|changelog|architecture\s+doc)\b",
    re.IGNORECASE,
)

# Standard Agent Assignment Rules
AGENT_CAPABILITIES = {
    "Code Analyst": ["inspect", "analyze", "scan", "trace", "read", "evaluate", "gather", "discover", "catalog"],
    "Planning Agent": ["plan", "design", "architect", "decompose", "sequence"],
    "Risk Analyzer": ["risk", "security", "vulnerability", "audit", "breaking"],
    "Documentation Agent": ["readme", "documentation", "document", "changelog"],
    "Developer Agent": ["implement", "write", "code", "create", "modify", "patch", "build", "refactor"],
    "Testing Agent": ["test", "verify", "benchmark", "validate", "assert", "coverage"],
    "Code Review Agent": ["review", "lint", "standards", "compliance"],
    "Supervisor": ["coordinate", "approve", "supervise", "finalize", "stage"],
}


class TaskRouter:
    """Validates dependencies, prevents circular tasks, and schedules execution stages."""

    @staticmethod
    def classify_task_type(task: PlannedTask) -> str:
        """Classify a task into ANALYSIS, DOCUMENTATION, PLANNING, IMPLEMENTATION, TESTING, or VALIDATION."""
        explicit = (getattr(task, "task_type", None) or "").strip().upper()
        role = (task.assigned_agent or "").strip().lower()
        text = f"{task.title} {task.description}".strip()
        text_low = text.lower()

        has_read_only_verb = bool(_READ_ONLY_ANALYSIS_VERBS_RE.search(text))
        has_mutation_verb = bool(_MUTATION_VERBS_RE.search(text))

        # Strong self-correction: if LLM tagged an obviously read-only inspection task as "Developer Agent",
        # classify it accurately as ANALYSIS so it is never forced through patch generation.
        if has_read_only_verb and not has_mutation_verb and role == "developer agent":
            if _DOC_VERBS_RE.search(text_low) and any(w in text_low for w in ("generate", "write", "update", "save")):
                return "DOCUMENTATION"
            return "ANALYSIS"

        if explicit in VALID_TASK_TYPES:
            return explicit

        if role == "testing agent" or any(w in text_low for w in ["run test", "execute test", "test suite", "coverage", "pytest", "vitest", "jest"]):
            if "validate" in text_low or "quality gate" in text_low:
                return "VALIDATION"
            return "TESTING"
        if role == "documentation agent" or (_DOC_VERBS_RE.search(text_low) and not has_mutation_verb):
            return "DOCUMENTATION"
        if role == "planning agent" or (any(w in text_low for w in ["execution plan", "task graph", "roadmap"]) and not has_mutation_verb):
            return "PLANNING"
        if role in {"code analyst", "risk analyzer", "code review agent"} or (has_read_only_verb and not has_mutation_verb):
            return "ANALYSIS"
        if any(w in text_low for w in ["validate", "integrity check", "security check"]) and not has_mutation_verb:
            return "VALIDATION"

        return "IMPLEMENTATION"

    def assign_agent(self, task: PlannedTask) -> str:
        """Verify or auto-assign the most appropriate agent for a task based on intent and task_type."""
        task_type = self.classify_task_type(task)
        task.task_type = task_type
        text = f"{task.title} {task.description}".lower()

        # Override misrouted read-only ANALYSIS tasks even if LLM emitted "Developer Agent"
        if task_type == "ANALYSIS":
            if any(w in text for w in ["risk", "security", "vulnerability"]):
                return "Risk Analyzer"
            if "review" in text and "architecture" not in text:
                return "Code Review Agent"
            return "Code Analyst"
        if task_type == "PLANNING":
            return "Planning Agent"
        if task_type == "DOCUMENTATION":
            if task.assigned_agent in {"Developer Agent", "Documentation Agent"}:
                return task.assigned_agent
            return "Documentation Agent"
        if task_type in {"TESTING", "VALIDATION"}:
            if task.assigned_agent in {"Testing Agent", "Developer Agent", "Risk Analyzer"} and task.assigned_agent != "Developer Agent":
                return task.assigned_agent
            return "Testing Agent" if ("test" in text or task_type == "TESTING") else "Code Analyst"

        if task.assigned_agent and task.assigned_agent in AGENT_CAPABILITIES:
            return task.assigned_agent

        if any(w in text for w in ["test", "assert", "verify", "coverage"]):
            return "Testing Agent"
        if any(w in text for w in ["risk", "security", "vulnerability"]):
            return "Risk Analyzer"
        if any(w in text for w in ["inspect", "analyze", "scan"]):
            return "Code Analyst"
        if any(w in text for w in ["plan", "design", "architect"]):
            return "Planning Agent"
        if any(w in text for w in ["review", "lint"]):
            return "Code Review Agent"

        return "Developer Agent"

    def validate_and_compute_stages(self, tasks: List[PlannedTask]) -> List[List[str]]:
        """Validate task IDs, dependencies, and compute topologically sorted stages.

        Raises:
            ValueError: If duplicate task IDs, empty task IDs, non-existent prerequisite IDs,
                        self-dependencies, or circular dependencies are present.
        """
        seen_ids: Set[str] = set()
        task_map: Dict[str, PlannedTask] = {}
        for task in tasks:
            tid = (task.task_id or "").strip()
            if not tid:
                raise ValueError("Task ID cannot be empty.")
            if tid in seen_ids:
                raise ValueError(f"Duplicate task_id detected in planned tasks: '{tid}'.")
            seen_ids.add(tid)
            task_map[tid] = task

        task_ids = set(task_map.keys())

        # 1. Validate that all dependencies exist and are not self-referential
        for task in tasks:
            for dep in task.dependencies:
                if dep not in task_ids:
                    raise ValueError(
                        f"Task '{task.task_id}' specifies non-existent prerequisite dependency '{dep}'."
                    )
                if dep == task.task_id:
                    raise ValueError(f"Task '{task.task_id}' cannot depend on itself.")

        # 2. Build deduplicated dependency graph for topological staging
        in_degree: Dict[str, int] = {t_id: 0 for t_id in task_ids}
        dependents: Dict[str, List[str]] = defaultdict(list)

        for task in tasks:
            unique_deps = list(dict.fromkeys(task.dependencies))
            for dep in unique_deps:
                dependents[dep].append(task.task_id)
                in_degree[task.task_id] += 1

        # 3. Kahn's Algorithm for Stage-by-Stage Topological Sorting
        current_queue: deque[str] = deque([t_id for t_id, deg in in_degree.items() if deg == 0])
        stages: List[List[str]] = []
        processed_count = 0

        while current_queue:
            stage_tasks = list(current_queue)
            current_queue.clear()
            stages.append(sorted(stage_tasks))
            processed_count += len(stage_tasks)

            next_candidates = []
            for t_id in stage_tasks:
                for dependent in dependents[t_id]:
                    in_degree[dependent] -= 1
                    if in_degree[dependent] == 0:
                        next_candidates.append(dependent)

            for cand in next_candidates:
                current_queue.append(cand)

        # 4. Check for circular dependencies in task graph
        if processed_count < len(tasks):
            unprocessed = [t_id for t_id, deg in in_degree.items() if deg > 0]
            raise ValueError(
                f"Circular dependency detected in planned tasks involving: {unprocessed}"
            )

        return stages

    def validate_and_stage_tasks(self, tasks: List[PlannedTask]) -> Tuple[List[PlannedTask], List[List[str]]]:
        """Validate task graph, assign agents, and compute topologically sorted execution stages.

        Args:
            tasks: List of PlannedTask items.

        Returns:
            Tuple of (updated tasks with validated agents, execution stages as List[List[task_id]]).

        Raises:
            ValueError: If duplicate task IDs, non-existent dependencies, self-dependencies,
                        or circular task dependencies exist.
        """
        stages = self.validate_and_compute_stages(tasks)
        for task in tasks:
            task.assigned_agent = self.assign_agent(task)
        return tasks, stages

