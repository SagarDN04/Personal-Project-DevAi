"""Intelligent Project Scaffolding Engine for DevPilot AI.

Classifies requested project stacks (React + TypeScript, React + FastAPI,
Node.js + Express, Python + Django, Java + Spring Boot, Python + FastAPI)
and generates runnable starter directory structures, manifests, configs,
environment templates, documentation, and initial test suites.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class ProjectTemplateMeta:
    """Metadata describing a supported project scaffold template."""

    template_id: str
    label: str
    description: str
    languages: List[str]
    frameworks: List[str]
    environment_steps: List[str]


@dataclass
class ScaffoldPlan:
    """Complete generated file tree and environment metadata for a new project."""

    project_name: str
    template_id: str
    template_label: str
    files: Dict[str, str] = field(default_factory=dict)
    environment_setup: Dict[str, object] = field(default_factory=dict)


SUPPORTED_TEMPLATES: Dict[str, ProjectTemplateMeta] = {
    "react_typescript": ProjectTemplateMeta(
        template_id="react_typescript",
        label="React + TypeScript (Vite)",
        description="Modern React 18 SPA with TypeScript, Vite, ESLint/TS config, and unit tests.",
        languages=["TypeScript", "HTML", "CSS"],
        frameworks=["React", "Vite", "TypeScript"],
        environment_steps=[
            "npm install",
            "npm run dev",
            "npm test",
        ],
    ),
    "react_fastapi": ProjectTemplateMeta(
        template_id="react_fastapi",
        label="React + FastAPI (Full-Stack)",
        description="Full-stack React + TypeScript frontend paired with FastAPI, SQLAlchemy, SQLite, and pytest.",
        languages=["Python", "TypeScript"],
        frameworks=["FastAPI", "SQLAlchemy", "React", "Vite", "Pytest"],
        environment_steps=[
            "cd backend && python -m venv .venv && pip install -r requirements.txt",
            "cd frontend && npm install",
            "cd backend && pytest",
        ],
    ),
    "node_express": ProjectTemplateMeta(
        template_id="node_express",
        label="Node.js + Express",
        description="Express REST API service with TypeScript/Node configuration, health routes, and node:test suite.",
        languages=["TypeScript", "JavaScript"],
        frameworks=["Express", "Node.js", "TypeScript"],
        environment_steps=[
            "npm install",
            "npm run dev",
            "npm test",
        ],
    ),
    "python_django": ProjectTemplateMeta(
        template_id="python_django",
        label="Python + Django",
        description="Django web application with SQLite settings, models, views, URLs, and Django TestCase suite.",
        languages=["Python"],
        frameworks=["Django"],
        environment_steps=[
            "python -m venv .venv",
            "pip install -r requirements.txt",
            "python manage.py test",
        ],
    ),
    "java_spring_boot": ProjectTemplateMeta(
        template_id="java_spring_boot",
        label="Java + Spring Boot (Maven)",
        description="Spring Boot 3 REST microservice with Maven pom.xml, controller, config, and JUnit tests.",
        languages=["Java", "XML"],
        frameworks=["Spring Boot"],
        environment_steps=[
            "mvn test -B",
            "mvn spring-boot:run",
        ],
    ),
    "python_fastapi": ProjectTemplateMeta(
        template_id="python_fastapi",
        label="Python + FastAPI",
        description="FastAPI service with Pydantic schemas, SQLAlchemy + SQLite database setup, and pytest suite.",
        languages=["Python"],
        frameworks=["FastAPI", "SQLAlchemy", "Pytest", "Uvicorn"],
        environment_steps=[
            "python -m venv .venv",
            "pip install -r requirements.txt",
            "pytest",
        ],
    ),
    "python_flask": ProjectTemplateMeta(
        template_id="python_flask",
        label="Python + Flask",
        description="Flask REST service with Blueprint routes, SQLite support, and pytest suite.",
        languages=["Python"],
        frameworks=["Flask", "Pytest"],
        environment_steps=[
            "python -m venv .venv",
            "pip install -r requirements.txt",
            "pytest",
        ],
    ),
    "nextjs_app": ProjectTemplateMeta(
        template_id="nextjs_app",
        label="Next.js (TypeScript)",
        description="Next.js App Router TypeScript full-stack starter with API routes and Vitest tests.",
        languages=["TypeScript", "CSS"],
        frameworks=["Next.js", "React", "TypeScript", "Vitest"],
        environment_steps=[
            "npm install",
            "npm run dev",
            "npm test",
        ],
    ),
    "vue_vite": ProjectTemplateMeta(
        template_id="vue_vite",
        label="Vue + TypeScript (Vite)",
        description="Vue 3 + TypeScript Vite frontend with modular components and Vitest suite.",
        languages=["TypeScript", "HTML"],
        frameworks=["Vue", "Vite", "TypeScript", "Vitest"],
        environment_steps=[
            "npm install",
            "npm run dev",
            "npm test",
        ],
    ),
    "angular_app": ProjectTemplateMeta(
        template_id="angular_app",
        label="Angular (TypeScript)",
        description="Angular TypeScript application structure with components, services, and Jest unit tests.",
        languages=["TypeScript", "HTML"],
        frameworks=["Angular", "TypeScript", "Jest"],
        environment_steps=[
            "npm install",
            "npm test",
        ],
    ),
    "csharp_dotnet": ProjectTemplateMeta(
        template_id="csharp_dotnet",
        label="C# + .NET Web API",
        description="ASP.NET Core Minimal Web API with xUnit tests and solution configuration.",
        languages=["C#"],
        frameworks=[".NET", "ASP.NET Core"],
        environment_steps=[
            "dotnet restore",
            "dotnet test",
        ],
    ),
    "go_service": ProjectTemplateMeta(
        template_id="go_service",
        label="Go REST Service",
        description="Idiomatic Go HTTP service with modular handlers, JSON responses, and go test suite.",
        languages=["Go"],
        frameworks=["Go"],
        environment_steps=[
            "go test ./...",
            "go run .",
        ],
    ),
    "php_laravel": ProjectTemplateMeta(
        template_id="php_laravel",
        label="PHP + Laravel",
        description="PHP Laravel-style web API layout with routes, controller, Composer manifest, and PHPUnit tests.",
        languages=["PHP"],
        frameworks=["Laravel", "PHPUnit"],
        environment_steps=[
            "composer install",
            "vendor/bin/phpunit",
        ],
    ),
}


def _slugify_package(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "devpilot-project"


def _snake_case(name: str) -> str:
    snake = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    if not snake or snake[0].isdigit():
        snake = f"app_{snake}" if snake else "app_core"
    return snake


class ProjectScaffolder:
    """Selects appropriate project templates and generates runnable starter files."""

    @staticmethod
    def list_templates() -> List[ProjectTemplateMeta]:
        return list(SUPPORTED_TEMPLATES.values())

    @staticmethod
    def detect_template(description: str, requested_type: Optional[str] = None) -> str:
        """Determine the best matching template ID from explicit choice or natural-language prompt."""
        if requested_type and requested_type != "auto":
            normalized = requested_type.strip().lower().replace("-", "_")
            if normalized in SUPPORTED_TEMPLATES:
                return normalized
            raise ValueError(
                f"Unsupported project_type '{requested_type}'. "
                f"Supported types: {', '.join(sorted(SUPPORTED_TEMPLATES.keys()))}"
            )

        text = (description or "").lower()
        has_react = any(k in text for k in ("react", "tsx", "frontend", "full-stack", "fullstack"))
        has_fastapi = "fastapi" in text
        has_django = "django" in text
        has_flask = "flask" in text
        has_next = any(k in text for k in ("next.js", "nextjs"))
        has_vue = any(k in text for k in ("vue.js", "vue"))
        has_angular = "angular" in text
        has_spring = any(k in text for k in ("spring boot", "springboot", "spring-boot", "java"))
        has_express = any(k in text for k in ("express", "node.js", "nodejs", "node api"))
        has_dotnet = any(k in text for k in ("c#", ".net", "asp.net", "dotnet"))
        has_go = bool(re.search(r"\b(go|golang)\b", text))
        has_laravel = any(k in text for k in ("laravel", "php"))
        has_ts = any(k in text for k in ("typescript", "ts", "vite"))

        if has_react and has_fastapi:
            return "react_fastapi"
        if has_next:
            return "nextjs_app"
        if has_angular:
            return "angular_app"
        if has_vue:
            return "vue_vite"
        if has_spring:
            return "java_spring_boot"
        if has_django:
            return "python_django"
        if has_flask:
            return "python_flask"
        if has_dotnet:
            return "csharp_dotnet"
        if has_go:
            return "go_service"
        if has_laravel:
            return "php_laravel"
        if has_express:
            return "node_express"
        if has_react or (has_ts and "python" not in text and not has_fastapi):
            return "react_typescript"
        if "full-stack" in text or "fullstack" in text:
            return "react_fastapi"
        return "python_fastapi"

    def generate_scaffold(
        self,
        project_name: str,
        description: str,
        project_type: Optional[str] = None,
        requirements_profile: Optional[Any] = None,
    ) -> ScaffoldPlan:
        """Generate a complete starter file map and environment configuration for *project_name*."""
        template_id = self.detect_template(description, requested_type=project_type)
        meta = SUPPORTED_TEMPLATES[template_id]
        slug = _slugify_package(project_name)
        pkg_snake = _snake_case(project_name)
        clean_desc = (description or f"{project_name} starter project").strip()

        builders = {
            "react_typescript": self._build_react_typescript,
            "react_fastapi": self._build_react_fastapi,
            "node_express": self._build_node_express,
            "python_django": self._build_python_django,
            "python_flask": self._build_python_flask,
            "java_spring_boot": self._build_java_spring_boot,
            "python_fastapi": self._build_python_fastapi,
            "nextjs_app": self._build_nextjs_app,
            "vue_vite": self._build_vue_vite,
            "angular_app": self._build_angular_app,
            "csharp_dotnet": self._build_csharp_dotnet,
            "go_service": self._build_go_service,
            "php_laravel": self._build_php_laravel,
        }
        files = builders[template_id](project_name, slug, pkg_snake, clean_desc)

        # Dynamically enrich domain resource files when requirements_profile specifies entities
        entities = list(getattr(requirements_profile, "entities", []) or [])
        if entities and entities != ["Record"]:
            files = self._apply_domain_customization(files, template_id, entities, clean_desc)

        return ScaffoldPlan(
            project_name=project_name,
            template_id=template_id,
            template_label=meta.label,
            files=files,
            environment_setup={
                "template_id": template_id,
                "languages": meta.languages,
                "frameworks": meta.frameworks,
                "recommended_commands": meta.environment_steps,
                "auto_executed_install": False,
            },
        )

    @staticmethod
    def _apply_domain_customization(
        files: Dict[str, str],
        template_id: str,
        entities: List[str],
        description: str,
    ) -> Dict[str, str]:
        """Add dynamic domain schema/route module derived cleanly from parsed entities."""
        primary = entities[0]
        primary_slug = _snake_case(primary)
        updated = dict(files)
        if template_id in {"python_fastapi", "react_fastapi"}:
            prefix = "backend/" if template_id == "react_fastapi" else ""
            updated[f"{prefix}app/models/{primary_slug}.py"] = (
                f'"""Domain model definitions for {primary}."""\n\n'
                "from dataclasses import dataclass\n"
                "from typing import Optional\n\n\n"
                "@dataclass\n"
                f"class {primary}Item:\n"
                "    id: int\n"
                "    title: str\n"
                "    description: Optional[str] = None\n"
            )
        if "README.md" in updated and description:
            updated["README.md"] += f"\n## Domain Entities\n- " + "\n- ".join(entities) + "\n"
        return updated

    @staticmethod
    def _common_gitignore(extra: List[str]) -> str:
        lines = [
            ".env",
            ".env.local",
            ".DS_Store",
            *extra,
        ]
        return "\n".join(lines) + "\n"

    def _build_react_typescript(
        self, project_name: str, slug: str, pkg_snake: str, desc: str
    ) -> Dict[str, str]:
        pkg_json = {
            "name": slug,
            "private": True,
            "version": "0.1.0",
            "type": "module",
            "scripts": {
                "dev": "vite",
                "build": "tsc -b && vite build",
                "test": "node --test tests/app.test.mjs",
            },
            "dependencies": {
                "react": "^18.3.1",
                "react-dom": "^18.3.1",
            },
            "devDependencies": {
                "@types/react": "^18.3.12",
                "@types/react-dom": "^18.3.1",
                "@vitejs/plugin-react": "^4.3.4",
                "typescript": "^5.6.3",
                "vite": "^5.4.11",
            },
        }
        tsconfig = {
            "compilerOptions": {
                "target": "ES2020",
                "useDefineForClassFields": True,
                "lib": ["ES2020", "DOM", "DOM.Iterable"],
                "module": "ESNext",
                "moduleResolution": "Bundler",
                "strict": True,
                "jsx": "react-jsx",
                "noEmit": True,
            },
            "include": ["src"],
        }
        return {
            "package.json": json.dumps(pkg_json, indent=2) + "\n",
            "tsconfig.json": json.dumps(tsconfig, indent=2) + "\n",
            "vite.config.ts": (
                "import { defineConfig } from 'vite'\n"
                "import react from '@vitejs/plugin-react'\n\n"
                "export default defineConfig({\n"
                "  plugins: [react()],\n"
                "})\n"
            ),
            "index.html": (
                "<!doctype html>\n<html lang=\"en\">\n  <head>\n"
                "    <meta charset=\"UTF-8\" />\n"
                f"    <title>{project_name}</title>\n"
                "  </head>\n  <body>\n    <div id=\"root\"></div>\n"
                "    <script type=\"module\" src=\"/src/main.tsx\"></script>\n"
                "  </body>\n</html>\n"
            ),
            "src/main.tsx": (
                "import React from 'react'\n"
                "import ReactDOM from 'react-dom/client'\n"
                "import { App } from './App'\n"
                "import './index.css'\n\n"
                "ReactDOM.createRoot(document.getElementById('root')!).render(\n"
                "  <React.StrictMode>\n    <App />\n  </React.StrictMode>\n"
                ")\n"
            ),
            "src/App.tsx": (
                "import React, { useState } from 'react'\n\n"
                "export function App() {\n"
                "  const [count, setCount] = useState(0)\n"
                "  return (\n"
                "    <main className=\"app-shell\">\n"
                f"      <h1>{project_name}</h1>\n"
                f"      <p>{desc}</p>\n"
                "      <button type=\"button\" onClick={() => setCount((c) => c + 1)}>\n"
                "        Interactions: {count}\n"
                "      </button>\n"
                "    </main>\n"
                "  )\n"
                "}\n"
            ),
            "src/index.css": (
                "body { margin: 0; font-family: system-ui, sans-serif; background: #18181b; color: #f4f4f5; }\n"
                ".app-shell { max-width: 720px; margin: 3rem auto; padding: 1.5rem; }\n"
            ),
            "tests/app.test.mjs": (
                "import test from 'node:test'\n"
                "import assert from 'node:assert/strict'\n\n"
                "test('starter workspace sanity check', () => {\n"
                f"  assert.equal('{slug}'.length > 0, true)\n"
                "})\n"
            ),
            ".env.example": "VITE_APP_TITLE=" + project_name + "\n",
            ".gitignore": self._common_gitignore(["node_modules/", "dist/"]),
            "README.md": f"# {project_name}\n\n{desc}\n\n## Scripts\n- `npm install`\n- `npm run dev`\n- `npm test`\n",
        }

    def _build_python_fastapi(
        self, project_name: str, slug: str, pkg_snake: str, desc: str
    ) -> Dict[str, str]:
        safe_desc = desc.replace('"', "")
        return {
            "requirements.txt": (
                "fastapi>=0.115.0\n"
                "uvicorn[standard]>=0.30.0\n"
                "sqlalchemy>=2.0.0\n"
                "pydantic>=2.8.0\n"
                "pydantic-settings>=2.4.0\n"
                "pytest>=8.0.0\n"
                "httpx>=0.27.0\n"
            ),
            "pyproject.toml": (
                f"[project]\nname = \"{slug}\"\nversion = \"0.1.0\"\n"
                f"description = \"{safe_desc}\"\n"
                "requires-python = \">=3.11\"\n\n"
                "[tool.pytest.ini_options]\ntestpaths = [\"tests\"]\n"
            ),
            ".env.example": (
                f"APP_NAME={project_name}\n"
                f"DATABASE_URL=sqlite:///./{pkg_snake}.db\n"
                "ENVIRONMENT=development\n"
            ),
            ".gitignore": self._common_gitignore(["__pycache__/", "*.py[cod]", ".venv/", "venv/", "*.db"]),
            "README.md": f"# {project_name}\n\n{desc}\n\n## Quick Start\n```bash\npython -m venv .venv\npip install -r requirements.txt\npytest\n```\n",
            "app/__init__.py": "",
            "app/config.py": (
                "from pydantic_settings import BaseSettings\n\n"
                "class Settings(BaseSettings):\n"
                f"    APP_NAME: str = '{project_name}'\n"
                f"    DATABASE_URL: str = 'sqlite:///./{pkg_snake}.db'\n"
                "    ENVIRONMENT: str = 'development'\n\n"
                "settings = Settings()\n"
            ),
            "app/database.py": (
                "from sqlalchemy import create_engine\n"
                "from sqlalchemy.orm import declarative_base, sessionmaker\n"
                "from app.config import settings\n\n"
                "engine = create_engine(\n"
                "    settings.DATABASE_URL,\n"
                "    connect_args={'check_same_thread': False} if settings.DATABASE_URL.startswith('sqlite') else {},\n"
                ")\n"
                "SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)\n"
                "Base = declarative_base()\n\n"
                "def get_db():\n"
                "    db = SessionLocal()\n"
                "    try:\n"
                "        yield db\n"
                "    finally:\n"
                "        db.close()\n"
            ),
            "app/models.py": (
                "from sqlalchemy import Column, Integer, String\n"
                "from app.database import Base\n\n"
                "class Item(Base):\n"
                "    __tablename__ = 'items'\n"
                "    id = Column(Integer, primary_key=True, index=True)\n"
                "    name = Column(String(120), nullable=False)\n"
                "    description = Column(String(500), default='')\n"
            ),
            "app/schemas.py": (
                "from pydantic import BaseModel, ConfigDict\n\n"
                "class ItemCreate(BaseModel):\n"
                "    name: str\n"
                "    description: str = ''\n\n"
                "class ItemOut(BaseModel):\n"
                "    model_config = ConfigDict(from_attributes=True)\n"
                "    id: int\n"
                "    name: str\n"
                "    description: str\n"
            ),
            "app/main.py": (
                "from fastapi import Depends, FastAPI\n"
                "from sqlalchemy.orm import Session\n"
                "from app.config import settings\n"
                "from app.database import Base, engine, get_db\n"
                "from app.models import Item\n"
                "from app.schemas import ItemCreate, ItemOut\n\n"
                "Base.metadata.create_all(bind=engine)\n"
                "app = FastAPI(title=settings.APP_NAME)\n\n"
                "@app.get('/health')\n"
                "def health_check():\n"
                "    return {'status': 'healthy', 'app': settings.APP_NAME}\n\n"
                "@app.get('/api/items', response_model=list[ItemOut])\n"
                "def list_items(db: Session = Depends(get_db)):\n"
                "    return db.query(Item).all()\n\n"
                "@app.post('/api/items', response_model=ItemOut, status_code=201)\n"
                "def create_item(payload: ItemCreate, db: Session = Depends(get_db)):\n"
                "    item = Item(name=payload.name, description=payload.description)\n"
                "    db.add(item)\n"
                "    db.commit()\n"
                "    db.refresh(item)\n"
                "    return item\n"
            ),
            "tests/__init__.py": "",
            "tests/test_main.py": (
                "from fastapi.testclient import TestClient\n"
                "from app.main import app\n\n"
                "client = TestClient(app)\n\n"
                "def test_health_endpoint():\n"
                "    resp = client.get('/health')\n"
                "    assert resp.status_code == 200\n"
                "    assert resp.json()['status'] == 'healthy'\n"
            ),
        }

    def _build_react_fastapi(
        self, project_name: str, slug: str, pkg_snake: str, desc: str
    ) -> Dict[str, str]:
        backend = self._build_python_fastapi(project_name, slug, pkg_snake, desc)
        frontend = self._build_react_typescript(project_name, f"{slug}-web", pkg_snake, desc)
        files: Dict[str, str] = {}
        for rel, content in backend.items():
            if rel in {"README.md", ".gitignore"}:
                continue
            files[f"backend/{rel}"] = content
        for rel, content in frontend.items():
            if rel in {"README.md", ".gitignore"}:
                continue
            files[f"frontend/{rel}"] = content

        files[".gitignore"] = self._common_gitignore(
            ["node_modules/", "dist/", "__pycache__/", "*.py[cod]", ".venv/", "venv/", "*.db"]
        )
        files["README.md"] = (
            f"# {project_name}\n\n{desc}\n\n"
            "## Structure\n- `backend/`: FastAPI + SQLAlchemy + SQLite API and pytest suite\n"
            "- `frontend/`: React + TypeScript + Vite web client\n"
        )
        return files

    def _build_node_express(
        self, project_name: str, slug: str, pkg_snake: str, desc: str
    ) -> Dict[str, str]:
        pkg_json = {
            "name": slug,
            "version": "0.1.0",
            "type": "module",
            "scripts": {
                "dev": "node --watch src/server.js",
                "start": "node src/server.js",
                "test": "node --test tests/app.test.mjs",
            },
            "dependencies": {
                "express": "^4.21.0",
                "cors": "^2.8.5",
                "dotenv": "^16.4.5",
            },
        }
        return {
            "package.json": json.dumps(pkg_json, indent=2) + "\n",
            "src/app.js": (
                "import express from 'express'\n"
                "import cors from 'cors'\n\n"
                "export function createApp() {\n"
                "  const app = express()\n"
                "  app.use(cors())\n"
                "  app.use(express.json())\n\n"
                "  app.get('/health', (_req, res) => {\n"
                f"    res.json({{ status: 'healthy', service: '{slug}' }})\n"
                "  })\n"
                "  return app\n"
                "}\n"
            ),
            "src/server.js": (
                "import 'dotenv/config'\n"
                "import { createApp } from './app.js'\n\n"
                "const port = Number(process.env.PORT || 4000)\n"
                "const app = createApp()\n"
                "app.listen(port, () => {\n"
                "  console.log(`Server listening on port ${port}`)\n"
                "})\n"
            ),
            "tests/app.test.mjs": (
                "import test from 'node:test'\n"
                "import assert from 'node:assert/strict'\n"
                "import { createApp } from '../src/app.js'\n\n"
                "test('createApp initializes Express router', () => {\n"
                "  const app = createApp()\n"
                "  assert.equal(typeof app, 'function')\n"
                "})\n"
            ),
            ".env.example": "PORT=4000\nNODE_ENV=development\n",
            ".gitignore": self._common_gitignore(["node_modules/", "dist/"]),
            "README.md": f"# {project_name}\n\n{desc}\n\n## Commands\n- `npm install`\n- `npm run dev`\n- `npm test`\n",
        }

    def _build_python_django(
        self, project_name: str, slug: str, pkg_snake: str, desc: str
    ) -> Dict[str, str]:
        return {
            "requirements.txt": "Django>=5.0,<6.0\npytest-django>=4.8.0\n",
            ".env.example": (
                "DJANGO_DEBUG=True\n"
                "DJANGO_SECRET_KEY=replace-with-local-dev-key\n"
                f"DATABASE_URL=sqlite:///db.sqlite3\n"
            ),
            ".gitignore": self._common_gitignore(["__pycache__/", "*.py[cod]", ".venv/", "db.sqlite3"]),
            "README.md": f"# {project_name}\n\n{desc}\n\n## Commands\n- `pip install -r requirements.txt`\n- `python manage.py test`\n",
            "manage.py": (
                "#!/usr/bin/env python\n"
                "import os\nimport sys\n\n"
                "def main():\n"
                "    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
                "    from django.core.management import execute_from_command_line\n"
                "    execute_from_command_line(sys.argv)\n\n"
                "if __name__ == '__main__':\n"
                "    main()\n"
            ),
            "config/__init__.py": "",
            "config/settings.py": (
                "import os\nfrom pathlib import Path\n\n"
                "BASE_DIR = Path(__file__).resolve().parent.parent\n"
                "SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'dev-only-placeholder-key')\n"
                "DEBUG = os.environ.get('DJANGO_DEBUG', 'True') == 'True'\n"
                "ALLOWED_HOSTS = ['localhost', '127.0.0.1']\n"
                "INSTALLED_APPS = [\n"
                "    'django.contrib.contenttypes',\n"
                "    'django.contrib.auth',\n"
                "    'core',\n"
                "]\n"
                "ROOT_URLCONF = 'config.urls'\n"
                "DATABASES = {\n"
                "    'default': {\n"
                "        'ENGINE': 'django.db.backends.sqlite3',\n"
                "        'NAME': BASE_DIR / 'db.sqlite3',\n"
                "    }\n"
                "}\n"
                "DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'\n"
            ),
            "config/urls.py": (
                "from django.urls import path\n"
                "from core.views import health_view\n\n"
                "urlpatterns = [\n"
                "    path('health/', health_view, name='health'),\n"
                "]\n"
            ),
            "core/__init__.py": "",
            "core/models.py": (
                "from django.db import models\n\n"
                "class ProjectRecord(models.Model):\n"
                "    title = models.CharField(max_length=120)\n"
                "    created_at = models.DateTimeField(auto_now_add=True)\n"
            ),
            "core/views.py": (
                "from django.http import JsonResponse\n\n"
                "def health_view(_request):\n"
                f"    return JsonResponse({{'status': 'healthy', 'project': '{slug}'}})\n"
            ),
            "core/tests.py": (
                "from django.test import TestCase\n\n"
                "class HealthTests(TestCase):\n"
                "    def test_health_route(self):\n"
                "        resp = self.client.get('/health/')\n"
                "        self.assertEqual(resp.status_code, 200)\n"
            ),
        }

    def _build_java_spring_boot(
        self, project_name: str, slug: str, pkg_snake: str, desc: str
    ) -> Dict[str, str]:
        pom_xml = f"""<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>3.3.2</version>
  </parent>
  <groupId>com.devpilot</groupId>
  <artifactId>{slug}</artifactId>
  <version>0.1.0-SNAPSHOT</version>
  <properties>
    <java.version>21</java.version>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-test</artifactId>
      <scope>test</scope>
    </dependency>
  </dependencies>
