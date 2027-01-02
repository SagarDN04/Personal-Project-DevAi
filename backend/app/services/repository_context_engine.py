"""Repository Context Engine for DevPilot AI.

Provides grounded, filesystem-verified repository inspection for autonomous
AI agents by reusing CodeIndexer, RepositoryService metadata, and path_safety
guards. Never claims access to files that were not actually read.
"""

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.agents.path_safety import (
    is_symlink_or_reparse_point,
    normalize_relative_target,
    safe_read_bytes,
)
from app.core.config import Settings, get_settings
from app.core.security import ActorContext, RepositoryAuthorizationError, verify_repository_ownership
from app.schemas.repository_schema import is_valid_uuid
from app.services.code_indexer import (
    BINARY_EXTENSIONS,
    CodeIndexer,
    SECRET_EXTENSIONS,
    SECRET_FILE_PATTERNS,
    get_code_indexer,
)
from app.services.workspace_registry import (
    detect_project_root_on_disk,
    resolve_canonical_workspace,
)

logger = logging.getLogger(__name__)

_FASTAPI_ROUTE_RE = re.compile(
    r"@(?P<router>\w+)\.(?P<method>get|post|put|patch|delete|options|head)\(\s*['\"](?P<path>[^'\"]*)['\"]",
    re.IGNORECASE,
)
_FLASK_ROUTE_RE = re.compile(
    r"@(?P<bp>\w+)\.route\(\s*['\"](?P<path>[^'\"]+)['\"](?:[^)]*methods\s*=\s*\[(?P<methods>[^\]]+)\])?",
    re.IGNORECASE,
)
_DJANGO_URL_RE = re.compile(
    r"(?:re_)?path\(\s*['\"](?P<path>[^'\"]*)['\"]",
)
_ROUTER_PREFIX_RE = re.compile(r"APIRouter\([^)]*prefix\s*=\s*['\"](?P<prefix>[^'\"]+)['\"]")
_EXPRESS_ROUTE_RE = re.compile(
    r"\b(?:app|router)\.(?P<method>get|post|put|patch|delete)\(\s*['\"](?P<path>[^'\"]+)['\"]",
    re.IGNORECASE,
)
_SPRING_CLASS_PREFIX_RE = re.compile(r"@RequestMapping\(\s*(?:value\s*=\s*)?['\"](?P<prefix>[^'\"]+)['\"]")
_SPRING_ROUTE_RE = re.compile(
    r"@(?P<verb>Get|Post|Put|Patch|Delete|Request)Mapping\(\s*(?:value\s*=\s*)?['\"](?P<path>[^'\"]*)['\"]",
)
_CSHARP_ROUTE_RE = re.compile(
    r"(?:\[Http(?P<attr>Get|Post|Put|Delete|Patch)(?:\(\s*['\"](?P<apath>[^'\"]*)['\"]\s*\))?\]|\.(?:Map(?P<mverb>Get|Post|Put|Delete|Patch))\(\s*['\"](?P<mpath>[^'\"]+)['\"])",
)
_GO_ROUTE_RE = re.compile(
    r"(?:\.(?P<gmethod>GET|POST|PUT|PATCH|DELETE|HandleFunc)\(\s*['\"](?P<gpath>[^'\"]+)['\"]|http\.HandleFunc\(\s*['\"](?P<hpath>[^'\"]+)['\"])",
)
_LARAVEL_ROUTE_RE = re.compile(
    r"Route::(?P<lmethod>get|post|put|patch|delete|any)\(\s*['\"](?P<lpath>[^'\"]+)['\"]",
    re.IGNORECASE,
)
_SQLALCHEMY_MODEL_RE = re.compile(r"class\s+(?P<name>\w+)\s*\([^)]*\b(?:Base|DeclarativeBase|db\.Model)\b[^)]*\)")
_DJANGO_MODEL_RE = re.compile(r"class\s+(?P<name>\w+)\s*\([^)]*\bmodels\.Model\b[^)]*\)")
_PRISMA_MODEL_RE = re.compile(r"^\s*model\s+(?P<name>\w+)\s*\{", re.MULTILINE)
_JPA_ENTITY_RE = re.compile(r"@Entity(?:\([^)]*\))?\s*(?:@Table\([^)]*\)\s*)?(?:public\s+)?class\s+(?P<name>\w+)")
_EF_DBSET_RE = re.compile(r"DbSet<(?P<name>\w+)>\s+\w+")
_LARAVEL_MODEL_RE = re.compile(r"class\s+(?P<name>\w+)\s+extends\s+(?:Model|Authenticatable)\b")
_GORM_STRUCT_RE = re.compile(r"type\s+(?P<name>\w+)\s+struct\s*\{[^}]*(?:gorm\.Model|`gorm:|`db:)", re.DOTALL)
_SQLALCHEMY_TABLE_RE = re.compile(r"__tablename__\s*=\s*['\"](?P<table>[^'\"]+)['\"]")
_SQLALCHEMY_REL_RE = re.compile(r"(?P<field>\w+)\s*=\s*relationship\(\s*['\"](?P<target>[^'\"]+)['\"]")
_SQLALCHEMY_FK_RE = re.compile(r"(?:ForeignKey|models\.ForeignKey)\(\s*['\"]?(?P<fk>[^'\",)]+)")
_PYDANTIC_SCHEMA_RE = re.compile(r"class\s+(?P<name>\w+)\s*\([^)]*\bBaseModel\b[^)]*\)")
_REACT_COMPONENT_RE = re.compile(
    r"(?:export\s+(?:default\s+)?function\s+(?P<fn>[A-Z]\w*)|export\s+const\s+(?P<const>[A-Z]\w*)\s*(?::|=))"
)
_AUTH_KEYWORDS = (
    "jwt",
    "oauth",
    "bearer",
    "password",
    "bcrypt",
    "passlib",
    "depends(",
    "get_current_user",
    "permission",
    "role",
    "cors",
    "csrf",
)
_PERF_SECURITY_HINTS = (
    ("select *", "Raw SQL wildcard SELECT * detected"),
    ("allow_origins=[\"*\"]", "Permissive CORS allow_origins=[\"*\"] configured"),
    ("allow_origins=['*']", "Permissive CORS allow_origins=['*'] configured"),
    ("check_same_thread", "SQLite check_same_thread configuration present"),
    ("echo=true", "SQLAlchemy echo=True enabled (verbose SQL logging)"),
    ("verify=false", "TLS certificate verification disabled (verify=False)"),
)


