"""Risk Analyzer Agent for DevPilot AI.

Identifies security, architectural, dependency, and breaking-change risks
prior to code generation and formulates concrete testing requirements and mitigations.
"""

import logging
from typing import Dict, List, Optional, Set

from app.schemas.code_intelligence_schema import DependencyGraphResponse
from app.schemas.planning_schema import (
    CodeAnalysisResult,
    RepositoryContext,
    RiskAssessment,
    RiskItem,
)

logger = logging.getLogger(__name__)


class RiskAnalyzer:
    """Evaluates proposed changes against the codebase graph to detect technical and security risks."""

    def analyze_risks(
        self,
        user_request: str,
        repo_context: RepositoryContext,
        analysis_result: CodeAnalysisResult,
        dependencies: DependencyGraphResponse,
    ) -> RiskAssessment:
        """Perform comprehensive risk assessment of the proposed task.

        Args:
            user_request: User feature or change prompt.
            repo_context: Repository summary metadata.
            analysis_result: Code Analyst findings.
            dependencies: Codebase dependency graph.

        Returns:
            RiskAssessment with categorized risk items, testing needs, and mitigations.
        """
        risks: List[RiskItem] = []
        req_lower = user_request.lower()
        risk_counter = 1

        # 1. Dependency / High Centrality Risks
        # Calculate in-degree (how many files depend on target file)
        in_degree: Dict[str, int] = {}
        for source, targets in dependencies.adjacency_list.items():
            for target in targets:
                in_degree[target] = in_degree.get(target, 0) + 1

        high_impact_files = [f for f in analysis_result.relevant_files if in_degree.get(f, 0) >= 2]
        if high_impact_files:
            risks.append(
                RiskItem(
                    risk_id=f"RISK-{risk_counter:02d}",
                    category="BREAKING_CHANGE",
                    description=(
                        f"Target files {high_impact_files} have multiple internal dependents. "
                        "Modifications to exported functions, classes, or settings may cause cascading regressions."
                    ),
                    severity="HIGH",
                    affected_files=high_impact_files,
                    suggested_mitigation=(
                        "Preserve existing function and method signatures. "
                        "Add backward-compatible default parameters and comprehensive regression tests."
                    ),
                )
            )
            risk_counter += 1

        # 2. Security & Authentication Risks
        if any(w in req_lower for w in ["jwt", "auth", "token", "password", "login", "secret", "permission"]):
            risks.append(
                RiskItem(
                    risk_id=f"RISK-{risk_counter:02d}",
                    category="SECURITY",
                    description=(
                        "Authentication and credential handling introduce potential security vulnerabilities, "
                        "including token leakage, insecure algorithms, or lack of token expiration."
                    ),
                    severity="HIGH",
                    affected_files=[f for f in analysis_result.relevant_files if "auth" in f or "config" in f],
                    suggested_mitigation=(
                        "Read secret keys exclusively from environment variables. "
                        "Use established cryptography libraries (e.g., PyJWT with HS256), "
                        "enforce short-lived access token expiry, and hash passwords using bcrypt/argon2."
                    ),
                )
            )
            risk_counter += 1

        # 3. Configuration & Secret Exposure Risks
        if any(w in req_lower for w in ["config", "env", "key", "secret", "auth", "database"]):
            risks.append(
                RiskItem(
                    risk_id=f"RISK-{risk_counter:02d}",
                    category="CONFIGURATION",
                    description=(
                        "New features require additional configuration keys. "
                        "Risk of hardcoding secrets in source files or committing raw .env files to version control."
                    ),
                    severity="MEDIUM",
                    affected_files=["backend/.env", "backend/.env.example", "app/core/config.py"],
                    suggested_mitigation=(
                        "Ensure .env remains in .gitignore. Update .env.example with placeholder keys only. "
                        "Load variables through Pydantic Settings with validation."
                    ),
                )
            )
            risk_counter += 1

        # 4. Database Schema & State Integrity Risks
        if any(w in req_lower for w in ["database", "db", "migration", "table", "schema", "model"]):
            risks.append(
                RiskItem(
                    risk_id=f"RISK-{risk_counter:02d}",
                    category="DATABASE",
                    description="Schema alterations or new database tables may lead to data loss or migration incompatibilities.",
                    severity="HIGH",
                    affected_files=[f for f in analysis_result.relevant_files if "model" in f or "db" in f],
                    suggested_mitigation="Use versioned database migrations (e.g. Alembic) and create backup snapshots prior to migration.",
                )
            )
            risk_counter += 1

        # 5. Baseline Code Health Risk
        if not risks:
            risks.append(
                RiskItem(
                    risk_id=f"RISK-{risk_counter:02d}",
                    category="DEPENDENCY",
                    description="Standard feature implementation risk associated with code modification and new dependency integration.",
                    severity="LOW",
                    affected_files=analysis_result.relevant_files[:2],
                    suggested_mitigation="Follow modular code patterns and write automated unit tests.",
                )
            )

        # Determine overall risk level
        severities = [r.severity for r in risks]
        if "CRITICAL" in severities:
            overall_level = "CRITICAL"
        elif "HIGH" in severities:
            overall_level = "HIGH"
        elif "MEDIUM" in severities:
            overall_level = "MEDIUM"
        else:
            overall_level = "LOW"

        # Testing requirements
        testing_reqs = [
            "Execute complete automated test suite to verify no regressions.",
            "Write dedicated unit tests for all newly added functions, classes, and routes.",
            "Test input boundary edge cases (empty strings, invalid formats, missing fields).",
        ]
        if any("SECURITY" == r.category for r in risks):
            testing_reqs.append("Verify authentication rejection on expired, malformed, or missing tokens (401 Unauthorized).")

        security_precautions = [
            "Never commit sensitive secrets or passwords to Git.",
            "Validate all incoming API payloads with strict Pydantic schemas.",
            "Mask sensitive credentials in application logs and API responses.",
        ]

        return RiskAssessment(
            overall_risk_level=overall_level,
            identified_risks=risks,
            testing_requirements=testing_reqs,
            security_precautions=security_precautions,
        )

