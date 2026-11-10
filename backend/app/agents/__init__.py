"""Multi-Agent System package for DevPilot AI.

Contains specialized autonomous agents coordinating software engineering tasks:
- SupervisorAgent: Master orchestration, request classification, plan approval.
- CodeAnalystAgent: Codebase inspection using Day 3 AST indexes.
- PlanningAgent: Actionable task decomposition and dependency mapping.
- TaskRouter: Dependency validation, agent capability matching, execution staging.
- RiskAnalyzer: Security, breaking-change, and architectural risk assessment.
"""

from app.agents.code_analyst_agent import CodeAnalystAgent
from app.agents.planning_agent import PlanningAgent
from app.agents.risk_analyzer import RiskAnalyzer
from app.agents.supervisor_agent import SupervisorAgent, get_supervisor_agent
from app.agents.task_router import TaskRouter

__all__ = [
    "SupervisorAgent",
    "get_supervisor_agent",
    "CodeAnalystAgent",
    "PlanningAgent",
    "TaskRouter",
    "RiskAnalyzer",
]
