"""Tests for Repository Ingestion, Extraction, and Scanning API routes."""

import io
import json
import os
import stat
import subprocess
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.execution_schema import ChangeType, CodeChange
from app.services.llm_service import LLMServiceException, get_llm_service
from app.services.repository_service import RepositoryService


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


def _create_isolated_workspace(ws_root: Path, repo_id: str, name: str = "demo-repo") -> Path:
    """Create a realistic repository workspace on disk for deletion tests."""
    repo_dir = ws_root / repo_id
    src_dir = repo_dir / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (repo_dir / "devpilot_analysis.json").write_text(
        json.dumps(
            {
                "repository_id": repo_id,
                "repository_name": name,
                "languages": ["Python"],
                "frameworks": ["FastAPI"],
                "important_files": ["src/main.py"],
                "file_count": 1,
                "directory_count": 1,
                "status": "analysis_completed",
            }
        ),
        encoding="utf-8",
    )
    return repo_dir


def test_delete_single_repository_removes_workspace_and_preserves_others(tmp_path: Path):
    """DELETE /api/repository/{id} deletes target workspace and leaves unrelated ones intact."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        repo_target = str(uuid.uuid4())
        repo_keep = str(uuid.uuid4())
        dir_target = _create_isolated_workspace(tmp_path, repo_target, "target-app")
        dir_keep = _create_isolated_workspace(tmp_path, repo_keep, "keep-app")

        resp = client.delete(f"/api/repository/{repo_target}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["repository_id"] == repo_target
        assert not dir_target.exists()
        assert dir_keep.exists()
        assert (dir_keep / "src" / "main.py").exists()

        # Subsequent GET confirms 404
        assert client.get(f"/api/repository/{repo_target}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_delete_nonexistent_repository_returns_404_and_does_not_create_dir(tmp_path: Path):
    """Deleting a missing valid UUID returns 404 without creating an empty folder."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        missing_id = str(uuid.uuid4())
        resp = client.delete(f"/api/repository/{missing_id}")
        assert resp.status_code == 404
        assert not (tmp_path / missing_id).exists()
    finally:
        app.dependency_overrides.clear()


def test_delete_invalid_uuid_and_path_traversal_rejected(tmp_path: Path):
    """Invalid UUIDs and traversal attempts return 400 and never touch parent dirs."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        sentinel = tmp_path / "keep-me"
        sentinel.mkdir()

        assert client.delete("/api/repository/not-a-valid-uuid").status_code == 400
        assert client.delete("/api/repository/..%2Fkeep-me").status_code in (400, 404)

        bulk_invalid = client.request(
            "DELETE",
            "/api/repository/bulk",
            json={"repository_ids": [str(uuid.uuid4()), "invalid-id"]},
        )
        assert bulk_invalid.status_code == 400

        svc = RepositoryService(settings=test_settings)
        ok, msg = svc.delete_repository("../keep-me")
        assert ok is False
        assert "invalid repository id" in msg.lower()
        assert sentinel.exists()
    finally:
        app.dependency_overrides.clear()


def test_bulk_delete_multiple_duplicates_and_partial_failure(tmp_path: Path):
    """Bulk delete handles multiple repos, duplicate IDs, partial failures, and preserves others."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        id_1 = str(uuid.uuid4())
        id_2 = str(uuid.uuid4())
        id_keep = str(uuid.uuid4())
        id_missing = str(uuid.uuid4())

        dir_1 = _create_isolated_workspace(tmp_path, id_1, "repo-one")
        dir_2 = _create_isolated_workspace(tmp_path, id_2, "repo-two")
        dir_keep = _create_isolated_workspace(tmp_path, id_keep, "repo-keep")

        # Duplicate id_1 + valid id_2 + missing id_missing
        resp = client.request(
            "DELETE",
            "/api/repository/bulk",
            json={"repository_ids": [id_1, id_1.upper(), id_2, id_missing]},
        )
        assert resp.status_code == 200
        data = resp.json()

        assert data["total_requested"] == 3
        assert data["total_deleted"] == 2
        assert data["total_failed"] == 1
        assert set(data["deleted"]) == {id_1, id_2}
        assert len(data["failed"]) == 1
        assert data["failed"][0]["repository_id"] == id_missing
        assert data["failed"][0]["success"] is False

        assert not dir_1.exists()
        assert not dir_2.exists()
        assert not (tmp_path / id_missing).exists()
        assert dir_keep.exists()
    finally:
        app.dependency_overrides.clear()


