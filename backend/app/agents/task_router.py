"""Task Router Agent for DevPilot AI.

Validates task dependencies, computes topological execution stages,
ensures correct specialized agent assignments, and guarantees valid ordering.
"""

import logging
from collections import defaultdict, deque
from typing import Dict, List, Set, Tuple

from app.schemas.planning_schema import PlannedTask

logger = logging.getLogger(__name__)

# Standard Agent Assignment Rules
AGENT_CAPABILITIES = {
    "Code Analyst": ["inspect", "analyze", "scan", "trace", "read", "evaluate", "gather"],
    "Planning Agent": ["plan", "design", "architect", "decompose", "sequence"],
    "Risk Analyzer": ["risk", "security", "vulnerability", "audit", "breaking"],
    "Developer Agent": ["implement", "write", "code", "create", "modify", "patch", "build", "refactor"],
    "Testing Agent": ["test", "verify", "benchmark", "validate", "assert", "coverage"],
    "Code Review Agent": ["review", "lint", "standards", "compliance"],
    "Supervisor": ["coordinate", "approve", "supervise", "finalize", "stage"],
}


class TaskRouter:
    """Validates dependencies, prevents circular tasks, and schedules execution stages."""

    def assign_agent(self, task: PlannedTask) -> str:
        """Verify or auto-assign the most appropriate agent for a task based on action verbs."""
        if task.assigned_agent and task.assigned_agent in AGENT_CAPABILITIES:
            return task.assigned_agent

        text = f"{task.title} {task.description}".lower()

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

    def validate_and_stage_tasks(self, tasks: List[PlannedTask]) -> Tuple[List[PlannedTask], List[List[str]]]:
        """Validate task graph, assign agents, and compute topologically sorted execution stages.

        Args:
            tasks: List of PlannedTask items.

        Returns:
            Tuple of (updated tasks with validated agents, execution stages as List[List[task_id]]).

        Raises:
            ValueError: If a task depends on a non-existent task ID, or if circular task dependencies exist.
        """
        task_map: Dict[str, PlannedTask] = {t.task_id: t for t in tasks}
        task_ids = set(task_map.keys())

        # 1. Validate that all dependencies exist and update agent assignments
        for task in tasks:
            task.assigned_agent = self.assign_agent(task)
            for dep in task.dependencies:
                if dep not in task_ids:
                    raise ValueError(
                        f"Task '{task.task_id}' specifies non-existent prerequisite dependency '{dep}'."
                    )
                if dep == task.task_id:
                    raise ValueError(f"Task '{task.task_id}' cannot depend on itself.")

        # 2. Build dependency graph for topological staging
        # in_degree: number of prerequisite tasks remaining
        in_degree: Dict[str, int] = {t_id: 0 for t_id in task_ids}
        dependents: Dict[str, List[str]] = defaultdict(list)

        for task in tasks:
            for dep in task.dependencies:
                dependents[dep].append(task.task_id)
                in_degree[task.task_id] += 1

        # 3. Kahn's Algorithm for Stage-by-Stage Topological Sorting
        current_queue: deque[str] = deque([t_id for t_id, deg in in_degree.items() if deg == 0])
        stages: List[List[str]] = []
        processed_count = 0

        while current_queue:
            # All tasks currently in queue have 0 unmet prerequisites and can run concurrently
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

        return tasks, stages

