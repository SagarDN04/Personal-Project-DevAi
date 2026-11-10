"""Automated Test Suite for Day 3 Code Intelligence Engine.

Covers:
1. Python function extraction
2. Python class extraction
3. Method extraction
4. Import extraction
5. Nested function extraction
6. Syntax error handling
7. Empty source file handling
8. Internal dependency resolution
9. External dependency detection
10. Circular dependency detection
11. File-level indexing
12. Exclusion of unnecessary directories
13. Secret and binary file exclusion
14. Invalid repository ID handling (404)
15. Successful index retrieval (POST and GET)
16. Symbol API (GET /symbols)
17. Dependency API (GET /dependencies)
"""

import io
import json
import shutil
import uuid
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.schemas.code_intelligence_schema import FileIndexResponse, ImportInfo
from app.services.ast_parser import ASTParser
from app.services.code_indexer import CodeIndexer
from app.services.dependency_analyzer import DependencyAnalyzer
from app.services.symbol_resolver import SymbolResolver


@pytest.fixture
def parser() -> ASTParser:
    return ASTParser()


@pytest.fixture
def test_workspace():
    """Create a temporary isolated repository workspace for integration tests."""
    settings = get_settings()
    repo_id = str(uuid.uuid4())
    repo_dir = Path(settings.WORKSPACE_DIR) / repo_id
    repo_dir.mkdir(parents=True, exist_ok=True)

    yield repo_id, repo_dir

    # Cleanup workspace directory
    shutil.rmtree(repo_dir, ignore_errors=True)


# --- 1. Python Function Extraction ---
def test_python_function_extraction(parser: ASTParser):
    code = '''
def calculate_metrics(data: list[int], threshold: float = 0.5) -> dict:
    """Compute performance metrics."""
    return {"status": "ok"}

async def async_fetch_data(url: str):
    return url
'''
    res = parser.parse_python_source(code, "test.py", len(code), code.encode())
    assert res.parsing_status == "success"
    assert len(res.functions) == 2

    fn1 = res.functions[0]
    assert fn1.name == "calculate_metrics"
    assert len(fn1.parameters) == 2
    assert fn1.parameters[0].name == "data"
    assert fn1.parameters[0].type_annotation == "list[int]"
    assert fn1.parameters[1].name == "threshold"
    assert fn1.parameters[1].default_value == "0.5"
    assert fn1.return_type == "dict"
    assert fn1.docstring == "Compute performance metrics."
    assert fn1.start_line == 2
    assert not fn1.is_async

    fn2 = res.functions[1]
    assert fn2.name == "async_fetch_data"
    assert fn2.is_async


# --- 2. Python Class Extraction ---
def test_python_class_extraction(parser: ASTParser):
    code = '''
class BaseService:
    pass

class LLMService(BaseService):
    """Service interacting with LLM models."""
    def run(self):
        pass
'''
    res = parser.parse_python_source(code, "service.py", len(code), code.encode())
    assert res.parsing_status == "success"
    assert len(res.classes) == 2

    cls1 = res.classes[0]
    assert cls1.name == "BaseService"
    assert cls1.base_classes == []

    cls2 = res.classes[1]
    assert cls2.name == "LLMService"
    assert cls2.base_classes == ["BaseService"]
    assert cls2.docstring == "Service interacting with LLM models."


# --- 3. Method Extraction ---
def test_method_extraction(parser: ASTParser):
    code = '''
class Calculator:
    def __init__(self, offset: int = 0):
        self.offset = offset

    def add(self, a: int, b: int) -> int:
        """Add two numbers."""
        return a + b + self.offset
'''
    res = parser.parse_python_source(code, "calc.py", len(code), code.encode())
    assert res.parsing_status == "success"
    assert len(res.classes) == 1

    methods = res.classes[0].methods
    assert len(methods) == 2
    assert methods[0].name == "__init__"
    assert methods[1].name == "add"
    assert methods[1].parent_scope == "Calculator"
    assert methods[1].return_type == "int"
    assert methods[1].docstring == "Add two numbers."
    assert "Calculator.add" in res.symbols


# --- 4. Import Extraction ---
def test_import_extraction(parser: ASTParser):
    code = '''
import os
import sys as system
from math import sqrt, pi as PI
from .core.config import Settings
from ..services import llm_service
'''
    res = parser.parse_python_source(code, "imports.py", len(code), code.encode())
    assert res.parsing_status == "success"
    assert len(res.imports) == 5

    imp1 = res.imports[0]
    assert imp1.source == "os"
    assert not imp1.is_from_import

    imp2 = res.imports[1]
    assert imp2.source == "sys"
    assert imp2.alias == "system"

    imp3 = res.imports[2]
    assert imp3.source == "math"
    assert "sqrt" in imp3.imported_names
    assert "pi" in imp3.imported_names

    imp4 = res.imports[3]
    assert imp4.source == ".core.config"
    assert imp4.level == 1
    assert "Settings" in imp4.imported_names

    imp5 = res.imports[4]
    assert imp5.source == "..services"
    assert imp5.level == 2