def test_bulk_delete_rejects_empty_and_handles_duplicate_ids(tmp_path: Path):
    """Bulk delete rejects empty lists and deduplicates repeated IDs consistently."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        empty_resp = client.request(
            "DELETE",
            "/api/repository/bulk",
            json={"repository_ids": []},
        )
        assert empty_resp.status_code == 400

        id_a = str(uuid.uuid4())
        id_b = str(uuid.uuid4())
        _create_isolated_workspace(tmp_path, id_a, "dup-a")
        dup_within_limit = [id_a] * 100 + [id_b] * 5
        dup_resp = client.request(
            "DELETE",
            "/api/repository/bulk",
            json={"repository_ids": dup_within_limit},
        )
        assert dup_resp.status_code == 200
        body = dup_resp.json()
        assert body["total_requested"] == 2
        assert body["total_deleted"] == 1
        assert body["total_failed"] == 1
        assert body["deleted"] == [id_a]
        assert body["failed"][0]["repository_id"] == id_b
        assert not (tmp_path / id_a).exists()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("repo_count", [101, 250, 500])
def test_bulk_delete_large_scales_real_workspaces(tmp_path: Path, repo_count: int):
    """Bulk delete succeeds for 101, 250, and 500 real workspaces while preserving unrelated ones."""
    test_settings = Settings(
        WORKSPACE_DIR=tmp_path,
        BULK_DELETE_BATCH_SIZE=50,
        BULK_DELETE_MAX_WORKERS=4,
    )
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        keep_id = str(uuid.uuid4())
        keep_dir = _create_isolated_workspace(tmp_path, keep_id, "unrelated-keep")

        target_ids = [str(uuid.uuid4()) for _ in range(repo_count)]
        for idx, rid in enumerate(target_ids):
            repo_dir = tmp_path / rid
            repo_dir.mkdir()
            (repo_dir / "devpilot_analysis.json").write_text(
                json.dumps({"repository_id": rid, "repository_name": f"repo-{idx}"}),
                encoding="utf-8",
            )

        resp = client.request(
            "DELETE",
            "/api/repository/bulk",
            json={"repository_ids": target_ids},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_requested"] == repo_count
        assert data["total_deleted"] == repo_count
        assert data["total_failed"] == 0
        assert len(data["deleted"]) == repo_count
        assert data["failed"] == []

        for rid in target_ids:
            assert not (tmp_path / rid).exists()
        assert keep_dir.exists()
        assert (keep_dir / "src" / "main.py").exists()
    finally:
        app.dependency_overrides.clear()


def test_bulk_delete_over_1000_repositories_batched_with_mixed_failures(tmp_path: Path):
    """Bulk delete supports >1,000 repositories via controlled batches and isolates failures."""
    test_settings = Settings(
        WORKSPACE_DIR=tmp_path,
        BULK_DELETE_BATCH_SIZE=100,
        BULK_DELETE_MAX_WORKERS=4,
    )
    svc = RepositoryService(settings=test_settings)

    total = 1150
    all_ids = [str(uuid.uuid4()) for _ in range(total)]
    fail_set = {all_ids[17], all_ids[250], all_ids[777], all_ids[1100]}
    exception_id = all_ids[505]
    deleted_calls: list[str] = []

    def fake_delete_repository(repo_id: str, *, authorized_actor=None):
        if repo_id == exception_id:
            raise RuntimeError("Simulated I/O error")
        if repo_id in fail_set:
            return False, f"Repository workspace '{repo_id}' not found"
        deleted_calls.append(repo_id)
        return True, f"Repository '{repo_id}' deleted successfully"

    svc.delete_repository = fake_delete_repository  # type: ignore[method-assign]

    from app.api.routes.repository_routes import get_repository_service

    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_repository_service] = lambda: svc
    client = TestClient(app)

    try:
        # Include duplicates to verify deduplication at >1,000 scale too
        payload_ids = all_ids + [all_ids[0], all_ids[999]]
        resp = client.request(
            "DELETE",
            "/api/repository/bulk",
            json={"repository_ids": payload_ids},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_requested"] == total
        assert data["total_deleted"] == total - len(fail_set) - 1
        assert data["total_failed"] == len(fail_set) + 1
        assert len(data["deleted"]) == total - len(fail_set) - 1
        failed_ids = {item["repository_id"] for item in data["failed"]}
        assert failed_ids == fail_set | {exception_id}
        assert len(deleted_calls) == total - len(fail_set) - 1
    finally:
        app.dependency_overrides.clear()


def test_concurrent_bulk_delete_overlapping_repositories(tmp_path: Path):
    """Concurrent bulk deletions targeting overlapping workspaces serialize safely."""
    test_settings = Settings(
        WORKSPACE_DIR=tmp_path,
        BULK_DELETE_BATCH_SIZE=10,
        BULK_DELETE_MAX_WORKERS=4,
    )
    svc = RepositoryService(settings=test_settings)

    ids = [str(uuid.uuid4()) for _ in range(30)]
    for idx, rid in enumerate(ids):
        _create_isolated_workspace(tmp_path, rid, f"concurrent-{idx}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1, r2 = list(pool.map(svc.delete_repositories, [ids, list(reversed(ids))]))

    assert r1.total_deleted + r2.total_deleted == len(ids)
    assert r1.total_failed + r2.total_failed == len(ids)
    for rid in ids:
        assert not (tmp_path / rid).exists()


def _post_folder_import(
    client: TestClient,
    folder_name: str,
    entries: list[tuple[str, bytes | str]],
):
    """Helper to send multipart/form-data to POST /api/repository/import-folder."""
    files_payload = []
    relative_paths = []
    for rel_path, content in entries:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        leaf = Path(rel_path).name or "file.bin"
        relative_paths.append(rel_path)
        files_payload.append(("files", (leaf, io.BytesIO(raw), "application/octet-stream")))
    return client.post(
        "/api/repository/import-folder",
        data={"folder_name": folder_name, "relative_paths": relative_paths},
        files=files_payload,
    )


def test_import_folder_python_and_react_projects(tmp_path: Path, mock_llm_service: MagicMock):
    """Import simple Python and React/Vite projects via POST /api/repository/import-folder."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)

    try:
        py_resp = _post_folder_import(
            client,
            "py-calc-folder",
            [
                ("requirements.txt", "fastapi>=0.115.0\npytest>=8.0.0\n"),
                ("main.py", "from fastapi import FastAPI\napp = FastAPI()\n"),
                ("tests/test_main.py", "def test_ok():\n    assert True\n"),
            ],
        )
        assert py_resp.status_code == 201
        py_data = py_resp.json()
        assert py_data["repository_name"] == "py-calc-folder"
        assert "Python" in py_data["languages"]
        assert "FastAPI" in py_data["frameworks"]
        assert (tmp_path / py_data["repository_id"] / "py-calc-folder" / "main.py").is_file()
        assert (tmp_path / py_data["repository_id"] / "devpilot_analysis.json").is_file()

        react_resp = _post_folder_import(
            client,
            "react-vite-folder",
            [
                (
                    "package.json",
                    json.dumps(
                        {
                            "name": "react-vite-folder",
                            "dependencies": {"react": "^18.3.1"},
                            "devDependencies": {"vite": "^5.4.11", "typescript": "^5.6.3"},
                        }
                    ),
                ),
                ("tsconfig.json", '{"compilerOptions": {"strict": true}}'),
                ("src/App.tsx", "export function App() { return <div>Hi</div> }"),
                ("src/main.tsx", "import { App } from './App'; console.log(App);"),
            ],
        )
        assert react_resp.status_code == 201
        react_data = react_resp.json()
        assert react_data["repository_name"] == "react-vite-folder"
        assert "TypeScript" in react_data["languages"]
        assert "React" in react_data["frameworks"]
        assert "Vite" in react_data["frameworks"]
        assert (tmp_path / react_data["repository_id"] / "react-vite-folder" / "src" / "App.tsx").is_file()
    finally:
        app.dependency_overrides.clear()


