"""Universal Requirements Analyzer & Dynamic Architecture Planner for DevPilot AI.

Parses natural-language project requirements and optional technology stack
selections into structured technical specifications, clarification prompts (when
major architectural choices are missing), and ecosystem-appropriate project
architecture blueprints without hardcoding any domain.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class RequirementsProfile:
    """Structured technical breakdown parsed from user requirements."""

    raw_request: str
    category: str  # web_fullstack | backend_api | frontend_spa | microservice | cli_library
    complexity: str  # LOW | MEDIUM | HIGH
    frontend_stack: Optional[str] = None
    backend_stack: Optional[str] = None
    database: Optional[str] = None
    orm: Optional[str] = None
    auth_required: bool = False
    auth_mechanism: Optional[str] = None
    entities: List[str] = field(default_factory=list)
    api_features: List[str] = field(default_factory=list)
    testing_framework: str = "pytest"
    template_id: str = "python_fastapi"
    clarification_needed: bool = False
    clarification_questions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category,
            "complexity": self.complexity,
            "frontend_stack": self.frontend_stack,
            "backend_stack": self.backend_stack,
            "database": self.database,
            "orm": self.orm,
            "auth_required": self.auth_required,
            "auth_mechanism": self.auth_mechanism,
            "entities": list(self.entities),
            "api_features": list(self.api_features),
            "testing_framework": self.testing_framework,
            "template_id": self.template_id,
            "clarification_needed": self.clarification_needed,
            "clarification_questions": list(self.clarification_questions),
        }


_STACK_TEMPLATES_MAP: Dict[str, Dict[str, Optional[str]]] = {
    "react_typescript": {"frontend": "React + TypeScript", "backend": None, "test": "vitest"},
    "react_fastapi": {"frontend": "React + TypeScript", "backend": "FastAPI", "test": "pytest"},
    "python_fastapi": {"frontend": None, "backend": "FastAPI", "test": "pytest"},
    "python_django": {"frontend": "Django Templates", "backend": "Django", "test": "django"},
    "python_flask": {"frontend": "Jinja2", "backend": "Flask", "test": "pytest"},
    "node_express": {"frontend": None, "backend": "Node.js + Express", "test": "node_test"},
    "nextjs_app": {"frontend": "Next.js", "backend": "Next.js API", "test": "vitest"},
    "vue_vite": {"frontend": "Vue", "backend": None, "test": "vitest"},
    "angular_app": {"frontend": "Angular", "backend": None, "test": "jest"},
    "java_spring_boot": {"frontend": None, "backend": "Java + Spring Boot", "test": "maven"},
    "csharp_dotnet": {"frontend": None, "backend": "C# + .NET", "test": "dotnet_test"},
    "go_service": {"frontend": None, "backend": "Go", "test": "go_test"},
    "php_laravel": {"frontend": "Blade", "backend": "PHP + Laravel", "test": "phpunit"},
}

_STOP_NOUNS = {
    "app", "application", "project", "system", "platform", "service", "api", "rest",
    "backend", "frontend", "fullstack", "full", "stack", "database", "db", "auth",
    "authentication", "authorization", "jwt", "token", "login", "test", "tests",
    "unit", "integration", "testing", "suite", "config", "configuration", "setup",
    "build", "create", "make", "implement", "develop", "generate", "scaffold",
    "react", "typescript", "javascript", "python", "fastapi", "django", "flask",
    "node", "nodejs", "express", "nextjs", "next", "vue", "angular", "java",
    "spring", "springboot", "boot", "csharp", "dotnet", "golang", "go", "php",
    "laravel", "sqlite", "postgres", "postgresql", "mysql", "mongodb", "sqlalchemy",
    "prisma", "docker", "readme", "docs", "documentation", "crud", "endpoints",
    "models", "routes", "schemas", "feature", "module", "with", "using", "from",
    "that", "which", "this", "clean", "simple", "modern", "complete", "empty",
    "folder", "workspace", "directory", "new", "and", "the", "for",
}


class RequirementsAnalyzer:
    """Extracts architecture, technologies, entities, and ambiguities from natural-language specs."""

    @staticmethod
    def _detect_frontend(text: str, selected_stack: Optional[str]) -> Optional[str]:
        if selected_stack and selected_stack in _STACK_TEMPLATES_MAP:
            return _STACK_TEMPLATES_MAP[selected_stack]["frontend"]
        if re.search(r"\bnext\.?js\b", text):
            return "Next.js"
        if re.search(r"\bangular\b", text):
            return "Angular"
        if re.search(r"\bvue(\.js)?\b", text):
            return "Vue"
        if re.search(r"\breact\b", text):
            return "React + TypeScript" if ("typescript" in text or "tsx" in text or "vite" in text) else "React"
        return None

    @staticmethod
    def _detect_backend(text: str, selected_stack: Optional[str]) -> Optional[str]:
        if selected_stack and selected_stack in _STACK_TEMPLATES_MAP:
            return _STACK_TEMPLATES_MAP[selected_stack]["backend"]
        if "fastapi" in text:
            return "FastAPI"
        if "django" in text:
            return "Django"
        if "flask" in text:
            return "Flask"
        if any(k in text for k in ("spring boot", "spring-boot", "java ")):
            return "Java + Spring Boot"
        if any(k in text for k in ("express", "node.js", "nodejs")):
            return "Node.js + Express"
        if any(k in text for k in ("c#", ".net", "asp.net", "dotnet")):
            return "C# + .NET"
        if re.search(r"\b(go|golang)\b", text):
            return "Go"
        if any(k in text for k in ("laravel", "php")):
            return "PHP + Laravel"
        if "python" in text:
            return "FastAPI"
        if "typescript" in text or "javascript" in text:
            return "Node.js + Express" if any(w in text for w in ("api", "server", "backend", "rest")) else None
        return None

    @staticmethod
    def _detect_template_id(
        frontend: Optional[str],
        backend: Optional[str],
        text: str,
        selected_stack: Optional[str],
    ) -> str:
        if selected_stack and selected_stack in _STACK_TEMPLATES_MAP:
            return selected_stack
        if frontend and "React" in frontend and backend == "FastAPI":
            return "react_fastapi"
        if frontend == "Next.js":
            return "nextjs_app"
        if frontend == "Vue":
            return "vue_vite"
        if frontend == "Angular":
            return "angular_app"
        if backend == "Django":
            return "python_django"
        if backend == "Flask":
            return "python_flask"
        if backend == "Java + Spring Boot":
            return "java_spring_boot"
        if backend == "Node.js + Express":
            return "node_express"
        if backend == "C# + .NET":
            return "csharp_dotnet"
        if backend == "Go":
            return "go_service"
        if backend == "PHP + Laravel":
            return "php_laravel"
        if frontend and "React" in frontend:
            return "react_typescript"
        if backend == "FastAPI":
            return "python_fastapi"
        if any(w in text for w in ("ui", "web page", "dashboard", "spa")):
            return "react_typescript"
        return "python_fastapi"

    @staticmethod
    def _extract_entities(raw_request: str) -> List[str]:
        """Extract domain resource nouns generically without hardcoding any domain."""
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9_]{2,28}", raw_request)
        entities: List[str] = []
        seen = set()
        for tok in tokens:
            low = tok.lower()
            if low in _STOP_NOUNS:
                continue
            # Basic singularization for cleaner resource names
            singular = low[:-1] if low.endswith("s") and not low.endswith("ss") and len(low) > 4 else low
            if singular in _STOP_NOUNS:
                continue
            titled = singular.capitalize()
            if titled not in seen:
                seen.add(titled)
                entities.append(titled)
            if len(entities) >= 4:
                break
        return entities or ["Record"]

    def analyze(
        self,
        request_text: str,
        *,
        selected_stack: Optional[str] = None,
        constraints: Optional[List[str]] = None,
    ) -> RequirementsProfile:
        """Analyze user project requirements into a structured engineering profile."""
        combined = " ".join([request_text or ""] + list(constraints or []))
        low = combined.lower()
        sel_stack = (selected_stack or "").strip().lower()
        if sel_stack in {"", "auto", "none"}:
            sel_stack_opt = None
        else:
            sel_stack_opt = sel_stack

        frontend = self._detect_frontend(low, sel_stack_opt)
        backend = self._detect_backend(low, sel_stack_opt)
        template_id = self._detect_template_id(frontend, backend, low, sel_stack_opt)

        # Fill default database/ORM when backend or data storage mentioned
        database: Optional[str] = None
        orm: Optional[str] = None
        if "postgres" in low:
            database = "PostgreSQL"
        elif "mysql" in low:
            database = "MySQL"
        elif "mongo" in low:
            database = "MongoDB"
        elif any(k in low for k in ("sqlite", "database", "db", "sql", "crud", "persist", "model", "table")) or backend in {"FastAPI", "Django", "Java + Spring Boot"}:
            database = "SQLite"

        if "sqlalchemy" in low or backend in {"FastAPI", "Flask"} and database in {"SQLite", "PostgreSQL", "MySQL"}:
            orm = "SQLAlchemy"
        elif "prisma" in low:
            orm = "Prisma"
        elif backend == "Django":
            orm = "Django ORM"
        elif backend == "Java + Spring Boot" and database:
            orm = "Spring Data JPA"

        auth_required = any(
            k in low for k in ("auth", "jwt", "login", "signup", "password", "rbac", "oauth", "session", "permission")
        )
        auth_mechanism = (
            "JWT"
            if ("jwt" in low or "token" in low or auth_required)
            else ("Session" if "session" in low else None)
        )

        entities = self._extract_entities(request_text)

        api_features: List[str] = ["health_check"]
        if any(k in low for k in ("crud", "create", "list", "get", "update", "delete", "manage", "api", "rest")):
            api_features.append("crud_endpoints")
        if auth_required:
            api_features.append("authentication")
        if "search" in low or "filter" in low:
            api_features.append("search_filter")

        testing_framework = (
            _STACK_TEMPLATES_MAP.get(template_id, {}).get("test") or "pytest"
        )
        if "vitest" in low:
            testing_framework = "vitest"
        elif "jest" in low:
            testing_framework = "jest"
        elif "pytest" in low:
            testing_framework = "pytest"

        if frontend and backend and template_id not in {"python_django", "python_flask", "php_laravel"}:
            category = "web_fullstack"
        elif frontend and not backend:
            category = "frontend_spa"
        elif any(k in low for k in ("microservice", "service")):
            category = "microservice"
        elif any(k in low for k in ("cli", "library", "script")) and not backend:
            category = "cli_library"
        else:
            category = "backend_api"

        feature_signals = sum([bool(frontend), bool(backend), bool(database), bool(auth_required), len(entities) > 1])
        complexity = "HIGH" if feature_signals >= 4 else ("MEDIUM" if feature_signals >= 2 else "LOW")

        clarification_questions: List[str] = []
        has_explicit_stack = bool(sel_stack_opt) or any(
            k in low
            for k in (
                "react", "angular", "vue", "next", "python", "fastapi", "django",
                "flask", "node", "express", "java", "spring", "c#", ".net", "go", "golang", "php", "laravel",
                "typescript", "javascript",
            )
        )
        if not has_explicit_stack:
            clarification_questions.append(
                "Which technology stack should DevPilot use (e.g., React + FastAPI, Python + FastAPI, Node.js + Express, Java + Spring Boot, Go, .NET, or PHP + Laravel)?"
            )
        if database is None and any(k in low for k in ("store", "save", "data", "account", "user")):
            clarification_questions.append(
                "Should persistence use SQLite locally, PostgreSQL, or in-memory storage?"
            )

        return RequirementsProfile(
            raw_request=request_text,
            category=category,
            complexity=complexity,
            frontend_stack=frontend,
            backend_stack=backend,
            database=database,
            orm=orm,
            auth_required=auth_required,
            auth_mechanism=auth_mechanism if auth_required else None,
            entities=entities,
            api_features=api_features,
            testing_framework=testing_framework,
            template_id=template_id,
            clarification_needed=bool(clarification_questions),
            clarification_questions=clarification_questions,
        )

    @staticmethod
    def build_architecture_plan(profile: RequirementsProfile, file_map: Dict[str, str]) -> Dict[str, Any]:
        """Construct structured directories, file responsibilities, and module dependencies."""
        paths = sorted(file_map.keys())
        dirs = sorted({Path_part for p in paths if "/" in p for Path_part in [p.rsplit("/", 1)[0]]})
        file_responsibilities: Dict[str, str] = {}
        dependencies: List[Dict[str, str]] = []

        for p in paths:
            pl = p.lower()
            if pl.endswith("readme.md"):
                file_responsibilities[p] = "Project overview, architecture notes, and local setup instructions."
            elif pl.endswith((".gitignore", ".env.example")):
                file_responsibilities[p] = "Environment variable template and ignore rules."
            elif pl.endswith(("package.json", "requirements.txt", "pom.xml", "go.mod", "composer.json")) or pl.endswith(".csproj"):
                file_responsibilities[p] = "Dependency manifest and build/test configuration."
            elif "test" in pl or "spec" in pl:
                file_responsibilities[p] = f"Automated verification suite ({profile.testing_framework})."
            elif any(k in pl for k in ("model", "entity", "database", "db")):
                file_responsibilities[p] = "Persistence layer and domain entity schemas."
            elif any(k in pl for k in ("route", "controller", "api", "view")):
                file_responsibilities[p] = "HTTP/API request handlers and validation."
            elif any(k in pl for k in ("app.", "main.", "program.", "index.")):
                file_responsibilities[p] = "Application entrypoint and bootstrap wiring."
            else:
                file_responsibilities[p] = "Supporting application module or configuration."

        # Infer lightweight layered dependency edges
        entry = next((p for p in paths if "main." in p.lower() or "app." in p.lower() or "index." in p.lower()), None)
        test_f = next((p for p in paths if "test" in p.lower()), None)
        if entry and test_f:
            dependencies.append({"from": test_f, "to": entry, "type": "verifies"})

        return {
            "category": profile.category,
            "complexity": profile.complexity,
            "frontend_stack": profile.frontend_stack,
            "backend_stack": profile.backend_stack,
            "database": profile.database,
            "auth_required": profile.auth_required,
            "testing_framework": profile.testing_framework,
            "template_id": profile.template_id,
            "entities": list(profile.entities),
            "directories": dirs,
            "planned_files": paths,
            "file_responsibilities": file_responsibilities,
            "module_dependencies": dependencies,
        }
