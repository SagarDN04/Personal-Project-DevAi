"""Tests for autonomous project workspace initialization, scaffolding, and AST integration."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.agents.workspace_agent import WorkspaceAgent
from app.core.config import Settings, get_settings
from app.main import app
from app.services.llm_service import LLMService, get_llm_service
from app.services.repository_service import RepositorySecurityError
from app.services.workspace_manager import WorkspaceManager


def test_list_project_templates(client: TestClient):
    """GET /api/repository/templates exposes all supported project stacks."""
    resp = client.get("/api/repository/templates")
    assert resp.status_code == 200
    template_ids = {t["template_id"] for t in resp.json()}
    assert {
        "react_typescript",
        "react_fastapi",
        "node_express",
        "python_django",
        "java_spring_boot",
        "python_fastapi",
    } <= template_ids


@pytest.mark.parametrize(
    "project_name,description,requested_type,expected_type,expected_files",
    [
        (
            "react-dashboard",
            "Create a React and TypeScript analytics dashboard",
            "auto",
            "react_typescript",
            ["package.json", "tsconfig.json", "vite.config.ts", "src/App.tsx", "tests/app.test.mjs", ".env.example", ".gitignore", "README.md"],
        ),
        (
            "student-fullstack",
            "Build a React + FastAPI Student Management System with SQLite",
            "auto",
            "react_fastapi",
            ["backend/requirements.txt", "backend/app/main.py", "backend/app/models.py", "backend/tests/test_main.py", "frontend/package.json", "frontend/src/App.tsx", ".gitignore", "README.md"],
        ),
        (
            "express-orders",
            "Create a Node.js Express REST API for order tracking",
            "auto",
            "node_express",
            ["package.json", "src/app.js", "src/server.js", "tests/app.test.mjs", ".env.example", ".gitignore"],
        ),
        (
            "django-cms",
            "Create a Python Django content portal",
            "auto",
            "python_django",
            ["requirements.txt", "manage.py", "config/settings.py", "config/urls.py", "core/models.py", "core/tests.py", ".env.example"],
        ),
        (
            "spring-billing",
            "Create a Java Spring Boot billing microservice",
            "auto",
            "java_spring_boot",
            ["pom.xml", "src/main/java/com/devpilot/app/Application.java", "src/main/java/com/devpilot/app/controller/HealthController.java", "src/test/java/com/devpilot/app/ApplicationTests.java"],
        ),
        (
            "fastapi-inventory",
            "Create a Python FastAPI inventory service",
            "python_fastapi",
            "python_fastapi",
            ["requirements.txt", "pyproject.toml", "app/main.py", "app/database.py", "app/models.py", "tests/test_main.py", ".env.example"],
        ),
    ],
)
def test_create_project_templates_register_and_index(
    tmp_path: Path,
    mock_llm_service: MagicMock,
    project_name: str,
    description: str,
    requested_type: str,
    expected_type: str,
    expected_files: list[str],
):
    """POST /api/repository/create scaffolds stack-appropriate files, registers workspace, and AST-indexes."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/repository/create",
            json={
                "project_name": project_name,
                "description": description,
                "project_type": requested_type,
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        repo_id = data["repository_id"]

        assert data["repository_name"] == project_name
        assert data["project_type"] == expected_type
        assert data["indexed_files_count"] > 0

        project_root = tmp_path / repo_id / project_name
        for rel in expected_files:
            target = project_root / rel
            assert target.is_file(), f"Missing generated file: {rel}"
            assert len(target.read_text(encoding="utf-8").strip()) > 0 or rel.endswith("__init__.py")

        # Verify workspace registry persistence
        reg_path = tmp_path / "workspaces_registry.json"
        assert reg_path.is_file()
        registry = json.loads(reg_path.read_text(encoding="utf-8"))
        assert repo_id in registry
        assert registry[repo_id]["project_type"] == expected_type

        # Verify visible in GET /api/repository and AST index exists on disk
        listed = client.get("/api/repository").json()
        assert any(item["repository_id"] == repo_id for item in listed)
        assert (tmp_path / repo_id / "code_index.json").is_file()
        assert (tmp_path / repo_id / "symbols.json").is_file()

        # Verify WorkspaceAgent can immediately inspect the created project
        agent = WorkspaceAgent(
            settings=test_settings,
            llm_service=LLMService(settings=test_settings),
        )
        analysis = agent.run(repository_id=repo_id, prompt="Analyze this project repository.")
        assert analysis.mode_used == "analyze"
        assert analysis.modified_files == []
        assert len(analysis.accessed_files) > 0
    finally:
        app.dependency_overrides.clear()


def test_create_project_does_not_overwrite_existing_or_allow_traversal(tmp_path: Path):
    """WorkspaceManager prevents collisions, path traversal, symlinks, and overwriting imported repos."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    wm = WorkspaceManager(settings=test_settings, llm_service=LLMService(settings=test_settings))

    # 1. Path traversal / invalid names rejected cleanly
    for bad_name in ["../escape", "sub/folder", "C:\\bad", ""]:
        with pytest.raises((ValueError, RepositorySecurityError)):
            wm.create_project(project_name=bad_name, description="Bad name")

    # 2. Create two projects with the same display name -> separate unique workspaces, no overwrite
    p1 = wm.create_project(project_name="my-app", description="FastAPI service")
    p2 = wm.create_project(project_name="my-app", description="FastAPI service")
    assert p1["repository_id"] != p2["repository_id"]
    assert (tmp_path / p1["repository_id"] / "my-app" / "app" / "main.py").is_file()
    assert (tmp_path / p2["repository_id"] / "my-app" / "app" / "main.py").is_file()

    # 3. Imported / non-empty workspace cannot be overwritten by starter templates
    with pytest.raises(RepositorySecurityError):
        wm.scaffold_into_empty_workspace(
            repository_id=p1["repository_id"],
            description="React app",
            project_type="react_typescript",
        )

    # 4. Delete p1 -> removed from disk and registry while p2 stays untouched
    ok, _ = wm.repository_service.delete_repository(p1["repository_id"])
    assert ok is True
    assert not (tmp_path / p1["repository_id"]).exists()
    assert wm.get_workspace_mapping(p1["repository_id"]) is None
    assert (tmp_path / p2["repository_id"]).is_dir()
    assert wm.get_workspace_mapping(p2["repository_id"]) is not None


def test_empty_folder_can_be_scaffolded_autonomously_via_agent(tmp_path: Path):
    """An empty imported workspace can be scaffolded via WorkspaceAgent without overwriting existing projects."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        imp = client.post("/api/repository/import-folder", data={"folder_name": "starter-empty"})
        assert imp.status_code == 201
        repo_id = imp.json()["repository_id"]

        agent = WorkspaceAgent(
            settings=test_settings,
            llm_service=LLMService(settings=test_settings),
        )
        res = agent.run(
            repository_id=repo_id,
            prompt="Create a Node.js Express API project in this empty workspace.",
            mode="code",
        )
        assert res.mode_used == "code"
        assert "package.json" in res.modified_files
        assert (tmp_path / repo_id / "starter-empty" / "package.json").is_file()
        assert (tmp_path / repo_id / "starter-empty" / "src" / "app.js").is_file()
    finally:
        app.dependency_overrides.clear()


def test_create_project_authorized_venv_init(tmp_path: Path):
    """When authorize_env_init=True, creates isolated .venv without running external installs."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    wm = WorkspaceManager(settings=test_settings, llm_service=LLMService(settings=test_settings))

    created = wm.create_project(
        project_name="venv-api",
        description="Python FastAPI service",
        project_type="python_fastapi",
        authorize_env_init=True,
    )
    assert created["environment_setup"].get("venv_created") == ".venv"
    assert created["environment_setup"].get("auto_executed_install") is False
    assert (tmp_path / created["repository_id"] / "venv-api" / ".venv").is_dir()