def test_import_folder_excludes_ignored_dirs_preserves_hidden_and_configs(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Excluded directories are skipped while hidden and project config files are kept."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)

    try:
        resp = _post_folder_import(
            client,
            "full-config-app",
            [
                ("package.json", '{"name": "full-config-app"}'),
                ("requirements.txt", "fastapi\n"),
                ("pyproject.toml", "[project]\nname = 'full-config-app'\n"),
                ("tsconfig.json", "{}"),
                ("Dockerfile", "FROM python:3.11-slim\n"),
                ("README.md", "# Full Config App\n"),
                (".gitignore", "node_modules/\n.env\n"),
                (".env.example", "GROQ_API_KEY=your_key_here\n"),
                (".eslintrc.json", '{"root": true}'),
                ("src/nested/deep/my module (v1).py", "def greet():\n    return 'café'\n"),
                ("docs/café_notes.md", "# Café notes\n"),
                ("node_modules/pkg/index.js", "module.exports = {};"),
                (".git/HEAD", "ref: refs/heads/main\n"),
                (".venv/lib/site.py", "# venv"),
                ("__pycache__/mod.cpython-311.pyc", b"\x00\x01"),
                ("dist/bundle.js", "// dist"),
                ("build/out.txt", "build"),
            ],
        )
        assert resp.status_code == 201
        data = resp.json()
        root = tmp_path / data["repository_id"] / "full-config-app"

        # Important configs & hidden configs & unusual filenames are preserved
        for expected in [
            "package.json",
            "requirements.txt",
            "pyproject.toml",
            "tsconfig.json",
            "Dockerfile",
            "README.md",
            ".gitignore",
            ".env.example",
            ".eslintrc.json",
            "src/nested/deep/my module (v1).py",
            "docs/café_notes.md",
        ]:
            assert (root / expected).is_file(), f"Missing expected file: {expected}"

        # Ignored directories are excluded from disk
        for excluded_dir in ["node_modules", ".git", ".venv", "__pycache__", "dist", "build"]:
            assert not (root / excluded_dir).exists(), f"Should be excluded: {excluded_dir}"
    finally:
        app.dependency_overrides.clear()


def test_import_folder_empty_initializes_greenfield_and_limits_clean_up(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Empty folders initialize a valid project workspace; limit breaches return 400 and clean up."""
    test_settings = Settings(
        WORKSPACE_DIR=tmp_path,
        MAX_FOLDER_IMPORT_FILES=5,
        MAX_FOLDER_IMPORT_BYTES=1024,
    )
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)

    try:
        # 1. Empty folder (0 files) initializes a greenfield workspace
        empty_resp = client.post("/api/repository/import-folder", data={"folder_name": "empty-dir"})
        assert empty_resp.status_code == 201
        empty_data = empty_resp.json()
        assert empty_data["repository_name"] == "empty-dir"
        assert empty_data["file_count"] == 0
        empty_id = empty_data["repository_id"]
        assert (tmp_path / empty_id / "empty-dir").is_dir()
        assert (tmp_path / empty_id / "devpilot_analysis.json").is_file()

        # 2. Folder containing files where 0 eligible files remain (e.g. only node_modules) fails with 400 and cleans up
        only_ignored = _post_folder_import(
            client,
            "ignored-only",
            [("node_modules/a/index.js", "console.log(1);")],
        )
        assert only_ignored.status_code == 400
        assert "0 eligible files" in only_ignored.json()["detail"]

        # Remove valid empty workspace before verifying failure cleanup
        assert client.delete(f"/api/repository/{empty_id}").status_code == 200

        # 3. Exceeds MAX_FOLDER_IMPORT_FILES
        too_many = _post_folder_import(
            client,
            "too-many-files",
            [(f"f{i}.py", "x = 1\n") for i in range(6)],
        )
        assert too_many.status_code == 400

        # 4. Exceeds MAX_FOLDER_IMPORT_BYTES
        too_big = _post_folder_import(
            client,
            "too-big-folder",
            [("big.txt", "A" * 2048)],
        )
        assert too_big.status_code == 400

        # Ensure failed imports left zero incomplete workspace directories behind
        leftover_dirs = [p for p in tmp_path.iterdir() if p.is_dir()]
        assert leftover_dirs == []
    finally:
        app.dependency_overrides.clear()


def test_import_empty_folder_can_index_and_plan_new_project(mock_llm_service: MagicMock):
    """Empty local folder workspace can be indexed and planned from user instructions."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)
    repo_id = None

    try:
        with patch(
            "app.services.llm_service.LLMService.generate_response",
            side_effect=LLMServiceException("Groq disabled for deterministic empty-folder test"),
        ):
            imp = client.post(
                "/api/repository/import-folder",
                data={"folder_name": "fresh-starter"},
            )
            assert imp.status_code == 201
            repo_id = imp.json()["repository_id"]
            assert imp.json()["file_count"] == 0

            idx = client.post(f"/api/repository/{repo_id}/index")
            assert idx.status_code == 200
            assert idx.json()["total_files_indexed"] == 0

            plan = client.post(
                f"/api/planning/{repo_id}/plan",
                json={"request": "Build a FastAPI todo API with pytest unit tests", "constraints": []},
            )
            assert plan.status_code == 201
            assert len(plan.json()["tasks"]) > 0
    finally:
        if repo_id:
            client.delete(f"/api/repository/{repo_id}")
        app.dependency_overrides.clear()


def test_import_folder_large_over_1000_files_supported(tmp_path: Path, mock_llm_service: MagicMock):
    """Folders with >1,000 files succeed when within configured MAX_FOLDER_IMPORT_FILES."""
    test_settings = Settings(
        WORKSPACE_DIR=tmp_path,
        MAX_FOLDER_IMPORT_FILES=1500,
        MAX_FOLDER_IMPORT_BYTES=10 * 1024 * 1024,
    )
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)

    try:
        entries = [(f"pkg/mod_{i}.py", f"VAL_{i} = {i}\n") for i in range(1050)]
        resp = _post_folder_import(client, "large-1050-repo", entries)
        assert resp.status_code == 201
        data = resp.json()
        assert data["file_count"] == 1050
        assert (tmp_path / data["repository_id"] / "large-1050-repo" / "pkg" / "mod_1049.py").is_file()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "bad_folder,bad_rel",
    [
        ("ok-folder", "../outside.txt"),
        ("ok-folder", "nested/../../outside.txt"),
        ("ok-folder", "/etc/passwd"),
        ("ok-folder", "C:\\Windows\\system.ini"),
        ("ok-folder", "file.txt:ads"),
        ("../escape-folder", "main.py"),
    ],
)
def test_import_folder_blocks_path_traversal_and_cleans_up(
    tmp_path: Path,
    mock_llm_service: MagicMock,
    bad_folder: str,
    bad_rel: str,
):
    """Path traversal, absolute paths, ADS syntax, and bad folder names are rejected cleanly."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)

    try:
        resp = _post_folder_import(client, bad_folder, [(bad_rel, "malicious")])
        assert resp.status_code == 400
        assert not (tmp_path.parent / "outside.txt").exists()
        assert [p for p in tmp_path.iterdir() if p.is_dir()] == []
    finally:
        app.dependency_overrides.clear()


def test_import_folder_integrates_with_index_plan_execute_and_validate(
    mock_llm_service: MagicMock,
):
    """Folder-imported repository works end-to-end across index, plan, approve, execute, and validate."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)
    repo_id = None

    try:
        with patch(
            "app.services.llm_service.LLMService.generate_response",
            side_effect=LLMServiceException("Groq disabled for deterministic folder E2E test"),
        ):
            # 1. Import folder
            imp = _post_folder_import(
                client,
                "e2e-folder-app",
                [
                    ("calc.py", "def add(a, b):\n    return a + b\n"),
                    ("test_calc.py", "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"),
                ],
            )
            assert imp.status_code == 201
            repo_id = imp.json()["repository_id"]

            # 2. Listed and fetchable
            list_resp = client.get("/api/repository")
            assert list_resp.status_code == 200
            assert any(item["repository_id"] == repo_id for item in list_resp.json())

            get_resp = client.get(f"/api/repository/{repo_id}")
            assert get_resp.status_code == 200
            assert get_resp.json()["repository_name"] == "e2e-folder-app"

            # 3. Code Intelligence AST index
            idx_resp = client.post(f"/api/repository/{repo_id}/index")
            assert idx_resp.status_code == 200
            assert idx_resp.json()["total_files_indexed"] >= 2

            # 4. Planning & Approval
            plan_resp = client.post(
                f"/api/planning/{repo_id}/plan",
                json={"request": "Add subtract helper to calc.py", "constraints": []},
            )
            assert plan_resp.status_code == 201
            plan_id = plan_resp.json()["plan_id"]

            approve_resp = client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")
            assert approve_resp.status_code == 200

            def _mock_gen_changes(task, *args, **kwargs):
                if task.assigned_agent in ("Testing Agent", "Code Review Agent"):
                    return []
                if task.task_id == "TASK-02":
                    return [
                        CodeChange(
                            task_id=task.task_id,
                            change_type=ChangeType.MODIFY,
                            target_file="e2e-folder-app/calc.py",
                            unified_diff=(
                                "--- a/e2e-folder-app/calc.py\n"
                                "+++ b/e2e-folder-app/calc.py\n"
                                "@@ -1,2 +1,5 @@\n"
                                " def add(a, b):\n"
                                "     return a + b\n"
                                "+\n"
                                "+def sub(a, b):\n"
                                "+    return a - b\n"
                            ),
                            explanation="Add sub helper",
                            expected_result="calc.py defines sub",
                            generated_at="2026-01-01T00:00:00+00:00",
                        )
                    ]
                return [
                    CodeChange(
                        task_id=task.task_id,
                        change_type=ChangeType.MODIFY,
                        target_file="e2e-folder-app/test_calc.py",
                        unified_diff=(
                            "--- a/e2e-folder-app/test_calc.py\n"
                            "+++ b/e2e-folder-app/test_calc.py\n"
                            "@@ -1,4 +1,7 @@\n"
                            "-from calc import add\n"
                            "+from calc import add, sub\n"
                            " \n"
                            " def test_add():\n"
                            "     assert add(2, 3) == 5\n"
                            "+\n"
                            "+def test_sub():\n"
                            "+    assert sub(5, 3) == 2\n"
                        ),
                        explanation="Add test_sub",
                        expected_result="test_calc.py tests sub",
                        generated_at="2026-01-01T00:00:00+00:00",
                    )
                ]

            # 5. Execution & Validation (deterministic code generation + real TestRunner/QualityGate)
            with patch(
                "app.agents.code_generation_agent.CodeGenerationAgent.generate_task_changes",
                side_effect=_mock_gen_changes,
            ):
                exec_resp = client.post(
                    f"/api/execution/{repo_id}/plan/{plan_id}/execute",
                    json={"confirm_execution": True},
                )
            assert exec_resp.status_code in (200, 202)
            exec_id = exec_resp.json()["execution_id"]
            assert exec_resp.json()["status"] in ("COMPLETED", "PARTIALLY_COMPLETED")

            val_resp = client.post(
                f"/api/validation/{repo_id}/{exec_id}/run",
                json={"run_notes": "Folder import pipeline check"},
            )
            assert val_resp.status_code in (200, 202)
            assert val_resp.json()["quality_gate_decision"] in (
                "PASSED",
                "FAILED",
                "BLOCKED",
                "INCOMPLETE",
            )
    finally:
        if repo_id:
            client.delete(f"/api/repository/{repo_id}")
        app.dependency_overrides.clear()


