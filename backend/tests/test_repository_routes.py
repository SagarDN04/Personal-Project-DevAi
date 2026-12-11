"""Tests for Repository Ingestion, Extraction, and Scanning API routes."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.llm_service import get_llm_service


def create_mock_zip(files: dict) -> io.BytesIO:
    """Helper to generate an in-memory ZIP archive from a dict of relative paths to contents."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for filepath, content in files.items():
            if isinstance(content, str):
                zf.writestr(filepath, content.encode("utf-8"))
            else:
                zf.writestr(filepath, content)
    buffer.seek(0)
    return buffer


def test_upload_react_repository_success(client: TestClient, mock_llm_service: MagicMock):
    """Test uploading a React/Vite project ZIP returns proper analysis structure."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        # Create a mock React + Vite project
        pkg_json = {
            "name": "my-react-app",
            "version": "1.0.0",
            "dependencies": {
                "react": "^18.2.0",
                "react-dom": "^18.2.0"
            },
            "devDependencies": {
                "vite": "^4.4.5",
                "typescript": "^5.0.2"
            }
        }

        mock_files = {
            "my-react-app/package.json": json.dumps(pkg_json, indent=2),
            "my-react-app/index.html": "<!DOCTYPE html><html><head><title>App</title></head><body><div id='root'></div></body></html>",
            "my-react-app/src/App.tsx": "export function App() { return <h1>Hello DevPilot</h1>; }",
            "my-react-app/src/main.tsx": "import React from 'react'; import { App } from './App'; console.log(App);",
            "my-react-app/src/App.css": "body { margin: 0; background: #000; }",
            "my-react-app/README.md": "# My React App\nA starter project built with React and Vite.",
        }

        zip_buf = create_mock_zip(mock_files)

        response = client.post(
            "/api/repository/upload",
            files={"file": ("my-react-app.zip", zip_buf, "application/zip")},
        )

        assert response.status_code == 201
        data = response.json()

        # Assert expected fields matching prompt specifications
        assert data["repository_name"] == "my-react-app"
        assert "TypeScript" in data["languages"] or "JavaScript" in data["languages"]
        assert "CSS" in data["languages"]
        assert "React" in data["frameworks"]
        assert "Vite" in data["frameworks"]
        assert any("package.json" in f for f in data["important_files"])
        assert any("App.tsx" in f for f in data["important_files"])
        assert any("main.tsx" in f for f in data["important_files"])
        assert data["status"] == "analysis_completed"
        assert data["repository_id"] is not None
        assert data["file_count"] >= 5
        assert data["summary"] is not None
        assert data["file_tree"] is not None

    finally:
        app.dependency_overrides.clear()


def test_upload_python_fastapi_repository(client: TestClient, mock_llm_service: MagicMock):
    """Test uploading a Python FastAPI project ZIP identifies Python & FastAPI."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        mock_files = {
            "requirements.txt": "fastapi>=0.100.0\nuvicorn>=0.20.0\npydantic>=2.0\npytest>=7.0",
            "main.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/')\ndef root(): return {'status': 'ok'}",
            "README.md": "# Python Service\nFastAPI backend service.",
            "tests/test_main.py": "def test_root(): assert True",
        }

        zip_buf = create_mock_zip(mock_files)

        response = client.post(
            "/api/repository/upload",
            files={"file": ("python-api.zip", zip_buf, "application/zip")},
        )

        assert response.status_code == 201
        data = response.json()

        assert "Python" in data["languages"]
        assert "FastAPI" in data["frameworks"]
        assert "Uvicorn" in data["frameworks"]
        assert any("requirements.txt" in f for f in data["important_files"])
        assert any("main.py" in f for f in data["important_files"])
        assert data["status"] == "analysis_completed"

    finally:
        app.dependency_overrides.clear()


def test_upload_non_zip_rejected(client: TestClient):
    """Test uploading a non-ZIP file returns 400 Bad Request."""
    txt_content = b"This is a text file, not a zip."
    response = client.post(
        "/api/repository/upload",
        files={"file": ("notes.txt", io.BytesIO(txt_content), "text/plain")},
    )
    assert response.status_code == 400
    assert "Only .zip archives are permitted" in response.json()["detail"]


def test_upload_corrupt_zip_rejected(client: TestClient):
    """Test uploading corrupt bytes named .zip returns 400 Bad Request."""
    corrupt_content = b"PK\x03\x04randomcorruptedbytes12345"
    response = client.post(
        "/api/repository/upload",
        files={"file": ("corrupt.zip", io.BytesIO(corrupt_content), "application/zip")},
    )
    assert response.status_code == 400


