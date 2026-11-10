"""Supervisor Agent for DevPilot AI.

Master orchestrator of the multi-agent system. Classifies user development requests,
retrieves repository code intelligence, coordinates specialized agents,
generates structured execution plans, and manages user approval states.
"""

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from app.agents.code_analyst_agent import CodeAnalystAgent
from app.agents.planning_agent import PlanningAgent
from app.agents.risk_analyzer import RiskAnalyzer
from app.agents.task_router import TaskRouter
from app.core.config import Settings, get_settings
from app.schemas.planning_schema import (
    ExecutionPlanResponse,
    PlanApprovalResponse,
    PlanningRequest,
    RepositoryContext,
    RequestClassification,
)
from app.services.code_indexer import CodeIndexer, get_code_indexer
from app.services.llm_service import LLMService, get_llm_service

logger = logging.getLogger(__name__)


class SupervisorAgent:
    """Master agent coordinating Code Analyst, Planning Agent, Task Router, and Risk Analyzer."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        llm_service: Optional[LLMService] = None,
        code_indexer: Optional[CodeIndexer] = None,
    ):
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service()
        self.code_indexer = code_indexer or get_code_indexer()

        # Instantiate specialized sub-agents
        self.code_analyst = CodeAnalystAgent(self.llm_service)
        self.planning_agent = PlanningAgent(self.llm_service)
        self.task_router = TaskRouter()
        self.risk_analyzer = RiskAnalyzer()

    def classify_request(self, request_text: str) -> RequestClassification:
        """Classify user intent into standardized development categories."""
        text = request_text.lower()

        if any(w in text for w in ["jwt", "auth", "token", "login", "password", "session", "oauth", "security"]):
            req_type = "AUTHENTICATION"
            summary = "Implement authentication and secure access control."
            components = ["auth", "security", "config", "api"]
        elif any(w in text for w in ["fix", "bug", "error", "crash", "issue", "exception", "fault"]):
            req_type = "BUG_FIX"
            summary = "Investigate, isolate, and resolve reported bug or regression."
            components = ["debugging", "testing", "core"]
        elif any(w in text for w in ["db", "database", "sql", "migration", "table", "schema", "model", "orm"]):
            req_type = "DATABASE"
            summary = "Implement or adjust database models, migrations, or data access layer."
            components = ["database", "models", "schemas"]
        elif any(w in text for w in ["refactor", "clean", "modularize", "reorganize", "decouple"]):
            req_type = "REFACTORING"
            summary = "Restructure and improve code modularity without changing external behavior."
            components = ["core", "refactoring", "architecture"]
        elif any(w in text for w in ["speed", "performance", "cache", "async", "latency", "benchmark"]):
            req_type = "PERFORMANCE"
            summary = "Optimize application latency, memory consumption, or concurrency."
            components = ["performance", "caching", "async"]
        else:
            req_type = "FEATURE_ADDITION"
            summary = "Develop and integrate new feature or API endpoints."
            components = ["api", "service", "schemas"]

        return RequestClassification(
            request_type=req_type,
            summary=summary,
            target_components=components,
        )

    def retrieve_repository_context(self, repository_id: str) -> RepositoryContext:
        """Gather codebase summary, symbols, and dependency graph from Day 3 indexer."""
        code_index = self.code_indexer.get_index(repository_id)
        symbols = self.code_indexer.get_symbols(repository_id)
        dependencies = self.code_indexer.get_dependencies(repository_id)

        # Calculate high-centrality files (files with highest incoming dependency count)
        in_degree: Dict[str, int] = {}
        for source, targets in dependencies.adjacency_list.items():
            for target in targets:
                in_degree[target] = in_degree.get(target, 0) + 1

        sorted_central = sorted(in_degree.items(), key=lambda x: x[1], reverse=True)
        high_centrality_files = [f for f, count in sorted_central if count >= 2]

        return RepositoryContext(
            repository_id=repository_id,
            repository_name=code_index.repository_name,
            languages=code_index.indexed_languages,
            frameworks=[],
            total_files=code_index.total_files_indexed,
            indexed_files=[f.file_path for f in code_index.files],
            symbols_summary={
                "functions": symbols.total_functions,
                "classes": symbols.total_classes,
                "methods": symbols.total_methods,
            },
            high_centrality_files=high_centrality_files,
        )

    def create_plan(
        self,
        repository_id: str,
        planning_request: PlanningRequest,
    ) -> ExecutionPlanResponse:
        """Coordinate multi-agent planning workflow and produce a structured execution plan.

        Flow:
            User Request
            → Supervisor (Validation & Classification)
            → Repository Context Retrieval
            → Code Analyst (Architectural Inspection)
            → Planning Agent (Task Generation)
            → Task Router (Dependency Validation & Topological Staging)
            → Risk Analyzer (Security & Impact Assessment)
            → Supervisor (Final Plan Synthesis & Persistence)
        """
        request_text = planning_request.request.strip()
        if not request_text:
            raise ValueError("Planning request cannot be empty.")

        # 1. Classify Request
        classification = self.classify_request(request_text)

        # 2. Retrieve Repository Context
        repo_context = self.retrieve_repository_context(repository_id)
        code_index = self.code_indexer.get_index(repository_id)
        symbols = self.code_indexer.get_symbols(repository_id)
        dependencies = self.code_indexer.get_dependencies(repository_id)

        # 3. Code Analyst Agent: inspect existing codebase
        analysis_result = self.code_analyst.analyze(
            user_request=request_text,
            repo_context=repo_context,
            code_index=code_index,
            symbols=symbols,
            dependencies=dependencies,
        )

        # 4. Planning Agent: formulate discrete tasks
        raw_tasks = self.planning_agent.generate_plan(
            user_request=request_text,
            constraints=planning_request.constraints,
            repo_context=repo_context,
            analysis_result=analysis_result,
        )

        # 5. Task Router: validate dependencies and compute topological stages
        validated_tasks, execution_order = self.task_router.validate_and_stage_tasks(raw_tasks)

        # 6. Risk Analyzer: evaluate potential breaking changes and security hazards
        risk_assessment = self.risk_analyzer.analyze_risks(
            user_request=request_text,
            repo_context=repo_context,
            analysis_result=analysis_result,
            dependencies=dependencies,
        )

        # 7. Supervisor: assemble final execution plan
        plan_id = str(uuid.uuid4())
        created_timestamp = datetime.now(timezone.utc).isoformat()

        plan = ExecutionPlanResponse(
            plan_id=plan_id,
            repository_id=repository_id,
            user_request=request_text,
            classification=classification,
            repository_analysis=analysis_result,
            tasks=validated_tasks,
            execution_order=execution_order,
            risk_assessment=risk_assessment,
            approval_status="PENDING_APPROVAL",
            created_at=created_timestamp,
        )

        # Persist plan in repository workspace
        self._save_plan(repository_id, plan)

        logger.info(
            "Execution plan %s created successfully for repository %s with %d tasks.",
            plan_id,
            repository_id,
            len(validated_tasks),
        )
        return plan

    def _get_plans_dir(self, repository_id: str) -> Path:
        plans_dir = Path(self.settings.WORKSPACE_DIR) / repository_id / "plans"
        plans_dir.mkdir(parents=True, exist_ok=True)
        return plans_dir

    def _save_plan(self, repository_id: str, plan: ExecutionPlanResponse) -> None:
        plans_dir = self._get_plans_dir(repository_id)
        plan_file = plans_dir / f"{plan.plan_id}.json"
        with open(plan_file, "w", encoding="utf-8") as f:
            json.dump(plan.model_dump(), f, indent=2)

    def get_plan(self, repository_id: str, plan_id: str) -> ExecutionPlanResponse:
        """Retrieve previously generated execution plan."""
        plans_dir = self._get_plans_dir(repository_id)
        plan_file = plans_dir / f"{plan_id}.json"
        if not plan_file.exists():
            raise FileNotFoundError(f"Execution plan '{plan_id}' not found for repository '{repository_id}'.")

        with open(plan_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return ExecutionPlanResponse(**data)

    def approve_plan(
        self,
        repository_id: str,
        plan_id: str,
        approval_notes: Optional[str] = None,
    ) -> PlanApprovalResponse:
        """Record user approval for an execution plan without executing code changes.

        Day 4 Restriction: Approval solely records authorization; code execution occurs in Day 5.
        """
        plan = self.get_plan(repository_id, plan_id)
        approved_timestamp = datetime.now(timezone.utc).isoformat()

        # Update approval state
        plan.approval_status = "APPROVED"
        plan.approved_at = approved_timestamp
        if approval_notes:
            plan.approval_notes = approval_notes

        self._save_plan(repository_id, plan)
        logger.info("Plan %s for repository %s marked as APPROVED.", plan_id, repository_id)

        return PlanApprovalResponse(
            plan_id=plan_id,
            repository_id=repository_id,
            status="APPROVED",
            message="Execution plan approved successfully. Ready for agent code execution in subsequent milestone.",
            approved_at=approved_timestamp,
        )


_supervisor_agent_instance: Optional[SupervisorAgent] = None


def get_supervisor_agent() -> SupervisorAgent:
    """FastAPI dependency provider for SupervisorAgent."""
    global _supervisor_agent_instance
    if _supervisor_agent_instance is None:
        _supervisor_agent_instance = SupervisorAgent()
    return _supervisor_agent_instance