def test_delete_handles_windows_readonly_files(tmp_path: Path):
    """Workspace deletion succeeds even when files inside have Windows read-only attributes."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    svc = RepositoryService(settings=test_settings)

    repo_id = str(uuid.uuid4())
    repo_dir = _create_isolated_workspace(tmp_path, repo_id, "readonly-repo")
    ro_file = repo_dir / "src" / "locked.txt"
    ro_file.write_text("readonly", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)

    ok, msg = svc.delete_repository(repo_id)
    assert ok is True, msg
    assert not repo_dir.exists()


def test_delete_blocks_symlink_and_ntfs_junction_targets(tmp_path: Path):
    """Deletion fails closed on symlinks or NTFS junctions without touching external targets."""
    ws_root = tmp_path / "workspaces"
    ws_root.mkdir()
    outside_target = tmp_path / "outside_secret"
    outside_target.mkdir()
    secret_file = outside_target / "secret.txt"
    secret_file.write_text("do not delete", encoding="utf-8")

    test_settings = Settings(WORKSPACE_DIR=ws_root)
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        # 1. Workspace root itself is an NTFS junction (Windows) or symlink (POSIX)
        junction_repo = str(uuid.uuid4())
        junction_path = ws_root / junction_repo
        created_link = False
        if os.name == "nt":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(junction_path), str(outside_target)],
                capture_output=True,
                text=True,
            )
            created_link = res.returncode == 0
        else:
            os.symlink(outside_target, junction_path, target_is_directory=True)
            created_link = True

        if created_link:
            resp = client.delete(f"/api/repository/{junction_repo}")
            assert resp.status_code == 400
            assert "security violation" in resp.json()["detail"].lower()
            assert secret_file.exists()
            assert secret_file.read_text(encoding="utf-8") == "do not delete"

        # 2. Inner directory inside a real workspace is a junction/symlink
        inner_repo = str(uuid.uuid4())
        inner_ws = _create_isolated_workspace(ws_root, inner_repo, "inner-link")
        inner_link = inner_ws / "linked_out"
        created_inner = False
        if os.name == "nt":
            res2 = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(inner_link), str(outside_target)],
                capture_output=True,
                text=True,
            )
            created_inner = res2.returncode == 0
        else:
            os.symlink(outside_target, inner_link, target_is_directory=True)
            created_inner = True

        if created_inner:
            resp2 = client.delete(f"/api/repository/{inner_repo}")
            assert resp2.status_code == 400
            assert "security violation" in resp2.json()["detail"].lower()
            assert secret_file.exists()
            assert (inner_ws / "devpilot_analysis.json").exists()
    finally:
        app.dependency_overrides.clear()


def test_concurrent_delete_same_repository_is_serialized(tmp_path: Path):
    """Concurrent deletions of the same workspace allow one success and one clean not-found."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    svc = RepositoryService(settings=test_settings)

    repo_id = str(uuid.uuid4())
    repo_dir = _create_isolated_workspace(tmp_path, repo_id, "concurrent-repo")
    for idx in range(25):
        (repo_dir / f"file_{idx}.txt").write_text(f"payload {idx}", encoding="utf-8")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: svc.delete_repository(repo_id), range(4)))

    successes = [ok for ok, _ in results if ok]
    failures = [(ok, msg) for ok, msg in results if not ok]
    assert len(successes) == 1
    assert len(failures) == 3
    assert all("not found" in msg.lower() for _, msg in failures)
    assert not repo_dir.exists()