# --- 5. Nested Function Extraction ---
def test_nested_function_extraction(parser: ASTParser):
    code = '''
def outer_fn(x: int):
    """Outer doc."""
    def inner_fn(y: int):
        """Inner doc."""
        return x + y
    return inner_fn
'''
    res = parser.parse_python_source(code, "nested.py", len(code), code.encode())
    assert res.parsing_status == "success"
    assert len(res.functions) == 2

    outer = res.functions[0]
    assert outer.name == "outer_fn"
    assert not outer.is_nested

    inner = res.functions[1]
    assert inner.name == "inner_fn"
    assert inner.is_nested
    assert inner.parent_scope == "outer_fn"
    assert "outer_fn.inner_fn" in res.symbols


# --- 6. Syntax Error Handling ---
def test_syntax_error_handling(parser: ASTParser):
    bad_code = "def broken_syntax(:\n    return"
    res = parser.parse_python_source(bad_code, "broken.py", len(bad_code), bad_code.encode())
    assert res.parsing_status == "syntax_error"
    assert res.parsing_error is not None
    assert "SyntaxError" in res.parsing_error
    assert res.functions == []


# --- 7. Empty Source File Handling ---
def test_empty_source_file_handling(parser: ASTParser):
    empty_code = "   \n# Just a comment\n\n"
    res = parser.parse_python_source(empty_code, "empty.py", len(empty_code), empty_code.encode())
    assert res.parsing_status == "empty"
    assert res.line_count >= 1
    assert res.functions == []
    assert res.classes == []


# --- 8. Internal Dependency Resolution ---
def test_internal_dependency_resolution():
    file_a = FileIndexResponse(
        file_path="app/main.py",
        language="Python",
        size_bytes=100,
        line_count=10,
        file_hash="hash_a",
        imports=[
            ImportInfo(
                source="app.services.llm_service",
                imported_names=["LLMService"],
                is_from_import=True,
                level=0,
                line_number=1,
                raw_statement="from app.services.llm_service import LLMService",
            )
        ],
    )
    file_b = FileIndexResponse(
        file_path="app/services/llm_service.py",
        language="Python",
        size_bytes=200,
        line_count=20,
        file_hash="hash_b",
    )

    resolver = SymbolResolver([file_a, file_b])
    rels = resolver.resolve_import("app/main.py", file_a.imports[0])

    assert len(rels) == 1
    rel = rels[0]
    assert rel.import_type == "internal"
    assert rel.resolved_target_file == "app/services/llm_service.py"


# --- 9. External Dependency Detection ---
def test_external_dependency_detection():
    file_a = FileIndexResponse(
        file_path="app/main.py",
        language="Python",
        size_bytes=100,
        line_count=10,
        file_hash="hash_a",
        imports=[
            ImportInfo(
                source="fastapi",
                imported_names=["FastAPI"],
                is_from_import=True,
                level=0,
                line_number=1,
                raw_statement="from fastapi import FastAPI",
            ),
            ImportInfo(
                source="os",
                imported_names=["os"],
                is_from_import=False,
                level=0,
                line_number=2,
                raw_statement="import os",
            ),
        ],
    )

    resolver = SymbolResolver([file_a])
    rel1 = resolver.resolve_import("app/main.py", file_a.imports[0])[0]
    rel2 = resolver.resolve_import("app/main.py", file_a.imports[1])[0]

    assert rel1.import_type == "external"
    assert rel1.resolved_target_file is None

    assert rel2.import_type == "external"
    assert rel2.resolved_target_file is None


# --- 10. Circular Dependency Detection ---
def test_circular_dependency_detection():
    # File A imports B, File B imports A
    file_a = FileIndexResponse(
        file_path="a.py",
        language="Python",
        size_bytes=50,
        line_count=5,
        file_hash="h1",
        imports=[ImportInfo(source="b", imported_names=["b_fn"], is_from_import=True, level=0, line_number=1, raw_statement="from b import b_fn")],
    )
    file_b = FileIndexResponse(
        file_path="b.py",
        language="Python",
        size_bytes=50,
        line_count=5,
        file_hash="h2",
        imports=[ImportInfo(source="a", imported_names=["a_fn"], is_from_import=True, level=0, line_number=1, raw_statement="from a import a_fn")],
    )

    analyzer = DependencyAnalyzer([file_a, file_b])
    dep_res = analyzer.analyze_dependencies("test_repo")

    assert len(dep_res.circular_dependencies) == 1
    cycle = dep_res.circular_dependencies[0].cycle
    assert "a.py" in cycle
    assert "b.py" in cycle
    assert cycle[0] == cycle[-1]


# --- 11. File-Level Indexing End-to-End ---
def test_file_level_indexing(test_workspace):
    repo_id, repo_dir = test_workspace

    # Create dummy files
    (repo_dir / "service.py").write_text("def run_job(x: int) -> int:\n    return x * 2\n")
    (repo_dir / "utils.py").write_text("class StringHelper:\n    def clean(self, s: str): return s.strip()\n")

    indexer = CodeIndexer()
    index_res = indexer.index_repository(repo_id)

    assert index_res.repository_id == repo_id
    assert index_res.total_files_indexed == 2
    assert index_res.total_functions >= 1
    assert index_res.total_classes >= 1
    assert "Python" in index_res.indexed_languages


