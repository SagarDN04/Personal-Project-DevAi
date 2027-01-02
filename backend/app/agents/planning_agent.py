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
        request_type: Optional[str] = None,
        architecture_plan: Optional[Dict[str, Any]] = None,
        requirements_profile: Optional[Dict[str, Any]] = None,
    ) -> List[PlannedTask]:
        """Generate structured task list for the development request.

        Args:
            user_request: Original user development instruction.
            constraints: User constraints or guidelines.
            repo_context: Repository summary metadata.
            analysis_result: Code Analyst inspection result.
            request_type: Classified intent category from SupervisorAgent.
            architecture_plan: Optional greenfield architecture blueprint.
            requirements_profile: Optional parsed requirements profile.

        Returns:
            List of PlannedTask items.
        """
        # For greenfield empty workspaces with an architecture blueprint, keep task targets tightly aligned
        if not repo_context.indexed_files and architecture_plan:
            return self._generate_greenfield_tasks(
                user_request=user_request,
                architecture_plan=architecture_plan,
                requirements_profile=requirements_profile or {},
            )

        # Attempt LLM-based task decomposition if Groq is configured
        if self.llm_service and self.llm_service._settings.is_groq_configured:
            try:
                tasks = self._plan_with_groq(
                    user_request=user_request,
                    constraints=constraints,
                    repo_context=repo_context,
                    analysis_result=analysis_result,
                    request_type=request_type,
                )
                if tasks:
                    return tasks
            except Exception as exc:
                logger.warning("Groq plan synthesis encountered an issue: %s. Using deterministic planner.", exc)

        # Fallback deterministic task generation based on request type
        return self._generate_deterministic_tasks(
            user_request, repo_context, analysis_result, request_type=request_type
        )

    @staticmethod
    def _generate_greenfield_tasks(
        *,
        user_request: str,
        architecture_plan: Dict[str, Any],
        requirements_profile: Dict[str, Any],
    ) -> List[PlannedTask]:
        """Generate stack-aware, dependency-ordered implementation tasks for an empty project workspace."""
        planned_files: List[str] = list(architecture_plan.get("planned_files") or [])
        config_files = [
            p
            for p in planned_files
            if p.lower().endswith(
                ("package.json", "requirements.txt", "pyproject.toml", "pom.xml", "go.mod", "composer.json", "tsconfig.json", ".gitignore", ".env.example", "pytest.ini", "phpunit.xml")
            )
            or p.lower().endswith(".csproj")
        ]
        test_files = [
            p
            for p in planned_files
            if p not in config_files and ("test" in p.lower() or "spec" in p.lower())
        ]
        doc_files = [
            p for p in planned_files if p.lower().endswith(".md") and p not in config_files and p not in test_files
        ] or ["README.md"]
        frontend_files = [
            p
            for p in planned_files
            if p not in config_files
            and p not in test_files
            and p not in doc_files
            and (
                p.lower().startswith(("frontend/", "src/", "app/"))
                and p.lower().endswith((".tsx", ".ts", ".jsx", ".js", ".vue", ".html", ".css"))
            )
        ]
        backend_or_core_files = [
            p
            for p in planned_files
            if p not in config_files
            and p not in test_files
            and p not in doc_files
            and p not in frontend_files
        ]

        stack_label = (
            requirements_profile.get("template_id")
            or architecture_plan.get("template_id")
            or "project"
        )
        tasks: List[PlannedTask] = []

        if config_files:
            tasks.append(
                PlannedTask(
                    task_id=f"TASK-{len(tasks) + 1:02d}",
                    title="Initialize project manifests and environment configuration",
                    description=f"Create configuration files, dependency manifests, .env.example, and .gitignore for {stack_label}.",
                    assigned_agent="Developer Agent",
                    task_type="IMPLEMENTATION",
                    priority="HIGH",
                    target_files=config_files,
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Project manifests, environment templates, and build configuration created.",
                    validation_criteria=["Configuration files valid and free of secrets"],
                )
            )

        config_dep = [tasks[-1].task_id] if tasks else []
        if backend_or_core_files:
            tasks.append(
                PlannedTask(
                    task_id=f"TASK-{len(tasks) + 1:02d}",
                    title="Implement core application modules and entrypoints",
                    description=f"Create core application source files, models, and routes for: {user_request}.",
                    assigned_agent="Developer Agent",
                    task_type="IMPLEMENTATION",
                    priority="HIGH",
                    target_files=backend_or_core_files,
                    dependencies=list(config_dep),
                    estimated_complexity="MEDIUM",
                    expected_outcome="Core application entrypoints, domain modules, and routes implemented.",
                    validation_criteria=["All source modules created inside isolated execution workspace"],
                )
            )

        if frontend_files:
            # Independent of backend core files when manifests exist, preventing file collisions
            tasks.append(
                PlannedTask(
                    task_id=f"TASK-{len(tasks) + 1:02d}",
                    title="Implement frontend UI modules and application layout",
                    description=f"Create frontend entrypoints, UI components, and stylesheets for: {user_request}.",
                    assigned_agent="Developer Agent",
                    task_type="IMPLEMENTATION",
                    priority="HIGH",
                    target_files=frontend_files,
                    dependencies=list(config_dep),
                    estimated_complexity="MEDIUM",
                    expected_outcome="Frontend application pages and components created.",
                    validation_criteria=["Valid component exports and config wiring"],
                )
            )

        impl_deps = [t.task_id for t in tasks]
        if test_files:
            tasks.append(
                PlannedTask(
                    task_id=f"TASK-{len(tasks) + 1:02d}",
                    title="Create automated unit and integration tests",
                    description=f"Author automated test suite ({requirements_profile.get('testing_framework', 'auto')}) validating generated application.",
                    assigned_agent="Developer Agent",
                    task_type="IMPLEMENTATION",
                    priority="HIGH",
                    target_files=test_files,
                    dependencies=list(impl_deps),
                    estimated_complexity="MEDIUM",
                    expected_outcome="Automated tests created matching project test runner.",
                    validation_criteria=["Tests target generated modules cleanly"],
                )
            )

        tasks.append(
            PlannedTask(
                task_id=f"TASK-{len(tasks) + 1:02d}",
                title="Generate project README and architecture documentation",
                description=f"Create README documentation describing architecture, files, and setup commands for: {user_request}.",
                assigned_agent="Documentation Agent",
                task_type="DOCUMENTATION",
                priority="MEDIUM",
                target_files=doc_files,
                dependencies=list(impl_deps),
                estimated_complexity="LOW",
                expected_outcome="Project documentation reflects generated architecture accurately.",
                validation_criteria=["Documentation lists real generated files"],
            )
        )

        test_dep = [tasks[-2].task_id] if test_files else list(impl_deps)
        tasks.append(
            PlannedTask(
                task_id=f"TASK-{len(tasks) + 1:02d}",
                title="Execute automated tests and verify quality gate",
                description="Run generated test suite inside isolated Docker sandbox and evaluate quality gate.",
                assigned_agent="Testing Agent",
                task_type="TESTING",
                priority="HIGH",
                target_files=test_files or planned_files[:2],
                dependencies=test_dep,
                estimated_complexity="LOW",
                expected_outcome="Test framework detected, executed in sandbox, and quality gate recorded.",
                validation_criteria=["Zero failing assertions"],
            )
        )
        return tasks

    def _plan_with_groq(
        self,
        user_request: str,
        constraints: List[str],
        repo_context: RepositoryContext,
        analysis_result: CodeAnalysisResult,
        request_type: Optional[str] = None,
    ) -> Optional[List[PlannedTask]]:
        """Query Groq LLM to decompose request into structured, properly typed tasks."""
        is_analysis_only = (request_type or "").upper() == "ANALYSIS"
        is_doc_only = (request_type or "").upper() == "DOCUMENTATION"

        system_prompt = (
            "You are DevPilot AI's Senior Planning Agent. "
            "Given a software engineering request and codebase architecture, produce a structured, "
            "dependency-ordered engineering plan. "
            "Output strictly valid JSON as an array of task objects matching this structure:\n"
            "[\n"
            "  {\n"
            '    "task_id": "TASK-01",\n'
            '    "title": "Short title",\n'
            '    "description": "Technical description",\n'
            '    "task_type": "ANALYSIS | DOCUMENTATION | PLANNING | IMPLEMENTATION | TESTING | VALIDATION",\n'
            '    "assigned_agent": "Code Analyst | Risk Analyzer | Code Review Agent | Documentation Agent | Planning Agent | Developer Agent | Testing Agent",\n'
            '    "priority": "HIGH",\n'
            '    "target_files": ["path/to/file.py"],\n'
            '    "dependencies": [],\n'
            '    "estimated_complexity": "MEDIUM",\n'
            '    "expected_outcome": "Expected outcome description",\n'
            '    "validation_criteria": ["Criteria 1", "Criteria 2"]\n'
            "  }\n"
            "]\n"
            "CRITICAL Agent & Task Type Rules:\n"
            "- Read-only inspection tasks (listing files, reading README, discovering APIs, inspecting database models, analyzing frontend/backend/dependencies/tests) MUST use task_type='ANALYSIS' and assigned_agent='Code Analyst' or 'Risk Analyzer' or 'Code Review Agent' (NEVER 'Developer Agent').\n"
            "- Independent analysis tasks (e.g., frontend analysis, backend analysis, dependency inspection, test inspection) MUST have dependencies=[] so they run in parallel without blocking one another.\n"
            "- Documentation authoring/generation tasks MUST use task_type='DOCUMENTATION' and assigned_agent='Documentation Agent'.\n"
            "- Only tasks that genuinely create or modify source/test code MUST use task_type='IMPLEMENTATION' and assigned_agent='Developer Agent'.\n"
            "- Test runner tasks MUST use task_type='TESTING' and assigned_agent='Testing Agent'.\n"
            + (
                "- THIS REQUEST IS ANALYSIS-ONLY: output ONLY read-only ANALYSIS tasks (`dependencies: []` for independent aspects). NEVER include IMPLEMENTATION or Developer Agent tasks.\n"
                if is_analysis_only
                else (
                    "- THIS REQUEST IS DOCUMENTATION: focus on inspecting modules ('Code Analyst') and generating documentation ('Documentation Agent').\n"
                    if is_doc_only
                    else ""
                )
            )
            + "Do not include markdown or explanations outside the JSON array."
        )

        indexed_sample = ", ".join(repo_context.indexed_files[:12]) if repo_context.indexed_files else "none"
        user_prompt = (
            f"Classified Request Type: {request_type or 'AUTO'}\n"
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
                default_agent = "Code Analyst" if is_analysis_only else "Developer Agent"
                default_type = "ANALYSIS" if is_analysis_only else ("DOCUMENTATION" if is_doc_only else None)
                tasks.append(
                    PlannedTask(
                        task_id=item.get("task_id", f"TASK-{len(tasks)+1:02d}"),
                        title=item.get("title", "Engineering Task"),
                        description=item.get("description", ""),
                        assigned_agent=item.get("assigned_agent") or default_agent,
                        task_type=item.get("task_type") or default_type,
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
        request_type: Optional[str] = None,
    ) -> List[PlannedTask]:
        """Generate high-quality, stack-appropriate deterministic tasks based on request domain."""
        req_lower = user_request.lower()
        indexed = repo_context.indexed_files or []
        langs_low = {l.lower() for l in (repo_context.languages or [])}

        # Pick stack-appropriate default test path
        default_test_target = "tests/test_feature.py"
        if "go" in langs_low or any(f.endswith(".go") for f in indexed):
            default_test_target = "main_test.go"
        elif "java" in langs_low or any(f.endswith(".java") for f in indexed):
            default_test_target = "src/test/java/AppTest.java"
        elif "typescript" in langs_low or "javascript" in langs_low:
            default_test_target = "tests/app.test.ts" if any(f.endswith(".ts") or f.endswith(".tsx") for f in indexed) else "tests/app.test.js"

        has_mutation_intent = any(
            w in req_lower
            for w in ["implement", "create", "add ", "build", "fix", "modify", "edit", "refactor", "write test", "integrate"]
        )

        # Analysis-only / Audit / Architecture Review -> independent parallel non-mutating tasks ONLY
        if (request_type or "").upper() == "ANALYSIS" or (
            not has_mutation_intent
            and any(w in req_lower for w in ["analyze", "analyse", "inspect", "audit", "explain", "overview", "summarize"])
        ):
            return [
                PlannedTask(
                    task_id="TASK-01",
                    title="Inspect repository structure and README",
                    description=f"List repository files and read README/manifests for: {user_request}.",
                    assigned_agent="Code Analyst",
                    task_type="ANALYSIS",
                    priority="HIGH",
                    target_files=(analysis_result.relevant_files or indexed)[:5],
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Verified file layout, stack manifests, and documentation overview.",
                    validation_criteria=["Zero source files modified"],
                ),
                PlannedTask(
                    task_id="TASK-02",
                    title="Inspect backend APIs and database models",
                    description="Discover API endpoints, schemas, database models, and relationships directly from source files.",
                    assigned_agent="Code Analyst",
                    task_type="ANALYSIS",
                    priority="HIGH",
                    target_files=(analysis_result.relevant_files or indexed)[:5],
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Catalog of discovered API routes, schemas, and data models.",
                    validation_criteria=["Uses inspect_api and inspect_database tools"],
                ),
                PlannedTask(
                    task_id="TASK-03",
                    title="Inspect dependencies, frontend components, and test suite",
                    description="Inspect internal/external dependencies, UI modules, security risks, and test files independently.",
                    assigned_agent="Risk Analyzer",
                    task_type="ANALYSIS",
                    priority="HIGH",
                    target_files=(analysis_result.relevant_files or indexed)[:4],
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Verified dependency graph, frontend/security findings, and test coverage inventory.",
                    validation_criteria=["Analysis completes independently without patch generation"],
                ),
            ]

        # Documentation tasks -> inspection + documentation output without forcing code patches
        if (request_type or "").upper() == "DOCUMENTATION" or any(w in req_lower for w in ["readme", "documentation", "document ", "api docs"]):
            doc_target = next((f for f in indexed if f.lower().startswith("readme")), "README.md")
            return [
                PlannedTask(
                    task_id="TASK-01",
                    title="Inspect modules for documentation",
                    description="Analyze entry points, endpoints, and configuration files to document.",
                    assigned_agent="Code Analyst",
                    task_type="ANALYSIS",
                    priority="HIGH",
                    target_files=(analysis_result.relevant_files or indexed)[:4],
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Verified project overview and module inventory.",
                    validation_criteria=["Modules and configuration confirmed from disk"],
                ),
                PlannedTask(
                    task_id="TASK-02",
                    title="Generate technical documentation",
                    description=f"Author clear technical documentation satisfying: {user_request}.",
                    assigned_agent="Documentation Agent",
                    task_type="DOCUMENTATION",
                    priority="HIGH",
                    target_files=[doc_target],
                    dependencies=["TASK-01"],
                    estimated_complexity="LOW",
                    expected_outcome=f"Documentation produced accurately reflecting the repository.",
                    validation_criteria=["Documentation matches actual files and scripts"],
                ),
            ]

        # Validation / Testing-only tasks
        if not has_mutation_intent and any(w in req_lower for w in ["run tests", "validate", "verify tests", "test suite"]):
            return [
                PlannedTask(
                    task_id="TASK-01",
                    title="Execute automated test suite",
                    description=f"Run existing test suite inside isolated sandbox for: {user_request}.",
                    assigned_agent="Testing Agent",
                    priority="HIGH",
                    target_files=[default_test_target],
                    dependencies=[],
                    estimated_complexity="LOW",
                    expected_outcome="Test results and quality gate decision recorded.",
                    validation_criteria=["QualityGate evaluates test evidence"],
                ),
            ]

        # Domain: Authentication / JWT (generic fallback when non-Python, Python layout when Python)
        if any(w in req_lower for w in ["jwt", "auth", "token", "login", "password"]):
            if not ("python" in langs_low or any(f.endswith(".py") for f in indexed)):
                main_target = next((f for f in indexed if f.endswith(("index.ts", "index.js", "server.js", "server.ts", "main.go"))), indexed[0] if indexed else "src/index.ts")
                return [
                    PlannedTask(
                        task_id="TASK-01",
                        title="Inspect existing authentication and entry modules",
                        description="Analyze entry points, routes, and configuration in the repository.",
                        assigned_agent="Code Analyst",
                        priority="HIGH",
                        target_files=(analysis_result.relevant_files or [main_target])[:3],
                        dependencies=[],
                        estimated_complexity="LOW",
                        expected_outcome="Verified authentication hooks and entry points.",
                        validation_criteria=["Entry modules mapped from workspace"],
                    ),
                    PlannedTask(
                        task_id="TASK-02",
                        title="Implement authentication middleware and routes",
                        description=f"Implement authentication requirements safely: {user_request}.",
                        assigned_agent="Developer Agent",
                        priority="HIGH",
                        target_files=(analysis_result.relevant_files or [main_target])[:2],
                        dependencies=["TASK-01"],
                        estimated_complexity="MEDIUM",
                        expected_outcome="Authentication endpoints and token validation implemented.",
                        validation_criteria=["Rejects unauthenticated/invalid requests cleanly"],
                    ),
                    PlannedTask(
                        task_id="TASK-03",
                        title="Execute automated test suite for authentication",
                        description="Run automated tests inside the isolated sandbox.",
                        assigned_agent="Testing Agent",
                        priority="HIGH",
                        target_files=[default_test_target],
                        dependencies=["TASK-02"],
                        estimated_complexity="LOW",
                        expected_outcome="Test suite executes cleanly and passes quality gate.",
                        validation_criteria=["QualityGate evaluates to PASSED"],
                    ),
                ]

            config_target = "app/core/config.py" if "app/core/config.py" in indexed else (
                next((f for f in indexed if f.endswith("config.py") or f.endswith("settings.py")), "app/core/config.py")
            )
            main_target = next((f for f in indexed if f in {"app/main.py", "main.py"} or f.endswith("/main.py")), "app/main.py")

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