class RepositoryAccessError(Exception):
    """Raised when a repository workspace is missing, invalid, or unsafe."""


class RepositoryContextEngine:
    """Grounded repository inspector operating strictly inside isolated workspaces."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        code_indexer: Optional[CodeIndexer] = None,
    ):
        self.settings = settings or get_settings()
        self.code_indexer = code_indexer or CodeIndexer(settings=self.settings)

    def resolve_workspace(
        self,
        repository_id: str,
        actor: Optional[ActorContext] = None,
        workspace_override: Optional[Path] = None,
    ) -> Tuple[Path, Path]:
        """Resolve (workspace_dir, project_root) safely with optional ownership and execution-workspace scoping."""
        if not is_valid_uuid(repository_id):
            raise RepositoryAccessError(f"Invalid repository ID format: '{repository_id}'")

        if actor is not None:
            try:
                verify_repository_ownership(
                    repository_id=repository_id,
                    actor=actor,
                    settings=self.settings,
                    action="resolve_workspace",
                )
            except RepositoryAuthorizationError as exc:
                raise RepositoryAccessError(str(exc)) from exc
            except FileNotFoundError as exc:
                raise RepositoryAccessError(str(exc)) from exc

        ws_root_raw = Path(self.settings.WORKSPACE_DIR)
        if is_symlink_or_reparse_point(ws_root_raw):
            raise RepositoryAccessError("WORKSPACE_DIR is a symlink or reparse point.")

        ws_root = ws_root_raw.resolve()
        repo_base_dir = ws_root / repository_id
        if is_symlink_or_reparse_point(repo_base_dir):
            raise RepositoryAccessError(
                f"Workspace directory '{repository_id}' is a symlink or reparse point."
            )
        if not repo_base_dir.is_dir():
            raise RepositoryAccessError(
                f"Repository workspace '{repository_id}' does not exist."
            )

        if workspace_override is not None:
            raw_ov = Path(workspace_override)
            if is_symlink_or_reparse_point(raw_ov):
                raise RepositoryAccessError("Execution workspace override is a symlink or reparse point.")
            workspace_dir = raw_ov.resolve()
            try:
                workspace_dir.relative_to(repo_base_dir.resolve())
            except ValueError as exc:
                raise RepositoryAccessError(
                    "Execution workspace override escapes repository boundary."
                ) from exc
            if not workspace_dir.is_dir():
                raise RepositoryAccessError("Execution workspace directory does not exist.")
            project_root = detect_project_root_on_disk(workspace_dir, self.settings)
        else:
            try:
                resolution = resolve_canonical_workspace(
                    self.settings, repository_id, reconcile_stale=True
                )
                workspace_dir = resolution.workspace_dir
                project_root = resolution.project_root
            except (PermissionError, FileNotFoundError, ValueError) as exc:
                raise RepositoryAccessError(str(exc)) from exc

        if is_symlink_or_reparse_point(project_root):
            raise RepositoryAccessError("Project root is a symlink or reparse point.")

        return workspace_dir, project_root

    def _is_secret_or_binary(self, rel_path: str) -> bool:
        p = Path(rel_path)
        name = p.name.lower()
        suffix = p.suffix.lower()
        if (
            name in SECRET_FILE_PATTERNS
            or (name.startswith(".env") and name != ".env.example")
        ):
            return True
        if suffix in SECRET_EXTENSIONS or suffix in BINARY_EXTENSIONS:
            return True
        return False

    def _is_ignored_dir_segment(self, name: str) -> bool:
        return (
            name in set(self.settings.IGNORED_DIRS)
            or name in {"executions", "plans", "validations", "_rollback"}
        )

    def list_files(
        self,
        repository_id: str,
        directory: str = "",
        pattern: Optional[str] = None,
        max_entries: int = 300,
        workspace_override: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """List non-ignored workspace files and directories safely."""
        _, project_root = self.resolve_workspace(repository_id, workspace_override=workspace_override)
        search_root = project_root
        base_rel = ""

        if directory and directory.strip() not in {"", "."}:
            norm_dir, parts = normalize_relative_target(
                directory.strip().rstrip("/\\"), error_cls=RepositoryAccessError
            )
            cur = project_root
            for part in parts:
                cur = cur / part
                if is_symlink_or_reparse_point(cur):
                    raise RepositoryAccessError(
                        f"Symlink or reparse point blocked at '{part}'."
                    )
            if not cur.is_dir():
                raise RepositoryAccessError(f"Directory '{norm_dir}' does not exist.")
            search_root = cur
            base_rel = norm_dir

        files: List[str] = []
        directories: List[str] = []
        pattern_lower = pattern.lower().strip() if pattern else None

        for root, dirs, filenames in os.walk(search_root, topdown=True, followlinks=False):
            root_path = Path(root)
            clean_dirs: List[str] = []
            for d in sorted(dirs):
                if self._is_ignored_dir_segment(d):
                    continue
                d_path = root_path / d
                if is_symlink_or_reparse_point(d_path):
                    continue
                clean_dirs.append(d)
                rel_d = (
                    (Path(base_rel) / d_path.relative_to(search_root)).as_posix()
                    if base_rel
                    else d_path.relative_to(search_root).as_posix()
                )
                if not pattern_lower or pattern_lower in rel_d.lower():
                    if len(directories) < max_entries:
                        directories.append(rel_d)
            dirs[:] = clean_dirs

            for fname in sorted(filenames):
                low_fn = fname.lower()
                if low_fn.endswith(".tmp") or low_fn in {
                    "devpilot_analysis.json",
                    "code_index.json",
                    "symbols.json",
                    "dependency_graph.json",
                    "execution_state.json",
                    "manifest.json",
                    ".execution.lock",
                }:
                    continue
                f_path = root_path / fname
                if is_symlink_or_reparse_point(f_path):
                    continue
                rel_f = (
                    (Path(base_rel) / f_path.relative_to(search_root)).as_posix()
                    if base_rel
                    else f_path.relative_to(search_root).as_posix()
                )
                if self._is_secret_or_binary(rel_f):
                    continue
                if pattern_lower and pattern_lower not in rel_f.lower():
                    continue
                files.append(rel_f)
                if len(files) >= max_entries:
                    return {
                        "repository_id": repository_id,
                        "root_name": project_root.name,
                        "directory": base_rel or ".",
                        "directories": directories,
                        "files": files,
                        "truncated": True,
                    }

        return {
            "repository_id": repository_id,
            "root_name": project_root.name,
            "directory": base_rel or ".",
            "directories": directories,
            "files": files,
            "truncated": False,
        }

    def read_file(
        self,
        repository_id: str,
        path: str,
        start_line: int = 1,
        end_line: int = 200,
        workspace_override: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Read a workspace text file safely using path_safety.py."""
        _, project_root = self.resolve_workspace(repository_id, workspace_override=workspace_override)
        norm_rel, _ = normalize_relative_target(path, error_cls=RepositoryAccessError)
        if self._is_secret_or_binary(norm_rel):
            raise RepositoryAccessError(
                f"Access blocked for secret or binary file '{norm_rel}'."
            )

        raw_bytes = safe_read_bytes(
            project_root, norm_rel, error_cls=RepositoryAccessError
        )
        text = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")
        all_lines = text.splitlines()
        total_lines = len(all_lines)

        start = max(1, int(start_line))
        end = min(total_lines, max(start, int(end_line)))
        if end - start + 1 > 400:
            end = start + 399
        excerpt = all_lines[start - 1 : end]

        numbered = "\n".join(
            f"{idx}: {line}" for idx, line in enumerate(excerpt, start=start)
        )
        return {
            "path": norm_rel,
            "total_lines": total_lines,
            "start_line": start if total_lines > 0 else 0,
            "end_line": end if total_lines > 0 else 0,
            "truncated": end < total_lines,
            "content": numbered,
        }

    def search_code(
        self,
        repository_id: str,
        query: str,
        path_prefix: str = "",
        max_results: int = 50,
        workspace_override: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Search workspace source/config files for a query string."""
        if not query or not query.strip():
            raise RepositoryAccessError("Search query cannot be empty.")

        _, project_root = self.resolve_workspace(repository_id, workspace_override=workspace_override)
        listing = self.list_files(repository_id, directory=path_prefix, max_entries=1000, workspace_override=workspace_override)
        q_lower = query.lower()
        matches: List[Dict[str, Any]] = []
        searched_files: List[str] = []

        for rel_path in listing["files"]:
            try:
                raw_bytes = safe_read_bytes(
                    project_root, rel_path, error_cls=RepositoryAccessError
                )
            except Exception:
                continue
            if len(raw_bytes) > 512 * 1024:
                continue
            searched_files.append(rel_path)
            lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
            for idx, line in enumerate(lines, start=1):
                if q_lower in line.lower():
                    matches.append(
                        {
                            "path": rel_path,
                            "line": idx,
                            "text": line.strip()[:220],
                        }
                    )
                    if len(matches) >= max_results:
                        return {
                            "query": query,
                            "matches": matches,
                            "truncated": True,
                            "searched_file_count": len(searched_files),
                        }

        return {
            "query": query,
            "matches": matches,
            "truncated": False,
            "searched_file_count": len(searched_files),
        }

    def inspect_project(
        self,
        repository_id: str,
        workspace_override: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Perform a grounded full-stack inspection of the repository workspace."""
        workspace_dir, project_root = self.resolve_workspace(
            repository_id, workspace_override=workspace_override
        )
        accessed_files: List[str] = []
        accessed_set: Set[str] = set()

        def _mark_accessed(rel_path: str) -> None:
            if rel_path not in accessed_set:
                accessed_set.add(rel_path)
                accessed_files.append(rel_path)

        def _read_text_safe(rel_path: str, max_bytes: int = 256 * 1024) -> Optional[str]:
            if self._is_secret_or_binary(rel_path):
                return None
            try:
                raw = safe_read_bytes(
                    project_root, rel_path, error_cls=RepositoryAccessError
                )
                _mark_accessed(rel_path)
                return raw[:max_bytes].decode("utf-8", errors="replace")
            except Exception:
                return None

        # Load persisted analysis metadata from base repository workspace if available
        ws_root_meta_dir = Path(self.settings.WORKSPACE_DIR).resolve() / repository_id
        analysis_meta: Dict[str, Any] = {}
        meta_path = ws_root_meta_dir / "devpilot_analysis.json"
        if meta_path.is_file() and not is_symlink_or_reparse_point(meta_path):
            try:
                analysis_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                analysis_meta = {}

        # Reuse or generate AST code index, symbols, and dependency graph
        code_index = self.code_indexer.get_index(repository_id)
        if code_index.total_files_indexed == 0:
            code_index = self.code_indexer.index_repository(repository_id)
        symbols = self.code_indexer.get_symbols(repository_id)
        dep_graph = self.code_indexer.get_dependencies(repository_id)

        listing = self.list_files(repository_id, max_entries=500, workspace_override=workspace_override)
        all_files = listing["files"]
        directories = listing["directories"]

        technologies: Set[str] = set(analysis_meta.get("frameworks", []))
        technologies.update(analysis_meta.get("languages", []))
        technologies.update(code_index.indexed_languages)

        api_endpoints: List[Dict[str, str]] = []
        db_models: List[Dict[str, Any]] = []
        schemas: List[Dict[str, str]] = []
        frontend_components: List[Dict[str, str]] = []
        auth_findings: List[Dict[str, str]] = []
        security_performance_notes: List[Dict[str, str]] = []
        test_files: List[str] = []
        config_files: List[str] = []
        doc_snippets: Dict[str, str] = {}

        config_names = {
            "package.json",
            "tsconfig.json",
            "next.config.js",
            "next.config.mjs",
            "next.config.ts",
            "angular.json",
            "vite.config.ts",
            "vite.config.js",
            "requirements.txt",
            "pyproject.toml",
            "setup.py",
            "manage.py",
            "pom.xml",
            "build.gradle",
            "build.gradle.kts",
            "go.mod",
            "composer.json",
            "artisan",
            "Program.cs",
            "Startup.cs",
            "Dockerfile",
            "docker-compose.yml",
            "pytest.ini",
            ".env.example",
        }

        for rel_path in all_files:
            p = Path(rel_path)
            name = p.name
            lower_rel = rel_path.lower()

            if name in config_names or name.endswith(".csproj"):
                config_files.append(rel_path)
            if (
                "test" in lower_rel
                or name.startswith("test_")
                or name.endswith("_test.go")
                or name.endswith("Test.java")
                or name.endswith("Tests.cs")
                or name.endswith("Test.php")
                or ".spec." in name
                or ".test." in name
            ):
                test_files.append(rel_path)

            # Inspect manifests, READMEs, and source files directly from disk
            is_code_or_doc = p.suffix.lower() in {
                ".py",
                ".ts",
                ".tsx",
                ".js",
                ".jsx",
                ".vue",
                ".svelte",
                ".go",
                ".java",
                ".kt",
                ".cs",
                ".csproj",
                ".php",
                ".prisma",
                ".json",
                ".toml",
                ".txt",
                ".md",
                ".yml",
                ".yaml",
                ".xml",
                ".ini",
                ".cfg",
                ".sql",
            } or name in {"Dockerfile", "Makefile", "artisan"}

            if not is_code_or_doc:
                continue

            content = _read_text_safe(rel_path)
            if content is None:
                continue

            if name.lower().startswith("readme") and len(doc_snippets) < 2:
                doc_snippets[rel_path] = "\n".join(content.splitlines()[:35])

            if name == "package.json":
                try:
                    pkg = json.loads(content)
                    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
                    technologies.add("Node.js")
                    for dep_key, label in [
                        ("react", "React"),
                        ("next", "Next.js"),
                        ("vue", "Vue"),
                        ("@angular/core", "Angular"),
                        ("vite", "Vite"),
                        ("typescript", "TypeScript"),
                        ("axios", "Axios"),
                        ("tailwindcss", "Tailwind CSS"),
                        ("express", "Express"),
                        ("@nestjs/core", "NestJS"),
                        ("prisma", "Prisma"),
                        ("mongoose", "Mongoose"),
                        ("vitest", "Vitest"),
                        ("jest", "Jest"),
                    ]:
                        if dep_key in deps:
                            technologies.add(label)
                except Exception:
                    pass
            elif name in {"requirements.txt", "pyproject.toml"}:
                c_low = content.lower()
                technologies.add("Python")
                for dep_key, label in [
                    ("fastapi", "FastAPI"),
                    ("django", "Django"),
                    ("flask", "Flask"),
                    ("sqlalchemy", "SQLAlchemy"),
                    ("pydantic", "Pydantic"),
                    ("pytest", "pytest"),
                    ("uvicorn", "Uvicorn"),
                    ("sqlite", "SQLite"),
                    ("passlib", "Passlib"),
                    ("pyjwt", "PyJWT"),
                    ("python-jose", "python-jose"),
                    ("alembic", "Alembic"),
                ]:
                    if dep_key in c_low:
                        technologies.add(label)
            elif name == "go.mod":
                technologies.add("Go")
                if "gin-gonic/gin" in content.lower():
                    technologies.add("Gin")
                if "labstack/echo" in content.lower():
                    technologies.add("Echo")
            elif name in {"pom.xml", "build.gradle", "build.gradle.kts"}:
                technologies.add("Java")
                if "spring-boot" in content.lower() or "springframework" in content.lower():
                    technologies.add("Spring Boot")
            elif name.endswith(".csproj"):
                technologies.update({"C#", ".NET"})
                if "aspnetcore" in content.lower() or "net.sdk.web" in content.lower():
                    technologies.add("ASP.NET Core")
                if "entityframeworkcore" in content.lower():
                    technologies.add("Entity Framework Core")
            elif name == "composer.json":
                technologies.add("PHP")
                if "laravel/framework" in content.lower():
                    technologies.add("Laravel")
            elif name == "angular.json":
                technologies.add("Angular")
            elif name.startswith("next.config"):
                technologies.add("Next.js")

            # Extract API routes across stacks
            if p.suffix.lower() == ".py":
                prefix_match = _ROUTER_PREFIX_RE.search(content)
                router_prefix = prefix_match.group("prefix") if prefix_match else ""
                for m in _FASTAPI_ROUTE_RE.finditer(content):
                    raw_path = m.group("path")
                    full_path = f"{router_prefix}{raw_path}" if (router_prefix and not raw_path.startswith(router_prefix)) else (raw_path or "/")
                    api_endpoints.append({"method": m.group("method").upper(), "path": full_path, "file": rel_path})
                for m in _FLASK_ROUTE_RE.finditer(content):
                    methods = (m.group("methods") or "GET").replace("'", "").replace('"', "")
                    api_endpoints.append({"method": methods.upper(), "path": m.group("path"), "file": rel_path})
                if p.name == "urls.py":
                    for m in _DJANGO_URL_RE.finditer(content):
                        api_endpoints.append({"method": "DJANGO_URL", "path": "/" + m.group("path").lstrip("/"), "file": rel_path})
            elif p.suffix.lower() in {".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}:
                for m in _EXPRESS_ROUTE_RE.finditer(content):
                    api_endpoints.append({"method": m.group("method").upper(), "path": m.group("path"), "file": rel_path})
                # Next.js App Router API / Pages API convention
                norm_l = rel_path.lower()
                if "/api/" in f"/{norm_l}" and p.stem in {"route", "index"} or "/pages/api/" in f"/{norm_l}":
                    api_endpoints.append({"method": "NEXT_API", "path": rel_path, "file": rel_path})
            elif p.suffix.lower() in {".java", ".kt"}:
                cls_pref_m = _SPRING_CLASS_PREFIX_RE.search(content)
                cls_pref = cls_pref_m.group("prefix") if cls_pref_m else ""
                for m in _SPRING_ROUTE_RE.finditer(content):
                    sub = m.group("path")
                    full_p = f"{cls_pref.rstrip('/')}/{sub.lstrip('/')}" if cls_pref else (sub or "/")
                    api_endpoints.append({"method": m.group("verb").upper(), "path": full_p, "file": rel_path})
            elif p.suffix.lower() == ".cs":
                for m in _CSHARP_ROUTE_RE.finditer(content):
                    method = (m.group("attr") or m.group("mverb") or "GET").upper()
                    rpath = m.group("apath") or m.group("mpath") or "/"
                    api_endpoints.append({"method": method, "path": rpath, "file": rel_path})
            elif p.suffix.lower() == ".go":
                for m in _GO_ROUTE_RE.finditer(content):
                    gmethod = (m.group("gmethod") or "ANY").upper()
                    gpath = m.group("gpath") or m.group("hpath") or "/"
                    api_endpoints.append({"method": gmethod, "path": gpath, "file": rel_path})
            elif p.suffix.lower() == ".php":
                for m in _LARAVEL_ROUTE_RE.finditer(content):
                    api_endpoints.append({"method": m.group("lmethod").upper(), "path": m.group("lpath"), "file": rel_path})

            # Extract database models across stacks
            if "sqlite" in content.lower():
                technologies.add("SQLite")
            if "sqlalchemy" in content.lower():
                technologies.add("SQLAlchemy")

            for m in _SQLALCHEMY_MODEL_RE.finditer(content):
                tbl = _SQLALCHEMY_TABLE_RE.search(content)
                rels = [f"{r.group('field')} -> {r.group('target')}" for r in _SQLALCHEMY_REL_RE.finditer(content)]
                fks = [fk.group("fk") for fk in _SQLALCHEMY_FK_RE.finditer(content)]
                db_models.append({"name": m.group("name"), "orm": "SQLAlchemy", "table": tbl.group("table") if tbl else None, "relationships": rels, "foreign_keys": fks, "file": rel_path})
            for m in _DJANGO_MODEL_RE.finditer(content):
                fks = [fk.group("fk") for fk in _SQLALCHEMY_FK_RE.finditer(content)]
                db_models.append({"name": m.group("name"), "orm": "DjangoORM", "table": None, "relationships": [], "foreign_keys": fks, "file": rel_path})
            for m in _PRISMA_MODEL_RE.finditer(content):
                technologies.add("Prisma")
                db_models.append({"name": m.group("name"), "orm": "Prisma", "table": None, "relationships": [], "foreign_keys": [], "file": rel_path})
            for m in _JPA_ENTITY_RE.finditer(content):
                db_models.append({"name": m.group("name"), "orm": "JPA", "table": None, "relationships": [], "foreign_keys": [], "file": rel_path})
            for m in _EF_DBSET_RE.finditer(content):
                db_models.append({"name": m.group("name"), "orm": "EntityFramework", "table": None, "relationships": [], "foreign_keys": [], "file": rel_path})
            for m in _GORM_STRUCT_RE.finditer(content):
                db_models.append({"name": m.group("name"), "orm": "GoStruct", "table": None, "relationships": [], "foreign_keys": [], "file": rel_path})
            for m in _LARAVEL_MODEL_RE.finditer(content):
                db_models.append({"name": m.group("name"), "orm": "Eloquent", "table": None, "relationships": [], "foreign_keys": [], "file": rel_path})

            # Extract Pydantic schemas
            for m in _PYDANTIC_SCHEMA_RE.finditer(content):
                schemas.append({"name": m.group("name"), "file": rel_path})

            # Extract React components
            if p.suffix.lower() in {".tsx", ".jsx"}:
                for m in _REACT_COMPONENT_RE.finditer(content):
                    comp = m.group("fn") or m.group("const")
                    if comp:
                        frontend_components.append({"name": comp, "file": rel_path})

            # Auth & security/performance signals
            c_lower = content.lower()
            matched_auth = [kw for kw in _AUTH_KEYWORDS if kw in c_lower]
            if matched_auth:
                auth_findings.append(
                    {"file": rel_path, "signals": ", ".join(matched_auth[:5])}
                )

            for needle, note in _PERF_SECURITY_HINTS:
                if needle in c_lower:
                    security_performance_notes.append({"file": rel_path, "note": note})

        return {
            "repository_id": repository_id,
            "repository_name": analysis_meta.get("repository_name") or project_root.name,
            "project_root_name": project_root.name,
            "directories": directories[:100],
            "files": all_files,
            "total_files": len(all_files),
            "technologies": sorted(technologies),
            "config_files": config_files,
            "test_files": test_files,
            "api_endpoints": api_endpoints[:80],
            "database_models": db_models[:40],
            "schemas": schemas[:60],
            "frontend_components": frontend_components[:60],
            "auth_findings": auth_findings[:30],
            "security_performance_notes": security_performance_notes[:30],
            "doc_snippets": doc_snippets,
            "ast_summary": {
                "total_files_indexed": code_index.total_files_indexed,
                "total_lines_of_code": code_index.total_lines_of_code,
                "total_functions": code_index.total_functions,
                "total_classes": code_index.total_classes,
                "total_methods": code_index.total_methods,
                "total_symbols": symbols.total_symbols,
                "dependency_edges": dep_graph.internal_dependencies_count,
                "external_dependencies": dep_graph.external_dependencies[:30],
                "circular_dependencies": [c.model_dump() for c in dep_graph.circular_dependencies],
            },
            "accessed_files": accessed_files,
        }

    def inspect_dependencies(
        self, repository_id: str, workspace_override: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Inspect internal module dependencies and multi-stack manifest dependencies."""
        data = self.inspect_project(repository_id, workspace_override=workspace_override)
        dep_graph = self.code_indexer.get_dependencies(repository_id)
        return {
            "repository_id": repository_id,
            "technologies": data["technologies"],
            "config_files": data["config_files"],
            "internal_dependencies_count": dep_graph.internal_dependencies_count,
            "adjacency_list": dep_graph.adjacency_list,
            "external_dependencies": dep_graph.external_dependencies,
            "circular_dependencies": [c.model_dump() for c in dep_graph.circular_dependencies],
            "accessed_files": data["accessed_files"],
        }

    def inspect_api(
        self, repository_id: str, workspace_override: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Inspect discovered API routes, frameworks, and schemas across stacks."""
        data = self.inspect_project(repository_id, workspace_override=workspace_override)
        return {
            "repository_id": repository_id,
            "technologies": data["technologies"],
            "api_endpoints": data["api_endpoints"],
            "schemas": data["schemas"],
            "accessed_files": data["accessed_files"],
        }

    def inspect_database(
        self, repository_id: str, workspace_override: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Inspect discovered database models, tables, relationships, and foreign keys."""
        data = self.inspect_project(repository_id, workspace_override=workspace_override)
        return {
            "repository_id": repository_id,
            "technologies": data["technologies"],
            "database_models": data["database_models"],
            "schemas": data["schemas"],
            "accessed_files": data["accessed_files"],
        }


_context_engine_instance: Optional[RepositoryContextEngine] = None


def get_repository_context_engine() -> RepositoryContextEngine:
    """FastAPI dependency provider for RepositoryContextEngine."""
    global _context_engine_instance
    if _context_engine_instance is None:
        _context_engine_instance = RepositoryContextEngine()
    return _context_engine_instance
