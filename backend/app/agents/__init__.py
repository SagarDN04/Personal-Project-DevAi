"""Multi-Agent System package for DevPilot AI.

Contains specialized autonomous agents coordinating software engineering tasks:
- SupervisorAgent: Master orchestration, request classification, plan approval.
- CodeAnalystAgent: Codebase inspection using Day 3 AST indexes.
- PlanningAgent: Actionable task decomposition and dependency mapping.
- TaskRouter: Dependency validation, agent capability matching, execution staging.
- RiskAnalyzer: Security, breaking-change, and architectural risk assessment.
- CodeGenerationAgent: LLM-driven code change generation (Day 5).
- PatchValidator: Path-safe patch validation before filesystem writes (Day 5).
- RollbackManager: Pre-execution snapshot management and restore (Day 5).
- CodeExecutorAgent: Safe isolated patch application and lifecycle management (Day 5).
- TestCommandDetector: Test framework detection and allowlisted command selection (Day 6).
- ResultAnalyzer: Sandbox output parsing and test count extraction (Day 6).
- QualityGate: Deterministic quality gate evaluation (Day 6).
- TestRunnerAgent: Full validation pipeline orchestration (Day 6).
"""

from app.agents.code_analyst_agent import CodeAnalystAgent
from app.agents.planning_agent import PlanningAgent
from app.agents.risk_analyzer import RiskAnalyzer
from app.agents.supervisor_agent import SupervisorAgent, get_supervisor_agent
from app.agents.task_router import TaskRouter
from app.agents.code_generation_agent import CodeGenerationAgent, get_code_generation_agent
from app.agents.patch_validator import PatchValidator
from app.agents.rollback_manager import RollbackManager
from app.agents.code_executor_agent import CodeExecutorAgent, get_code_executor_agent
from app.agents.test_command_detector import TestCommandDetector
from app.agents.result_analyzer import ResultAnalyzer
from app.agents.quality_gate import QualityGate
from app.agents.test_runner_agent import TestRunnerAgent, get_validation_runner

__all__ = [
    "SupervisorAgent",
    "get_supervisor_agent",
    "CodeAnalystAgent",
    "PlanningAgent",
    "TaskRouter",
    "RiskAnalyzer",
    "CodeGenerationAgent",
    "get_code_generation_agent",
    "PatchValidator",
    "RollbackManager",
    "CodeExecutorAgent",
    "get_code_executor_agent",
    "TestCommandDetector",
    "ResultAnalyzer",
    "QualityGate",
    "TestRunnerAgent",
    "get_validation_runner",
]