def test_clean_startup_returns_empty_list_without_seeding_demo_projects(tmp_path: Path):
    """Fresh application startup with empty workspace returns [] and seeds no demo projects."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings

    try:
        with TestClient(app) as client:
            resp = client.get("/api/repository")
            assert resp.status_code == 200
            assert resp.json() == []
            assert list(tmp_path.iterdir()) == []
    finally:
        app.dependency_overrides.clear()


def test_persisted_projects_survive_restart_and_deleted_projects_stay_deleted(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Legitimate repositories persist across restarts; deleted ones never reappear."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path)
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        # 1. Initial app session: create two legitimate projects
        with TestClient(app) as client_1:
            resp_keep = _post_folder_import(
                client_1,
                "user-project-keep",
                [("main.py", "print('keep')\n")],
            )
            resp_del = _post_folder_import(
                client_1,
                "user-project-delete",
                [("app.py", "print('delete')\n")],
            )
            assert resp_keep.status_code == 201
            assert resp_del.status_code == 201
            keep_id = resp_keep.json()["repository_id"]
            del_id = resp_del.json()["repository_id"]

        # 2. Simulated restart: both real projects remain, zero demo projects added
        with TestClient(app) as client_2:
            listed = client_2.get("/api/repository").json()
            assert {item["repository_id"] for item in listed} == {keep_id, del_id}

            del_resp = client_2.delete(f"/api/repository/{del_id}")
            assert del_resp.status_code == 200

        # 3. Simulated second restart: deleted project does NOT reappear; kept project remains
        with TestClient(app) as client_3:
            listed_after = client_3.get("/api/repository").json()
            assert [item["repository_id"] for item in listed_after] == [keep_id]
            assert client_3.get(f"/api/repository/{del_id}").status_code == 404

            # Delete remaining project and verify empty list persists on next restart
            assert client_3.delete(f"/api/repository/{keep_id}").status_code == 200

        with TestClient(app) as client_4:
            assert client_4.get("/api/repository").json() == []
    finally:
        app.dependency_overrides.clear()