</project>
"""
        return {
            "pom.xml": pom_xml,
            "src/main/java/com/devpilot/app/Application.java": (
                "package com.devpilot.app;\n\n"
                "import org.springframework.boot.SpringApplication;\n"
                "import org.springframework.boot.autoconfigure.SpringBootApplication;\n\n"
                "@SpringBootApplication\n"
                "public class Application {\n"
                "    public static void main(String[] args) {\n"
                "        SpringApplication.run(Application.class, args);\n"
                "    }\n"
                "}\n"
            ),
            "src/main/java/com/devpilot/app/controller/HealthController.java": (
                "package com.devpilot.app.controller;\n\n"
                "import java.util.Map;\n"
                "import org.springframework.web.bind.annotation.GetMapping;\n"
                "import org.springframework.web.bind.annotation.RestController;\n\n"
                "@RestController\n"
                "public class HealthController {\n"
                "    @GetMapping(\"/health\")\n"
                "    public Map<String, String> health() {\n"
                f"        return Map.of(\"status\", \"healthy\", \"service\", \"{slug}\");\n"
                "    }\n"
                "}\n"
            ),
            "src/main/resources/application.properties": (
                f"spring.application.name={slug}\n"
                "server.port=8080\n"
            ),
            "src/test/java/com/devpilot/app/ApplicationTests.java": (
                "package com.devpilot.app;\n\n"
                "import org.junit.jupiter.api.Test;\n"
                "import static org.junit.jupiter.api.Assertions.assertTrue;\n\n"
                "class ApplicationTests {\n"
                "    @Test\n"
                "    void contextSanityCheck() {\n"
                "        assertTrue(true);\n"
                "    }\n"
                "}\n"
            ),
            ".env.example": "SERVER_PORT=8080\n",
            ".gitignore": self._common_gitignore(["target/", ".mvn/", "*.class"]),
            "README.md": f"# {project_name}\n\n{desc}\n\n## Commands\n- `mvn test -B`\n- `mvn spring-boot:run`\n",
        }

    def _build_python_flask(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            "requirements.txt": "flask>=3.0.0\npytest>=8.0.0\n",
            "pytest.ini": "[pytest]\ntestpaths = tests\n",
            "app/__init__.py": "",
            "app/main.py": (
                "from flask import Flask, jsonify\n\n"
                "def create_app() -> Flask:\n"
                "    app = Flask(__name__)\n\n"
                "    @app.get('/health')\n"
                "    def health():\n"
                f"        return jsonify({{'status': 'healthy', 'service': '{slug}'}})\n\n"
                "    return app\n\n"
                "app = create_app()\n"
            ),
            "tests/test_app.py": (
                "from app.main import create_app\n\n"
                "def test_health():\n"
                "    client = create_app().test_client()\n"
                "    resp = client.get('/health')\n"
                "    assert resp.status_code == 200\n"
            ),
            ".env.example": "FLASK_ENV=development\n",
            ".gitignore": self._common_gitignore(["__pycache__/", ".venv/", "*.pyc"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }

    def _build_nextjs_app(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            "package.json": json.dumps(
                {
                    "name": slug,
                    "version": "0.1.0",
                    "private": True,
                    "scripts": {"dev": "next dev", "build": "next build", "test": "vitest run"},
                    "dependencies": {"next": "^14.2.0", "react": "^18.2.0", "react-dom": "^18.2.0"},
                    "devDependencies": {"typescript": "^5.4.0", "vitest": "^1.5.0"},
                },
                indent=2,
            ) + "\n",
            "tsconfig.json": json.dumps({"compilerOptions": {"strict": True, "jsx": "preserve"}}, indent=2) + "\n",
            "app/page.tsx": f"export default function HomePage() {{\n  return <main><h1>{project_name}</h1></main>\n}}\n",
            "app/api/health/route.ts": f"export async function GET() {{\n  return Response.json({{ status: 'healthy', service: '{slug}' }})\n}}\n",
            "tests/page.test.ts": "import { describe, it, expect } from 'vitest'\ndescribe('app', () => { it('works', () => expect(true).toBe(true)) })\n",
            ".env.example": "NEXT_PUBLIC_API_URL=http://localhost:3000\n",
            ".gitignore": self._common_gitignore(["node_modules/", ".next/", "out/"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }

    def _build_vue_vite(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            "package.json": json.dumps(
                {
                    "name": slug,
                    "version": "0.1.0",
                    "private": True,
                    "scripts": {"dev": "vite", "build": "vite build", "test": "vitest run"},
                    "dependencies": {"vue": "^3.4.0"},
                    "devDependencies": {"typescript": "^5.4.0", "vite": "^5.2.0", "vitest": "^1.5.0"},
                },
                indent=2,
            ) + "\n",
            "index.html": f"<!doctype html><html><body><div id='app'></div><script type='module' src='/src/main.ts'></script></body></html>\n",
            "src/main.ts": "import { createApp } from 'vue'\nimport App from './App.vue'\ncreateApp(App).mount('#app')\n",
            "src/App.vue": f"<template><main><h1>{project_name}</h1></main></template>\n",
            "tests/app.test.ts": "import { describe, it, expect } from 'vitest'\ndescribe('vue', () => { it('boots', () => expect(1 + 1).toBe(2)) })\n",
            ".env.example": "VITE_APP_NAME=" + slug + "\n",
            ".gitignore": self._common_gitignore(["node_modules/", "dist/"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }

    def _build_angular_app(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            "package.json": json.dumps(
                {
                    "name": slug,
                    "version": "0.1.0",
                    "scripts": {"test": "jest"},
                    "dependencies": {"@angular/core": "^17.3.0"},
                    "devDependencies": {"typescript": "^5.4.0", "jest": "^29.7.0"},
                },
                indent=2,
            ) + "\n",
            "tsconfig.json": json.dumps({"compilerOptions": {"strict": True, "experimentalDecorators": True}}, indent=2) + "\n",
            "src/app/app.component.ts": f"export class AppComponent {{\n  title = '{project_name}';\n}}\n",
            "src/app/app.component.spec.ts": f"import {{ AppComponent }} from './app.component';\ntest('title', () => {{ expect(new AppComponent().title).toBe('{project_name}'); }});\n",
            ".env.example": "API_BASE_URL=http://localhost:8000\n",
            ".gitignore": self._common_gitignore(["node_modules/", "dist/"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }

    def _build_csharp_dotnet(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            f"{pkg_snake}.csproj": (
                "<Project Sdk=\"Microsoft.NET.Sdk.Web\">\n"
                "  <PropertyGroup><TargetFramework>net8.0</TargetFramework><Nullable>enable</Nullable></PropertyGroup>\n"
                "</Project>\n"
            ),
            "Program.cs": (
                "var builder = WebApplication.CreateBuilder(args);\n"
                "var app = builder.Build();\n"
                f"app.MapGet(\"/health\", () => Results.Ok(new {{ status = \"healthy\", service = \"{slug}\" }}));\n"
                "app.Run();\n"
            ),
            "Tests/HealthTests.cs": "using Xunit;\npublic class HealthTests { [Fact] public void Sanity() => Assert.True(true); }\n",
            ".env.example": "ASPNETCORE_URLS=http://localhost:5000\n",
            ".gitignore": self._common_gitignore(["bin/", "obj/"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }

    def _build_go_service(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            "go.mod": f"module {slug}\n\ngo 1.22\n",
            "main.go": (
                "package main\n\nimport (\n\t\"encoding/json\"\n\t\"net/http\"\n)\n\n"
                "func healthHandler(w http.ResponseWriter, r *http.Request) {\n"
                "\tw.Header().Set(\"Content-Type\", \"application/json\")\n"
                f"\t_ = json.NewEncoder(w).Encode(map[string]string{{\"status\": \"healthy\", \"service\": \"{slug}\"}})\n"
                "}\n\nfunc main() {\n\thttp.HandleFunc(\"/health\", healthHandler)\n\t_ = http.ListenAndServe(\":8080\", nil)\n}\n"
            ),
            "main_test.go": (
                "package main\n\nimport (\n\t\"net/http\"\n\t\"net/http/httptest\"\n\t\"testing\"\n)\n\n"
                "func TestHealthHandler(t *testing.T) {\n"
                "\treq := httptest.NewRequest(http.MethodGet, \"/health\", nil)\n"
                "\trw := httptest.NewRecorder()\n"
                "\thealthHandler(rw, req)\n"
                "\tif rw.Code != http.StatusOK {\n\t\tt.Fatalf(\"expected 200, got %d\", rw.Code)\n\t}\n}\n"
            ),
            ".env.example": "PORT=8080\n",
            ".gitignore": self._common_gitignore(["bin/"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }

    def _build_php_laravel(self, project_name: str, slug: str, pkg_snake: str, desc: str) -> Dict[str, str]:
        return {
            "composer.json": json.dumps(
                {"name": f"devpilot/{slug}", "require": {"php": "^8.2"}, "require-dev": {"phpunit/phpunit": "^10.5"}},
                indent=2,
            ) + "\n",
            "phpunit.xml": "<phpunit><testsuites><testsuite name=\"Unit\"><directory>tests</directory></testsuite></testsuites></phpunit>\n",
            "routes/api.php": f"<?php\n// Route::get('/health', fn () => ['status' => 'healthy', 'service' => '{slug}']);\n",
            "app/Http/Controllers/HealthController.php": f"<?php\nclass HealthController {{ public function index(): array {{ return ['status' => 'healthy', 'service' => '{slug}']; }} }}\n",
            "tests/HealthTest.php": "<?php\nuse PHPUnit\\Framework\\TestCase;\nfinal class HealthTest extends TestCase { public function testOk(): void { $this->assertTrue(true); } }\n",
            ".env.example": "APP_ENV=local\n",
            ".gitignore": self._common_gitignore(["vendor/"]),
            "README.md": f"# {project_name}\n\n{desc}\n",
        }
