"""Planning Agent for DevPilot AI.

Synthesizes user engineering requests, technical constraints, and Code Analyst
findings into structured, dependency-aware engineering tasks.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.schemas.planning_schema import (
    CodeAnalysisResult,
    PlannedTask,
    RepositoryContext,
)
from app.services.llm_service import LLMService, get_llm_service

logger = logging.getLogger(__name__)


class PlanningAgent:
    """Agent that translates requirements into discrete, verifiable engineering tasks."""

    def __init__(self, llm_service: Optional[LLMService] = None):
        self.llm_service = llm_service or get_llm_service()

    def generate_plan(
        self,
        user_request: str,
        constraints: List[str],
        repo_context: RepositoryContext,
        analysis_result: CodeAnalysisResult,
    ) -> List[PlannedTask]:
        """Generate structured task list for the development request.

        Args:
            user_request: Original user development instruction.
            constraints: User constraints or guidelines.
            repo_context: Repository summary metadata.
            analysis_result: Code Analyst inspection result.

        Returns:
            List of PlannedTask items.
        """
        # Attempt LLM-based task decomposition if Groq is configured
        if self.llm_service and self.llm_service._settings.is_groq_configured:
            try:
                tasks = self._plan_with_groq(
                    user_request=user_request,
                    constraints=constraints,
                    repo_context=repo_context,
                    analysis_result=analysis_result,
                )
                if tasks:
                    return tasks
            except Exception as exc:
                logger.warning("Groq plan synthesis encountered an issue: %s. Using deterministic planner.", exc)

        # Fallback deterministic task generation based on request type
        return self._generate_deterministic_tasks(user_request, repo_context, analysis_result)

    def _plan_with_groq(
        self,
        user_request: str,
        constraints: List[str],
        repo_context: RepositoryContext,
        analysis_result: CodeAnalysisResult,
    ) -> Optional[List[PlannedTask]]:
        """Query Groq LLM to decompose feature request into structured tasks."""
        system_prompt = (
            "You are DevPilot AI's Senior Planning Agent. "
            "Given a software development request and codebase architecture, produce a structured, "
            "dependency-ordered engineering implementation plan. "
            "Output strictly valid JSON as an array of task objects matching this structure:\n"
            "[\n"
            "  {\n"
            '    "task_id": "TASK-01",\n'
            '    "title": "Short title",\n'
            '    "description": "Technical description",\n'
            '    "assigned_agent": "Developer Agent",\n'
            '    "priority": "HIGH",\n'
            '    "target_files": ["path/to/file.py"],\n'
            '    "dependencies": [],\n'
            '    "estimated_complexity": "MEDIUM",\n'
            '    "expected_outcome": "Expected outcome description",\n'
            '    "validation_criteria": ["Criteria 1", "Criteria 2"]\n'
            "  }\n"
            "]\n"
            "Agent assignment rules:\n"
            "- Use 'Developer Agent' for tasks that create or modify source files or write/author test files.\n"
            "- Use 'Testing Agent' for the final task that executes the test suite and validates quality.\n"
            "Do not include markdown or explanations outside the JSON array."
        )

        indexed_sample = ", ".join(repo_context.indexed_files[:12]) if repo_context.indexed_files else "none"
        user_prompt = (
            f"User Request: {user_request}\n"
            f"Constraints: {', '.join(constraints) if constraints else 'None specified'}\n"
            f"Repository Name: {repo_context.repository_name}\n"
            f"Languages: {', '.join(repo_context.languages)}\n"
            f"Frameworks: {', '.join(repo_context.frameworks)}\n"
            f"Indexed Files: {indexed_sample}\n"
            f"Relevant Files: {', '.join(analysis_result.relevant_files)}\n"
            f"Relevant Symbols: {', '.join(analysis_result.relevant_symbols[:6])}\n"
            "Decompose this into 4 to 6 discrete engineering tasks with explicit unique task_ids and valid acyclic dependencies."
        )

        response_text = self.llm_service.generate_response(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.2,
        )

        # Extract JSON array from response
        json_match = re.search(r"\[\s*\{.*\}\s*\]", response_text, re.DOTALL)
        if json_match:
            raw_tasks = json.loads(json_match.group(0))
            tasks: List[PlannedTask] = []
            for item in raw_tasks:
                tasks.append(
                    PlannedTask(
                        task_id=item.get("task_id", f"TASK-{len(tasks)+1:02d}"),
                        title=item.get("title", "Engineering Task"),
                        description=item.get("description", ""),
                        assigned_agent=item.get("assigned_agent", "Developer Agent"),
                        priority=item.get("priority", "MEDIUM"),
                        target_files=item.get("target_files", []),
                        dependencies=item.get("dependencies", []),
                        estimated_complexity=item.get("estimated_complexity", "MEDIUM"),
                        expected_outcome=item.get("expected_outcome", ""),
                        validation_criteria=item.get("validation_criteria", []),
                    )
                )
            if tasks:
                return tasks

        return None

    def _generate_deterministic_tasks(
        self,
        user_request: str,
        repo_context: RepositoryContext,
        analysis_result: CodeAnalysisResult,
    ) -> List[PlannedTask]:
        """Generate high-quality, structured deterministic tasks based on request domain."""
        req_lower = user_request.lower()

        # Domain: Authentication / JWT
        if any(w in req_lower for w in ["jwt", "auth", "token", "login", "password"]):
            config_target = "app/core/config.py" if "app/core/config.py" in repo_context.indexed_files else "backend/config.py"
            main_target = "app/main.py" if "app/main.py" in repo_context.indexed_files else "main.py"

            return [
                PlannedTask(
                    task_id="TASK-01",
                    title="Inspect existing authentication and user modules",
                    description="Perform deep static analysis of existing user models, token logic, and session state.",
                    assigned_agent="Code Analyst",
                    priority="HIGH",
                    target_files=analysis_result.relevant_files[:3],
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Catalog of existing symbols, entry points, and authentication state.",
                    validation_criteria=[
                        "Identify existing user models or verify absence",
                        "Determine active framework authentication hooks",
                    ],
                ),
                PlannedTask(
                    task_id="TASK-02",
                    title="Configure environment and security settings",
                    description="Declare JWT_SECRET_KEY, JWT_ALGORITHM, and token expiration variables in configuration.",
                    assigned_agent="Developer Agent",
                    priority="HIGH",
                    target_files=[config_target, ".env.example"],
                    dependencies=["TASK-01"],
                    estimated_complexity="LOW",
                    expected_outcome="Configuration settings expanded with validated security variables.",
                    validation_criteria=[
                        "Config loads JWT secret securely from environment",
                        "Placeholder key added to .env.example without exposing raw secrets",
                    ],
                ),
                PlannedTask(
                    task_id="TASK-03",
                    title="Implement token utility and security service",
                    description="Implement password hashing (bcrypt) and JWT encoding/decoding token verification routines.",
                    assigned_agent="Developer Agent",
                    priority="HIGH",
                    target_files=["app/services/auth_service.py"],
                    dependencies=["TASK-02"],
                    estimated_complexity="MEDIUM",
                    expected_outcome="Reusable AuthService module capable of issuing and verifying bearer tokens.",
                    validation_criteria=[
                        "Create valid signed JWT with expiration timestamp",
                        "Verify and decode bearer token with error handling for expired/invalid tokens",
                    ],
                ),
                PlannedTask(
                    task_id="TASK-04",
                    title="Create authentication schemas and API routes",
                    description="Define login/token Pydantic schemas and expose POST /login and /refresh endpoints.",
                    assigned_agent="Developer Agent",
                    priority="HIGH",
                    target_files=["app/schemas/auth_schema.py", "app/api/routes/auth_routes.py"],
                    dependencies=["TASK-03"],
                    estimated_complexity="MEDIUM",
                    expected_outcome="Authenticated API endpoints accepting credentials and returning JWT tokens.",
                    validation_criteria=[
                        "Reject invalid credentials with HTTP 401 Unauthorized",
                        "Return bearer access token upon valid authentication",
                    ],
                ),
                PlannedTask(
                    task_id="TASK-05",
                    title="Integrate router and secure dependencies",
                    description="Register auth router in main application and declare dependency authentication guard.",
                    assigned_agent="Developer Agent",
                    priority="MEDIUM",
                    target_files=[main_target],
                    dependencies=["TASK-04"],
                    estimated_complexity="LOW",
                    expected_outcome="Application boots with auth endpoints registered in OpenAPI documentation.",
                    validation_criteria=[
                        "Auth routes visible in Swagger UI",
                        "Protected test route enforces Authorization header",
                    ],
                ),
                PlannedTask(
                    task_id="TASK-06",
                    title="Author automated test suite for authentication",
                    description="Write unit and integration tests in tests/test_auth.py covering login, token verification, and 401 edge cases.",
                    assigned_agent="Developer Agent",
                    priority="HIGH",
                    target_files=["tests/test_auth.py"],
                    dependencies=["TASK-05"],
                    estimated_complexity="MEDIUM",
                    expected_outcome="Automated test file tests/test_auth.py created or updated.",
                    validation_criteria=[
                        "Tests cover expired, malformed, and missing token headers",
                    ],
                ),
                PlannedTask(
                    task_id="TASK-07",
                    title="Execute automated test suite for authentication",
                    description="Run automated tests inside the isolated sandbox and evaluate the deterministic quality gate.",
                    assigned_agent="Testing Agent",
                    priority="HIGH",
                    target_files=["tests/test_auth.py"],
                    dependencies=["TASK-06"],
                    estimated_complexity="LOW",
                    expected_outcome="Test suite executes cleanly and passes quality gate.",
                    validation_criteria=[
                        "100% pass rate on auth test suite",
                        "QualityGate evaluates to PASSED",
                    ],
                ),
            ]

        # Domain: Generic feature / bug fix / refactor
        return [
            PlannedTask(
                task_id="TASK-01",
                title="Inspect relevant code modules and dependencies",
                description=f"Analyze existing source code in relation to: {user_request}.",
                assigned_agent="Code Analyst",
                priority="HIGH",
                target_files=analysis_result.relevant_files[:3],
                dependencies=[],
                estimated_complexity="LOW",
                expected_outcome="Verified target files and symbol dependencies.",
                validation_criteria=["Map all functions and classes requiring adjustment"],
            ),
            PlannedTask(
                task_id="TASK-02",
                title="Implement core functionality changes",
                description=f"Implement proposed changes satisfying: {user_request}.",
                assigned_agent="Developer Agent",
                priority="HIGH",
                target_files=analysis_result.relevant_files[:2],
                dependencies=["TASK-01"],
                estimated_complexity="MEDIUM",
                expected_outcome="Feature implementation adhering to existing codebase patterns.",
                validation_criteria=["Code passes static syntax analysis and type checks"],
            ),
            PlannedTask(
                task_id="TASK-03",
                title="Author automated test suite and regression checks",
                description="Write unit and integration tests validating the implemented behavior.",
                assigned_agent="Developer Agent",
                priority="HIGH",
                target_files=["tests/test_feature.py"],
                dependencies=["TASK-02"],
                estimated_complexity="MEDIUM",
                expected_outcome="Automated test suite written covering the new behavior.",
                validation_criteria=["Test file covers happy path and regression edge cases"],
            ),
            PlannedTask(
                task_id="TASK-04",
                title="Execute automated test suite and verify quality gate",
                description="Run automated tests in the isolated sandbox and verify all tests pass.",
                assigned_agent="Testing Agent",
                priority="HIGH",
                target_files=["tests/test_feature.py"],
                dependencies=["TASK-03"],
                estimated_complexity="LOW",
                expected_outcome="All automated tests execute and pass the quality gate.",
                validation_criteria=["All tests execute and pass successfully"],
            ),
            PlannedTask(
                task_id="TASK-05",
                title="Conduct architectural code review",
                description="Review modifications against security, styling, and maintainability standards.",
                assigned_agent="Code Review Agent",
                priority="MEDIUM",
                target_files=analysis_result.relevant_files[:2],
                dependencies=["TASK-04"],
                estimated_complexity="LOW",
                expected_outcome="Verified code quality report.",
                validation_criteria=["No linting or security warnings detected"],
            ),
        ]