# --- 12. Exclusion of Unnecessary Directories ---
def test_exclusion_of_unnecessary_directories(test_workspace):
    repo_id, repo_dir = test_workspace

    # Valid file
    (repo_dir / "app.py").write_text("print('hello')\n")

    # Files inside directories that MUST be ignored
    (repo_dir / "node_modules").mkdir()
    (repo_dir / "node_modules" / "test.js").write_text("console.log('ignored');")

    (repo_dir / ".git").mkdir()
    (repo_dir / ".git" / "config.py").write_text("x = 1")

    (repo_dir / "venv").mkdir()
    (repo_dir / "venv" / "lib.py").write_text("y = 2")

    indexer = CodeIndexer()
    index_res = indexer.index_repository(repo_id)

    indexed_paths = [f.file_path for f in index_res.files]
    assert "app.py" in indexed_paths
    for p in indexed_paths:
        assert "node_modules" not in p
        assert ".git" not in p
        assert "venv" not in p


# --- 13. Secret and Binary File Exclusion ---
def test_secret_and_binary_file_exclusion(test_workspace):
    repo_id, repo_dir = test_workspace

    (repo_dir / "app.py").write_text("print('app')\n")
    (repo_dir / ".env").write_text("SECRET_KEY=12345\n")
    (repo_dir / ".env.local").write_text("SECRET_KEY=12345\n")
    (repo_dir / "server.key").write_text("-----BEGIN PRIVATE KEY-----\n")
    (repo_dir / "artifact.exe").write_bytes(b"\x00\x01\x02\x03BINARY")

    indexer = CodeIndexer()
    index_res = indexer.index_repository(repo_id)

    indexed_paths = [f.file_path for f in index_res.files]
    assert "app.py" in indexed_paths
    assert ".env" not in indexed_paths
    assert ".env.local" not in indexed_paths
    assert "server.key" not in indexed_paths
    assert "artifact.exe" not in indexed_paths


# --- 14. Invalid Repository ID (404) ---
def test_invalid_repository_id(client: TestClient):
    fake_id = "non-existent-repo-uuid-9999"
    resp = client.post(f"/api/repository/{fake_id}/index")
    assert resp.status_code == 404
    assert "does not exist" in resp.json()["detail"].lower()


# --- 15. Successful Index Retrieval (POST and GET) ---
def test_successful_index_retrieval(client: TestClient, test_workspace):
    repo_id, repo_dir = test_workspace
    (repo_dir / "main.py").write_text("def start(): pass\n")

    # POST to generate index
    post_resp = client.post(f"/api/repository/{repo_id}/index")
    assert post_resp.status_code == 200
    post_data = post_resp.json()
    assert post_data["repository_id"] == repo_id
    assert post_data["total_files_indexed"] == 1

    # GET to retrieve stored index
    get_resp = client.get(f"/api/repository/{repo_id}/index")
    assert get_resp.status_code == 200
    get_data = get_resp.json()
    assert get_data["repository_id"] == repo_id
    assert get_data["total_files_indexed"] == 1


# --- 16. Symbol API (GET /symbols) ---
def test_symbol_api(client: TestClient, test_workspace):
    repo_id, repo_dir = test_workspace
    (repo_dir / "models.py").write_text('''
class UserModel:
    """User DB model."""
    def save(self) -> bool:
        return True

def hash_password(pwd: str) -> str:
    """Hash password helper."""
    return pwd
''')

    resp = client.get(f"/api/repository/{repo_id}/symbols")
    assert resp.status_code == 200
    data = resp.json()

    assert data["repository_id"] == repo_id
    assert data["total_classes"] == 1
    assert data["total_methods"] == 1
    assert data["total_functions"] == 1
    assert data["total_symbols"] == 3

    symbol_names = [s["name"] for s in data["symbols"]]
    assert "UserModel" in symbol_names
    assert "save" in symbol_names
    assert "hash_password" in symbol_names


# --- 17. Dependency API (GET /dependencies) ---
def test_dependency_api(client: TestClient, test_workspace):
    repo_id, repo_dir = test_workspace
    (repo_dir / "service.py").write_text("import os\nfrom helper import do_work\n")
    (repo_dir / "helper.py").write_text("import sys\ndef do_work(): pass\n")

    resp = client.get(f"/api/repository/{repo_id}/dependencies")
    assert resp.status_code == 200
    data = resp.json()

    assert data["repository_id"] == repo_id
    assert "service.py" in data["nodes"]
    assert "helper.py" in data["nodes"]
    assert data["internal_dependencies_count"] == 1
    assert "os" in data["external_dependencies"]
    assert "sys" in data["external_dependencies"]
    assert "service.py" in data["adjacency_list"]
    assert "helper.py" in data["adjacency_list"]["service.py"]

