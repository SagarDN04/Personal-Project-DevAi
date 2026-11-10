"""Code Analyst Agent for DevPilot AI.

Examines Day 3 codebase indexes, AST symbols, and dependency graphs to identify
relevant source files, existing conventions, entry points, and potential modification targets.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Set

from app.schemas.code_intelligence_schema import (
    CodebaseIndexResponse,
    DependencyGraphResponse,
    SymbolResponse,
)
from app.schemas.planning_schema import CodeAnalysisResult, RepositoryContext
from app.services.llm_service import LLMService, get_llm_service

logger = logging.getLogger(__name__)


class CodeAnalystAgent:
    """Agent responsible for inspecting repository architecture, symbols, and dependencies."""

    def __init__(self, llm_service: Optional[LLMService] = None):
        self.llm_service = llm_service or get_llm_service()

    def analyze(
        self,
        user_request: str,
        repo_context: RepositoryContext,
        code_index: CodebaseIndexResponse,
        symbols: SymbolResponse,
        dependencies: DependencyGraphResponse,
    ) -> CodeAnalysisResult:
        """Analyze existing codebase in relation to the user development request.

        Args:
            user_request: User feature or change request.
            repo_context: Repository summary metadata.
            code_index: File-level index and AST details.
            symbols: Symbol catalog across the codebase.
            dependencies: Directed dependency graph.

        Returns:
            CodeAnalysisResult containing relevant files, symbols, and architectural insights.
        """
        # 1. Extract keywords from request
        tokens = set(re.findall(r"[a-zA-Z0-9_]+", user_request.lower()))
        stem_tokens = {t for t in tokens if len(t) > 2}

        # Domain keyword expansions
        if any(t in stem_tokens for t in ["jwt", "auth", "login", "token", "password", "user"]):
            stem_tokens.update(["auth", "user", "token", "security", "config", "routes", "main"])
        if any(t in stem_tokens for t in ["db", "database", "sql", "model", "schema"]):
            stem_tokens.update(["model", "database", "db", "session", "crud", "schema"])
        if any(t in stem_tokens for t in ["api", "endpoint", "route", "crud"]):
            stem_tokens.update(["api", "route", "main", "router", "endpoint"])

        # 2. Identify relevant existing files
        relevant_files: List[str] = []
        for file_info in code_index.files:
            p_lower = file_info.file_path.lower()
            if any(t in p_lower for t in stem_tokens):
                relevant_files.append(file_info.file_path)

        # Always include project entrypoints and config if found
        for ep in ["app/main.py", "main.py", "app/core/config.py", "src/main.tsx", "src/App.tsx"]:
            if ep in repo_context.indexed_files and ep not in relevant_files:
                relevant_files.append(ep)

        # Fallback if no specific match
        if not relevant_files and repo_context.indexed_files:
            relevant_files = repo_context.indexed_files[:4]

        # 3. Identify relevant existing symbols
        relevant_symbols: List[str] = []
        for sym in symbols.symbols:
            s_lower = sym.name.lower()
            if any(t in s_lower for t in stem_tokens) or sym.file_path in relevant_files:
                qualified = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
                if qualified not in relevant_symbols:
                    relevant_symbols.append(qualified)

        relevant_symbols = relevant_symbols[:12]

        # 4. Formulate architectural summary & potential changes
        existing_arch = self._synthesize_architecture_summary(repo_context, code_index, dependencies)
        potential_changes = self._infer_potential_changes(user_request, relevant_files, repo_context)
        technical_obs = self._generate_technical_observations(relevant_files, repo_context, dependencies)

        return CodeAnalysisResult(
            relevant_files=relevant_files[:8],
            relevant_symbols=relevant_symbols,
            existing_architecture=existing_arch,
            potential_changes=potential_changes,
            technical_observations=technical_obs,
        )

    def _synthesize_architecture_summary(
        self,
        repo_context: RepositoryContext,
        code_index: CodebaseIndexResponse,
        dependencies: DependencyGraphResponse,
    ) -> str:
        langs = ", ".join(repo_context.languages) or "Python"
        fworks = ", ".join(repo_context.frameworks) or "modular architecture"
        return (
            f"Codebase '{repo_context.repository_name}' is structured using {langs} "
            f"with {fworks}. It comprises {code_index.total_files_indexed} indexed source files, "
            f"{code_index.total_functions} functions, and {code_index.total_classes} classes, "
            f"with {dependencies.internal_dependencies_count} internal dependency relationships."
        )

    def _infer_potential_changes(
        self,
        user_request: str,
        relevant_files: List[str],
        repo_context: RepositoryContext,
    ) -> List[str]:
        req_lower = user_request.lower()
        changes: List[str] = []

        if "jwt" in req_lower or "auth" in req_lower:
            changes.append("Update environment configuration to declare JWT secret key, algorithm, and token expiry.")
            changes.append("Implement authentication service for password hashing and JWT token creation/verification.")
            changes.append("Define Pydantic schemas for login credentials, token payloads, and user profiles.")
            changes.append("Add authentication API router with login and token refresh endpoints.")
            changes.append("Register authentication router and dependency verification in application entry point.")
        elif "bug" in req_lower or "fix" in req_lower:
            changes.append("Reproduce error and isolate fault location in relevant source files.")
            changes.append("Apply defensive validation, type checks, or error handling to target functions.")
            changes.append("Author regression tests to verify the fix and prevent recurrences.")
        elif "api" in req_lower or "endpoint" in req_lower or "route" in req_lower:
            changes.append("Define request and response validation schemas.")
            changes.append("Implement service business logic.")
            changes.append("Expose new REST API endpoint routes.")
            changes.append("Register routes in main application router.")
        elif "database" in req_lower or "db" in req_lower or "model" in req_lower:
            changes.append("Define database models and schemas.")
            changes.append("Implement CRUD data access layer.")
            changes.append("Integrate session management and database connection.")
        else:
            changes.append(f"Modify relevant target files: {', '.join(relevant_files[:3])}.")
            changes.append("Implement required functionality following established codebase design patterns.")
            changes.append("Add unit and integration tests covering the new feature.")

        return changes

    def _generate_technical_observations(
        self,
        relevant_files: List[str],
        repo_context: RepositoryContext,
        dependencies: DependencyGraphResponse,
    ) -> List[str]:
        obs: List[str] = []
        if repo_context.high_centrality_files:
            obs.append(
                f"High-centrality files identified: {', '.join(repo_context.high_centrality_files[:3])}. "
                "Changes to these files may impact multiple dependent modules."
            )
        if dependencies.circular_dependencies:
            obs.append(
                f"Detected {len(dependencies.circular_dependencies)} existing circular dependency chains; "
                "avoid introducing new cross-module circular imports."
            )
        obs.append("Maintain existing type annotations, docstring conventions, and Pydantic validation patterns.")
        return obs