def test_upload_empty_zip_rejected(client: TestClient):
    """Test uploading an empty zip returns 400 Bad Request."""
    empty_zip = io.BytesIO()
    with zipfile.ZipFile(empty_zip, "w") as zf:
        pass
    empty_zip.seek(0)

    response = client.post(
        "/api/repository/upload",
        files={"file": ("empty.zip", empty_zip, "application/zip")},
    )
    assert response.status_code == 400
    assert "no entries" in response.json()["detail"].lower() or "empty" in response.json()["detail"].lower()


def test_zip_slip_path_traversal_defense(client: TestClient):
    """Ensure malicious ZIP files with path traversal (Zip Slip) are rejected."""
    malicious_buf = io.BytesIO()
    with zipfile.ZipFile(malicious_buf, "w") as zf:
        # Malicious entry attempting path traversal out of workspace
        zf.writestr("../../evil.txt", "malicious payload")
        zf.writestr("safe.txt", "safe payload")
    malicious_buf.seek(0)

    response = client.post(
        "/api/repository/upload",
        files={"file": ("exploit.zip", malicious_buf, "application/zip")},
    )

    assert response.status_code == 400
    detail = response.json()["detail"].lower()
    assert "traversal" in detail or "security" in detail or "zip slip" in detail


def test_exclude_unnecessary_folders(client: TestClient, mock_llm_service: MagicMock):
    """Ensure node_modules, .git, and venv folders are ignored and excluded from scanning."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        mock_files = {
            "app/package.json": json.dumps({"name": "app", "dependencies": {"express": "^4.18.0"}}),
            "app/server.js": "const express = require('express');",
            "app/node_modules/heavy-dep/index.js": "// should be ignored",
            "app/.git/HEAD": "ref: refs/heads/main",
            "app/venv/lib/python.py": "# should be ignored",
        }

        zip_buf = create_mock_zip(mock_files)

        response = client.post(
            "/api/repository/upload",
            files={"file": ("clean-app.zip", zip_buf, "application/zip")},
        )

        assert response.status_code == 201
        data = response.json()

        # Verify excluded files are not included in important_files or counts
        for file in data["important_files"]:
            assert "node_modules" not in file
            assert ".git" not in file
            assert "venv" not in file

        assert "Express" in data["frameworks"]
        assert "JavaScript" in data["languages"]

    finally:
        app.dependency_overrides.clear()


def test_get_existing_repository_analysis(client: TestClient, mock_llm_service: MagicMock):
    """Test retrieving previously analyzed repository metadata via GET /api/repository/{id}."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        mock_files = {
            "package.json": json.dumps({"name": "queried-project", "dependencies": {"vue": "^3.0.0"}}),
            "src/App.vue": "<template><h1>Hello</h1></template>",
        }
        zip_buf = create_mock_zip(mock_files)

        # 1. Upload
        upload_resp = client.post(
            "/api/repository/upload",
            files={"file": ("project.zip", zip_buf, "application/zip")},
        )
        assert upload_resp.status_code == 201
        repo_id = upload_resp.json()["repository_id"]

        # 2. Query by ID
        get_resp = client.get(f"/api/repository/{repo_id}")
        assert get_resp.status_code == 200
        get_data = get_resp.json()
        assert get_data["repository_id"] == repo_id
        assert "Vue" in get_data["frameworks"]

        # 3. Query non-existent ID
        not_found = client.get("/api/repository/non-existent-uuid-1234")
        assert not_found.status_code == 404

    finally:
        app.dependency_overrides.clear()


def test_list_repositories_returns_uploaded_workspaces(client: TestClient, mock_llm_service: MagicMock):
    """Test GET /api/repository returns uploaded workspace analyses ordered newest-first."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        zip_buf = create_mock_zip({
            "calc.py": "def add(a, b):\n    return a + b\n",
            "test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        })
        upload_resp = client.post(
            "/api/repository/upload",
            files={"file": ("calculator-demo.zip", zip_buf, "application/zip")},
        )
        assert upload_resp.status_code == 201
        repo_id = upload_resp.json()["repository_id"]

        list_resp = client.get("/api/repository")
        assert list_resp.status_code == 200
        items = list_resp.json()
        assert isinstance(items, list)
        matching = [item for item in items if item["repository_id"] == repo_id]
        assert len(matching) == 1
        assert matching[0]["repository_name"] == "calculator-demo"
    finally:
        app.dependency_overrides.clear()


