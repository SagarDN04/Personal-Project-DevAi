"""Repository Analysis Service for DevPilot AI.

Handles secure ZIP validation, safe archive extraction (Zip Slip & Zip Bomb defense),
deep repository structure scanning, language and framework detection,
and AI-powered project summarization via Groq.
"""

import inspect
import io
import json
import logging
import os
import shutil
import stat
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from fastapi import Depends

from app.agents.path_safety import (
    is_symlink_or_reparse_point,
    normalize_relative_target,
    safe_read_bytes,
    safe_write_bytes,
)
from app.core.config import Settings, get_settings
from app.core.database import LOCAL_WORKSPACE_USER_ID, get_db_session
from app.core.security import ActorContext, RepositoryAuthorizationError, verify_repository_ownership
from app.models.entities import OrganizationMember, RepositoryRecord, User
from app.schemas.repository_schema import BulkDeleteResponse, BulkDeleteResult, is_valid_uuid
from app.services.llm_service import LLMService, get_llm_service
from app.services.workspace_registry import (
    register_workspace_entry,
    unregister_workspace_entry,
    validate_empty_local_directory_target,
)

logger = logging.getLogger(__name__)

# Extension to language mappings
LANGUAGE_EXTENSION_MAP: Dict[str, str] = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sass": "CSS",
    ".less": "CSS",
    ".java": "Java",
    ".go": "Go",
    ".rs": "Rust",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".c": "C",
    ".h": "C/C++ Header",
    ".hpp": "C++ Header",
    ".cs": "C#",
    ".php": "PHP",
    ".rb": "Ruby",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".swift": "Swift",
    ".sql": "SQL",
    ".sh": "Shell",
    ".bash": "Shell",
    ".ps1": "PowerShell",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".xml": "XML",
    ".md": "Markdown",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".razor": "C#",
}

# Framework signatures in configuration / package files
FRAMEWORK_SIGNATURES: Dict[str, List[Tuple[str, str]]] = {
    "package.json": [
        ("react", "React"),
        ("react-dom", "React"),
        ("vite", "Vite"),
        ("next", "Next.js"),
        ("vue", "Vue"),
        ("nuxt", "Nuxt"),
        ("@angular/core", "Angular"),
        ("svelte", "Svelte"),
        ("express", "Express"),
        ("@nestjs/core", "NestJS"),
        ("fastify", "Fastify"),
        ("tailwindcss", "Tailwind CSS"),
        ("bootstrap", "Bootstrap"),
        ("redux", "Redux"),
        ("@reduxjs/toolkit", "Redux Toolkit"),
        ("zustand", "Zustand"),
        ("prisma", "Prisma"),
        ("@prisma/client", "Prisma"),
        ("graphql", "GraphQL"),
        ("jest", "Jest"),
        ("vitest", "Vitest"),
        ("typescript", "TypeScript"),
        ("webpack", "Webpack"),
        ("electron", "Electron"),
    ],
    "python": [
        ("fastapi", "FastAPI"),
        ("flask", "Flask"),
        ("django", "Django"),
        ("uvicorn", "Uvicorn"),
        ("sqlalchemy", "SQLAlchemy"),
        ("pydantic", "Pydantic"),
        ("pytest", "Pytest"),
        ("celery", "Celery"),
        ("streamlit", "Streamlit"),
        ("langchain", "LangChain"),
        ("langgraph", "LangGraph"),
        ("torch", "PyTorch"),
        ("tensorflow", "TensorFlow"),
        ("pandas", "Pandas"),
        ("numpy", "NumPy"),
    ],
    "pom.xml": [
        ("spring-boot", "Spring Boot"),
        ("spring-cloud", "Spring Cloud"),
        ("quarkus", "Quarkus"),
        ("micronaut", "Micronaut"),
    ],
    "Cargo.toml": [
        ("actix-web", "Actix Web"),
        ("axum", "Axum"),
        ("tokio", "Tokio"),
        ("rocket", "Rocket"),
    ],
    "go.mod": [
        ("gin-gonic/gin", "Gin"),
        ("gofiber/fiber", "Fiber"),
        ("echo", "Echo"),
    ],
}

# Key candidate entry points and configuration files
IMPORTANT_FILE_NAMES: Set[str] = {
    "package.json",
    "tsconfig.json",
    "vite.config.ts",
    "vite.config.js",
    "webpack.config.js",
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "Pipfile",
    "pom.xml",
    "build.gradle",
    "Cargo.toml",
    "go.mod",
    "composer.json",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "README.md",
    "LICENSE",
    ".env.example",
}

ENTRYPOINT_RELATIVE_PATHS: Set[str] = {
    "src/App.tsx",
    "src/App.jsx",
    "src/App.js",
    "src/main.tsx",
    "src/main.jsx",
    "src/main.js",
    "src/index.tsx",
    "src/index.jsx",
    "src/index.js",
    "src/index.ts",
    "index.html",
    "index.js",
    "main.py",
    "app/main.py",
    "src/main.py",
    "manage.py",
    "app.py",
    "server.js",
}


class RepositorySecurityError(Exception):
    """Raised when an uploaded repository archive violates security policies."""
    pass


class RepositoryService:
    """Service handling repository extraction, security sandboxing, structural scanning, and AI analysis."""

    def __init__(self, settings: Optional[Settings] = None, llm_service: Optional[LLMService] = None):
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service()

    def validate_zip_content(self, filename: str, content: bytes) -> None:
        """Validate ZIP file extension, magic headers, and size constraints."""
        if not filename.lower().endswith(".zip"):
            raise ValueError(f"Invalid file format for '{filename}'. Only .zip archives are supported.")

        if len(content) == 0:
            raise ValueError("Uploaded archive file is empty.")

        if len(content) > self.settings.MAX_UPLOAD_SIZE_BYTES:
            max_mb = self.settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)
            raise ValueError(f"Uploaded file exceeds maximum allowable size of {max_mb} MB.")

        # Check standard ZIP file magic signatures (PK\x03\x04 or PK\x05\x06)
        if not content.startswith(b"PK"):
            raise ValueError("Uploaded file does not have a valid ZIP archive signature.")

        # Validate with zipfile engine
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                bad_file = zf.testzip()
                if bad_file:
                    raise ValueError(f"Corrupted entry encountered in ZIP archive: '{bad_file}'")
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Malformed or corrupt ZIP archive: {str(exc)}") from exc

    def safe_extract_zip(self, content: bytes, destination_dir: Path) -> Path:
        """Safely extract ZIP contents defending against Zip Slip, bombs, and directory traversal.

        Args:
            content: Raw byte contents of the ZIP archive.
            destination_dir: Isolated target directory.

        Returns:
            The resolved project root directory inside the extraction workspace.
        """
        destination_dir = destination_dir.resolve()
        destination_dir.mkdir(parents=True, exist_ok=True)

        ignored_dir_names = set(self.settings.IGNORED_DIRS)
        total_uncompressed_size = 0

        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            members = zf.infolist()
            if not members:
                raise ValueError("ZIP archive contains no entries.")

            for member in members:
                norm_name = member.filename.replace("\\", "/").strip()

                # Defense against path traversal (Zip Slip)
                if norm_name.startswith("/") or ".." in norm_name.split("/"):
                    raise RepositorySecurityError(
                        f"Malicious archive entry detected attempting path traversal: '{member.filename}'"
                    )

                # Defense against Zip Bomb (decompression bomb)
                total_uncompressed_size += member.file_size
                if total_uncompressed_size > self.settings.MAX_EXTRACTED_SIZE_BYTES:
                    max_extracted_mb = self.settings.MAX_EXTRACTED_SIZE_BYTES // (1024 * 1024)
                    raise RepositorySecurityError(
                        f"Uncompressed archive exceeds safety extraction limit of {max_extracted_mb} MB."
                    )

                # Skip extraction of unwanted heavy folders (node_modules, .git, venv)
                path_parts = Path(norm_name).parts
                if any(part in ignored_dir_names for part in path_parts):
                    logger.debug("Skipping extraction of ignored path: %s", norm_name)
                    continue

                target_path = (destination_dir / norm_name).resolve()

                # Verify target path is strictly within destination directory
                try:
                    target_path.relative_to(destination_dir)
                except ValueError as exc:
                    raise RepositorySecurityError(
                        f"Zip Slip attempt detected for member: '{member.filename}'"
                    ) from exc

                # Extract file or create directory
                if member.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                else:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(target_path, "wb") as dst:
                        shutil.copyfileobj(src, dst)

        # Detect if the project was wrapped in a single top-level directory
        extracted_items = [p for p in destination_dir.iterdir() if p.name not in ignored_dir_names]
        if len(extracted_items) == 1 and extracted_items[0].is_dir():
            project_root = extracted_items[0]
            logger.info("Detected single top-level folder in archive: '%s'", project_root.name)
        else:
            project_root = destination_dir

        return project_root

    def scan_repository(self, project_root: Path) -> Dict[str, Any]:
        """Perform recursive structural inspection of project directory.

        Detects programming languages, frameworks, important files, and file tree.
        """
        project_root = project_root.resolve()
        ignored_dirs = set(self.settings.IGNORED_DIRS)

        language_counts: Dict[str, int] = {}
        language_bytes: Dict[str, int] = {}
        important_files: List[str] = []
        all_relative_files: List[str] = []
        tree_lines: List[str] = [f"{project_root.name}/"]
        dir_count = 0
        file_count = 0

        # Scan filesystem (preserve safe hidden config dirs/files like .github, .gitignore, .env.example)
        secret_dotfiles = {
            ".env",
            ".env.local",
            ".env.development",
            ".env.staging",
            ".env.production",
            ".env.test",
            "id_rsa",
            "id_ed25519",
        }
        secret_exts = {".pem", ".key", ".secret", ".p12", ".pfx", ".crt", ".cer"}
        for root, dirs, files in os.walk(project_root, followlinks=False):
            # Prune ignored directories and symlinks in-place so os.walk does not recurse into them
            dirs[:] = [
                d
                for d in dirs
                if d not in ignored_dirs
                and not is_symlink_or_reparse_point(Path(root) / d)
            ]
            dir_count += len(dirs)

            rel_root = Path(root).relative_to(project_root)
            depth = len(rel_root.parts)

            for file in files:
                file_path = Path(root) / file
                if is_symlink_or_reparse_point(file_path):
                    continue
                fn_low = file.lower()
                if fn_low.endswith(".tmp"):
                    continue
                if fn_low not in {".env.example", ".env.sample", ".env.template"}:
                    if fn_low in secret_dotfiles or fn_low.startswith(".env"):
                        continue
                    if file_path.suffix.lower() in secret_exts:
                        continue

                rel_file_path = (rel_root / file).as_posix()
                if rel_file_path.startswith("./"):
                    rel_file_path = rel_file_path[2:]

                file_count += 1
                all_relative_files.append(rel_file_path)

                # Record file size & language
                try:
                    file_size = file_path.stat().st_size
                except OSError:
                    file_size = 0

                ext = file_path.suffix.lower()
                lang = LANGUAGE_EXTENSION_MAP.get(ext)
                if lang:
                    language_counts[lang] = language_counts.get(lang, 0) + 1
                    language_bytes[lang] = language_bytes.get(lang, 0) + file_size

                # Check for important files / entrypoints
                if file in IMPORTANT_FILE_NAMES or rel_file_path in ENTRYPOINT_RELATIVE_PATHS:
                    if rel_file_path not in important_files:
                        important_files.append(rel_file_path)

                # Add to tree lines if depth is reasonable (< 5)
                if depth < 4 and len(tree_lines) < 80:
                    indent = "  " * (depth + 1)
                    tree_lines.append(f"{indent}├── {file}")

        # Detect frameworks and libraries
        frameworks = self._detect_frameworks(project_root, all_relative_files)

        # Sort and rank detected programming languages
        # Prioritize core programming languages over markup/config
        config_markup_langs = {"JSON", "YAML", "Markdown", "XML", "Shell", "PowerShell"}
        code_langs = [l for l, _ in sorted(language_bytes.items(), key=lambda x: x[1], reverse=True) if l not in config_markup_langs]
        other_langs = [l for l, _ in sorted(language_bytes.items(), key=lambda x: x[1], reverse=True) if l in config_markup_langs]

        final_languages = code_langs if code_langs else other_langs

        # If TypeScript or JavaScript with React is detected, ensure language list reflects it cleanly
        if "React" in frameworks and "TypeScript" in language_counts and "TypeScript" not in final_languages:
            final_languages.insert(0, "TypeScript")

        # Sort important files so config manifests and entry points come first
        important_files.sort(key=lambda f: (0 if "package.json" in f or "requirements.txt" in f else 1, f))

        return {
            "repository_name": project_root.name,
            "languages": final_languages[:5],
            "frameworks": frameworks,
            "important_files": important_files,
            "file_count": file_count,
            "directory_count": dir_count,
            "file_tree": "\n".join(tree_lines[:60]),
            "all_files": all_relative_files[:100],
        }

    def _detect_frameworks(self, project_root: Path, all_files: List[str]) -> List[str]:
        """Inspect manifests, dependency lockfiles, and configuration files to detect frameworks."""
        detected: Set[str] = set()

        # 1. Check JavaScript / TypeScript (package.json)
        pkg_json_path = project_root / "package.json"
        if pkg_json_path.exists():
            try:
                with open(pkg_json_path, "r", encoding="utf-8") as f:
                    pkg_data = json.load(f)
                    deps = {**pkg_data.get("dependencies", {}), **pkg_data.get("devDependencies", {})}
                    for pkg_key, framework_name in FRAMEWORK_SIGNATURES["package.json"]:
                        if pkg_key in deps:
                            detected.add(framework_name)
            except Exception as exc:
                logger.warning("Failed to parse package.json: %s", exc)

        # 2. Check Python (requirements.txt, pyproject.toml, Pipfile)
        py_files = ["requirements.txt", "pyproject.toml", "Pipfile", "setup.py"]
        for py_file in py_files:
            file_path = project_root / py_file
            if file_path.exists():
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore").lower()
                    for pkg_key, framework_name in FRAMEWORK_SIGNATURES["python"]:
                        if pkg_key in content:
                            detected.add(framework_name)
                except Exception as exc:
                    logger.warning("Failed to inspect %s: %s", py_file, exc)

        # 3. Check Java (pom.xml)
        pom_path = project_root / "pom.xml"
        if pom_path.exists():
            try:
                content = pom_path.read_text(encoding="utf-8", errors="ignore").lower()
                for sig, framework_name in FRAMEWORK_SIGNATURES["pom.xml"]:
                    if sig in content:
                        detected.add(framework_name)
            except Exception as exc:
                logger.warning("Failed to inspect pom.xml: %s", exc)

        # 4. Check Rust (Cargo.toml)
        cargo_path = project_root / "Cargo.toml"
        if cargo_path.exists():
            try:
                content = cargo_path.read_text(encoding="utf-8", errors="ignore").lower()
                for sig, framework_name in FRAMEWORK_SIGNATURES["Cargo.toml"]:
                    if sig in content:
                        detected.add(framework_name)
            except Exception as exc:
                logger.warning("Failed to inspect Cargo.toml: %s", exc)

        # 5. Check Go (go.mod)
        go_mod_path = project_root / "go.mod"
        if go_mod_path.exists():
            try:
                content = go_mod_path.read_text(encoding="utf-8", errors="ignore").lower()
                for sig, framework_name in FRAMEWORK_SIGNATURES["go.mod"]:
                    if sig in content:
                        detected.add(framework_name)
                if not detected.intersection({"Gin", "Fiber", "Echo"}):
                    detected.add("Go Modules")
            except Exception as exc:
                logger.warning("Failed to inspect go.mod: %s", exc)

        # 6. Check Java Gradle (build.gradle / build.gradle.kts)
        for gradle_name in ("build.gradle", "build.gradle.kts"):
            gf = project_root / gradle_name
            if gf.is_file():
                try:
                    content = gf.read_text(encoding="utf-8", errors="ignore").lower()
                    if "spring-boot" in content or "org.springframework.boot" in content:
                        detected.add("Spring Boot")
                except Exception:
                    pass

        # 7. Check PHP / Laravel (composer.json / artisan)
        composer = project_root / "composer.json"
        if composer.is_file():
            try:
                content = composer.read_text(encoding="utf-8", errors="ignore").lower()
                if "laravel/framework" in content:
                    detected.add("Laravel")
                if "symfony/" in content:
                    detected.add("Symfony")
            except Exception:
                pass
        if (project_root / "artisan").is_file():
            detected.add("Laravel")

        # 8. Check C# / .NET (*.csproj, Program.cs)
        for csproj in project_root.rglob("*.csproj"):
            if csproj.is_file() and not is_symlink_or_reparse_point(csproj):
                detected.add(".NET")
                try:
                    c_low = csproj.read_text(encoding="utf-8", errors="ignore").lower()
                    if "microsoft.aspnetcore" in c_low or "microsoft.net.sdk.web" in c_low:
                        detected.add("ASP.NET Core")
                    if "entityframeworkcore" in c_low:
                        detected.add("Entity Framework Core")
                except Exception:
                    pass
                break

        # 9. Next.js / Angular / Django config file hints
        if any((project_root / n).is_file() for n in ("next.config.js", "next.config.mjs", "next.config.ts")):
            detected.add("Next.js")
        if (project_root / "angular.json").is_file():
            detected.add("Angular")
        if (project_root / "manage.py").is_file():
            try:
                m_text = (project_root / "manage.py").read_text(encoding="utf-8", errors="ignore").lower()
                if "django" in m_text:
                    detected.add("Django")
            except Exception:
                pass

        return sorted(list(detected))

    def generate_ai_summary(
        self,
        scan_data: Dict[str, Any],
        project_root: Path,
    ) -> Tuple[str, Dict[str, Any]]:
        """Generate an executive summary and architectural breakdown using Groq LLM.

        Falls back gracefully to a heuristic summary if Groq is not configured or fails.
        """
        repo_name = scan_data["repository_name"]
        languages = ", ".join(scan_data["languages"]) or "Unknown"
        frameworks = ", ".join(scan_data["frameworks"]) or "None identified"
        important_files = ", ".join(scan_data["important_files"]) or "None"
        file_tree = scan_data.get("file_tree", "")

        # Read README snippet if available for rich context
        readme_snippet = ""
        for candidate in ["README.md", "readme.md", "README.txt"]:
            readme_path = project_root / candidate
            if readme_path.exists():
                try:
                    lines = readme_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    readme_snippet = "\n".join(lines[:40])
                    break
                except Exception:
                    pass

        # Prepare AI prompt
        system_prompt = (
            "You are DevPilot AI's Repository Analysis Agent. "
            "Analyze the provided software codebase structure and generate an executive summary. "
            "Identify the project's purpose, technologies, key architectural components, and entry points. "
            "Keep the summary clear, professional, and concise (under 250 words)."
        )

        user_prompt = (
            f"Repository Name: {repo_name}\n"
            f"Detected Languages: {languages}\n"
            f"Detected Frameworks: {frameworks}\n"
            f"Key Files: {important_files}\n"
            f"Directory Structure Preview:\n{file_tree}\n"
        )
        if readme_snippet:
            user_prompt += f"\nREADME Preview:\n{readme_snippet}\n"

        user_prompt += "\nPlease provide a concise summary of this codebase, its primary purpose, and its architectural layout."

        # Attempt Groq inference if configured
        if self.settings.is_groq_configured:
            try:
                ai_response = self.llm_service.generate_response(
                    prompt=user_prompt,
                    system_prompt=system_prompt,
                )
                overview = {
                    "purpose": f"Software engineering repository built with {languages}.",
                    "technologies": scan_data["frameworks"] + scan_data["languages"],
                    "important_modules": scan_data["important_files"][:5],
                    "ai_generated": True,
                }
                return ai_response, overview
            except Exception as exc:
                logger.warning("Groq AI summarization encountered an issue: %s. Falling back to local summary.", exc)

        # Fallback heuristic summary
        if scan_data.get("file_count", 0) == 0:
            fallback_summary = (
                f"DevPilot AI initialized an empty project workspace for '{repo_name}'. "
                "Use the Planning Council or AI Assistant to scaffold and build this project from your instructions."
            )
            overview = {
                "purpose": f"Empty greenfield project workspace '{repo_name}' ready for development.",
                "technologies": [],
                "important_modules": [],
                "ai_generated": False,
            }
            return fallback_summary, overview

        fallback_summary = (
            f"DevPilot AI Repository Analysis for '{repo_name}': "
            f"This project is primarily developed in {languages}. "
            f"The application leverages {frameworks if scan_data['frameworks'] else 'standard modular libraries'}. "
            f"Key structural entry points and manifests include {important_files} across "
            f"{scan_data['file_count']} files."
        )
        overview = {
            "purpose": f"Project '{repo_name}' constructed using {languages}.",
            "technologies": scan_data["frameworks"] + scan_data["languages"],
            "important_modules": scan_data["important_files"][:5],
            "ai_generated": False,
        }
        return fallback_summary, overview

    def _cleanup_failed_workspace(self, workspace_dir: Path) -> None:
        """Remove an incomplete workspace directory after a failed ingestion."""
        try:
            if os.path.lexists(workspace_dir) and not is_symlink_or_reparse_point(workspace_dir):
                self._safe_remove_directory(workspace_dir)
        except Exception as cleanup_exc:
            logger.warning(
                "Failed to clean up incomplete workspace '%s': %s",
                workspace_dir,
                cleanup_exc,
            )

    @staticmethod
    def _sanitize_folder_name(folder_name: str) -> str:
        """Validate and sanitize a user-selected folder display name."""
        if not isinstance(folder_name, str):
            raise RepositorySecurityError("Folder name must be a string.")
        cleaned = folder_name.strip()
        if not cleaned or cleaned in {".", ".."}:
            raise RepositorySecurityError("Invalid folder name.")
        if (
            "\x00" in cleaned
            or "\r" in cleaned
            or "\n" in cleaned
            or "/" in cleaned
            or "\\" in cleaned
            or ":" in cleaned
            or ".." in cleaned
            or cleaned.endswith(".")
        ):
            raise RepositorySecurityError(
                f"Illegal characters or path syntax in folder name: '{folder_name}'."
            )
        return cleaned

    def safe_import_folder(
        self,
        folder_name: str,
        file_entries: List[Tuple[str, bytes]],
        destination_dir: Path,
    ) -> Tuple[Path, str]:
        """Safely write uploaded local folder files into an isolated workspace."""
        project_root, clean_name, _metrics = self.safe_import_folder_with_metrics(
            folder_name=folder_name,
            file_entries=file_entries,
            destination_dir=destination_dir,
        )
        return project_root, clean_name

    def safe_import_folder_with_metrics(
        self,
        folder_name: str,
        file_entries: List[Tuple[str, bytes]],
        destination_dir: Path,
        *,
        client_skipped_count: int = 0,
    ) -> Tuple[Path, str, Dict[str, Any]]:
        """Safely write uploaded local folder files into an isolated workspace with detailed counts.

        Validates relative paths via path_safety.py, blocks path traversal,
        absolute paths, symlinks/reparse points, enforces limits, excludes
        ignored dirs/genuine secrets, and refuses to report success if files were
        provided/excluded yet 0 eligible files were persisted.
        """
        clean_folder_name = self._sanitize_folder_name(folder_name)

        workspace_root = Path(self.settings.WORKSPACE_DIR).resolve()
        if is_symlink_or_reparse_point(workspace_root):
            raise RepositorySecurityError(
                f"Workspace root directory is a symlink or reparse point: '{workspace_root}'"
            )

        destination_dir = destination_dir.resolve()
        destination_dir.mkdir(parents=True, exist_ok=True)
        if is_symlink_or_reparse_point(destination_dir):
            raise RepositorySecurityError("Workspace directory is a symlink or reparse point.")

        project_root = destination_dir / clean_folder_name
        project_root.mkdir(parents=True, exist_ok=True)
        if is_symlink_or_reparse_point(project_root):
            raise RepositorySecurityError("Project root directory is a symlink or reparse point.")

        ignored_dir_names = set(self.settings.IGNORED_DIRS)
        max_files = int(getattr(self.settings, "MAX_FOLDER_IMPORT_FILES", 5000))
        max_bytes = int(getattr(self.settings, "MAX_FOLDER_IMPORT_BYTES", 50 * 1024 * 1024))
        secret_dotfiles = {
            ".env",
            ".env.local",
            ".env.development",
            ".env.staging",
            ".env.production",
            ".env.test",
            "id_rsa",
            "id_ed25519",
        }
        secret_exts = {".pem", ".key", ".secret", ".p12", ".pfx", ".crt", ".cer"}

        total_bytes = 0
        imported_files = 0
        excluded_files = max(0, int(client_skipped_count or 0))
        failed_files = 0
        failure_notes: List[str] = []

        for raw_rel_path, content_bytes in file_entries:
            norm_rel, clean_parts = normalize_relative_target(
                raw_rel_path,
                error_cls=RepositorySecurityError,
            )

            # Skip ignored directories (node_modules, .git, .venv, __pycache__, dist, build, etc.)
            if any(part in ignored_dir_names for part in clean_parts[:-1]):
                excluded_files += 1
                logger.debug("Skipping ignored directory path during folder import: %s", norm_rel)
                continue

            leaf_low = clean_parts[-1].lower()
            if leaf_low.endswith(".tmp") or (
                leaf_low not in {".env.example", ".env.sample", ".env.template"}
                and (
                    leaf_low in secret_dotfiles
                    or leaf_low.startswith(".env")
                    or Path(leaf_low).suffix in secret_exts
                )
            ):
                excluded_files += 1
                continue

            if imported_files + 1 > max_files:
                raise ValueError(
                    f"Selected folder exceeds the maximum allowed limit of {max_files} files."
                )

            if not isinstance(content_bytes, (bytes, bytearray)):
                failed_files += 1
                failure_notes.append(f"{norm_rel}: invalid payload type")
                continue

            total_bytes += len(content_bytes)
            if total_bytes > max_bytes:
                max_mb = max(1, max_bytes // (1024 * 1024))
                raise ValueError(
                    f"Selected folder exceeds maximum allowable import size of {max_mb} MB."
                )

            try:
                safe_write_bytes(
                    project_root,
                    norm_rel,
                    bytes(content_bytes),
                    create_parents=True,
                    allow_existing=False,
                    error_cls=RepositorySecurityError,
                )
                imported_files += 1
            except RepositorySecurityError:
                raise
            except Exception as write_exc:
                failed_files += 1
                failure_notes.append(f"{norm_rel}: {write_exc}")

        if (len(file_entries) > 0 or excluded_files > 0 or failed_files > 0) and imported_files == 0:
            raise ValueError(
                f"Folder import produced 0 eligible files inside '{clean_folder_name}' "
                f"(excluded={excluded_files}, failed={failed_files}). "
                "Selected folder contains only excluded directories/secrets or unreadable files."
            )

        metrics = {
            "imported_file_count": imported_files,
            "excluded_file_count": excluded_files,
            "failed_file_count": failed_files,
            "failure_reason": "; ".join(failure_notes[:5]) if failure_notes else None,
        }
        return project_root, clean_folder_name, metrics

    def _upsert_repository_record(
        self,
        *,
        repo_id: str,
        workspace_dir: Path,
        project_root: Path,
        scan_data: Dict[str, Any],
        owner_user_id: Optional[str],
        organization_id: Optional[str],
        project_type: str,
        source_type: str,
    ) -> None:
        """Persist repository ownership and metadata inside the relational database."""
        from datetime import datetime, timezone

        eff_owner = owner_user_id or LOCAL_WORKSPACE_USER_ID
        ws_root = Path(self.settings.WORKSPACE_DIR).resolve()
        try:
            rel_ws = project_root.resolve().relative_to(ws_root).as_posix()
        except ValueError:
            rel_ws = repo_id
        now_iso = datetime.now(timezone.utc).isoformat()

        with get_db_session(self.settings) as session:
            if organization_id:
                member = (
                    session.query(OrganizationMember)
                    .filter(
                        OrganizationMember.organization_id == organization_id,
                        OrganizationMember.user_id == eff_owner,
                    )
                    .first()
                )
                if member is None:
                    raise RepositorySecurityError(
                        f"User is not an authorized member of organization '{organization_id}'."
                    )
            if session.get(User, eff_owner) is None:
                raise RepositorySecurityError(f"Unknown owner user ID '{eff_owner}'.")

            rec = session.get(RepositoryRecord, repo_id)
            if rec is None:
                rec = RepositoryRecord(
                    id=repo_id,
                    name=str(scan_data.get("repository_name") or repo_id),
                    owner_user_id=eff_owner,
                    organization_id=organization_id,
                    workspace_rel_path=rel_ws,
                    project_type=project_type,
                    source_type=source_type,
                    status=str(scan_data.get("status") or "analysis_completed"),
                    languages_json=json.dumps(scan_data.get("languages") or []),
                    frameworks_json=json.dumps(scan_data.get("frameworks") or []),
                    file_count=int(scan_data.get("file_count") or 0),
                    summary=str(scan_data.get("summary") or ""),
                    created_at=now_iso,
                    updated_at=now_iso,
                )
                session.add(rec)
            else:
                rec.name = str(scan_data.get("repository_name") or rec.name)
                rec.workspace_rel_path = rel_ws
                rec.project_type = project_type or rec.project_type
                rec.status = str(scan_data.get("status") or rec.status)
                rec.languages_json = json.dumps(scan_data.get("languages") or [])
                rec.frameworks_json = json.dumps(scan_data.get("frameworks") or [])
                rec.file_count = int(scan_data.get("file_count") or 0)
                rec.summary = str(scan_data.get("summary") or "")
                rec.updated_at = now_iso

    def _finalize_workspace_ingestion(
        self,
        repo_id: str,
        workspace_dir: Path,
        project_root: Path,
        inferred_name: str,
        *,
        owner_user_id: Optional[str] = None,
        organization_id: Optional[str] = None,
        project_type: str = "imported",
        source_type: str = "upload",
        project_mode: Optional[str] = None,
        lifecycle_state: Optional[str] = None,
        target_local_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run structural scan, AI summary, and metadata + DB persistence for a workspace."""
        scan_data = self.scan_repository(project_root)
        scan_data["repository_id"] = repo_id
        scan_data["repository_name"] = inferred_name

        summary, overview = self.generate_ai_summary(scan_data, project_root)
        scan_data["summary"] = summary
        scan_data["project_overview"] = overview
        scan_data["status"] = "analysis_completed"

        eff_file_count = int(scan_data.get("file_count") or 0)
        eff_mode = project_mode or (
            "empty_project"
            if (eff_file_count == 0 and source_type in {"folder_import", "empty_local_folder"})
            else "existing_repo"
        )
        eff_state = lifecycle_state or (
            "EMPTY_INITIALIZED" if eff_mode == "empty_project" else "INITIALIZED"
        )
        scan_data["project_mode"] = eff_mode
        scan_data["lifecycle_state"] = eff_state
        scan_data["target_directory_configured"] = bool(target_local_path)
        scan_data["target_directory_label"] = (
            Path(target_local_path).name if target_local_path else None
        )

        metadata_file = workspace_dir / "devpilot_analysis.json"
        try:
            with open(metadata_file, "w", encoding="utf-8") as f:
                json.dump(scan_data, f, indent=2)
        except Exception as exc:
            logger.warning("Could not persist analysis metadata: %s", exc)

        self._upsert_repository_record(
            repo_id=repo_id,
            workspace_dir=workspace_dir,
            project_root=project_root,
            scan_data=scan_data,
            owner_user_id=owner_user_id,
            organization_id=organization_id,
            project_type=project_type,
            source_type=source_type,
        )

        try:
            register_workspace_entry(
                self.settings,
                repository_id=repo_id,
                project_name=inferred_name,
                project_root=project_root,
                project_type=project_type,
                source_type=source_type,
                project_mode=eff_mode,
                lifecycle_state=eff_state,
                target_local_path=target_local_path,
                owner_user_id=owner_user_id,
                organization_id=organization_id,
            )
        except Exception as reg_exc:
            logger.debug("Could not register workspace entry '%s': %s", repo_id, reg_exc)

        indexed_file_count = eff_file_count
        if source_type in {"folder_import", "zip_upload", "empty_local_folder"}:
            try:
                from app.services.code_indexer import CodeIndexer

                code_index = CodeIndexer(settings=self.settings).index_repository(
                    repo_id, force_reindex=True
                )
                indexed_file_count = code_index.total_files_indexed
            except Exception as idx_exc:
                logger.warning("AST indexing warning for '%s': %s", repo_id, idx_exc)

        scan_data["indexed_file_count"] = indexed_file_count
        scan_data.setdefault("imported_file_count", eff_file_count)
        if eff_file_count == 0:
            scan_data.setdefault("workspace_init_status", "INITIALIZED_EMPTY")
            scan_data.setdefault("import_status", "EMPTY_WORKSPACE_INITIALIZED")
        else:
            scan_data.setdefault("workspace_init_status", "INITIALIZED")
            scan_data.setdefault("import_status", "COMPLETED")
        return scan_data

    def process_zip_upload(
        self,
        filename: str,
        content: bytes,
        *,
        owner_user_id: Optional[str] = None,
        organization_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Orchestrate complete repository upload workflow: validate, extract, scan, and summarize."""
        # 1. Validate
        self.validate_zip_content(filename, content)

        # 2. Assign unique repository ID and create isolated workspace
        repo_id = str(uuid.uuid4())
        workspace_dir = self.settings.get_repo_workspace(repo_id)

        try:
            # 3. Safe extraction
            project_root = self.safe_extract_zip(content, workspace_dir)

            # Inferred repo name: either from project_root folder or zip filename without .zip
            inferred_name = project_root.name
            if inferred_name == repo_id or inferred_name == "extracted":
                inferred_name = Path(filename).stem

            # 4. Scan, summarize, and persist metadata + ownership
            return self._finalize_workspace_ingestion(
                repo_id=repo_id,
                workspace_dir=workspace_dir,
                project_root=project_root,
                inferred_name=inferred_name,
                owner_user_id=owner_user_id,
                organization_id=organization_id,
                project_type="imported",
                source_type="zip_upload",
            )

        except Exception as exc:
            logger.error("Repository processing failed for repo_id %s: %s", repo_id, exc)
            self._cleanup_failed_workspace(workspace_dir)
            raise

    def init_empty_local_project(
        self,
        *,
        folder_name: str,
        target_directory: Optional[str] = None,
        project_type: Optional[str] = None,
        initial_requirements: Optional[str] = None,
        owner_user_id: Optional[str] = None,
        organization_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Register an explicitly opened empty local directory as a new project target without modifying it."""
        clean_folder_name = self._sanitize_folder_name(folder_name)
        validated_target: Optional[Path] = None
        if target_directory and target_directory.strip():
            validated_target = validate_empty_local_directory_target(
                target_directory.strip(),
                self.settings,
                require_empty=True,
            )
            clean_folder_name = self._sanitize_folder_name(validated_target.name)

        repo_id = str(uuid.uuid4())
        workspace_dir = self.settings.get_repo_workspace(repo_id)
        try:
            project_root = workspace_dir / clean_folder_name
            project_root.mkdir(parents=True, exist_ok=True)
            analysis = self._finalize_workspace_ingestion(
                repo_id=repo_id,
                workspace_dir=workspace_dir,
                project_root=project_root,
                inferred_name=clean_folder_name,
                owner_user_id=owner_user_id,
                organization_id=organization_id,
                project_type=project_type or "auto",
                source_type="empty_local_folder",
                project_mode="empty_project",
                lifecycle_state="EMPTY_INITIALIZED",
                target_local_path=str(validated_target) if validated_target is not None else None,
            )
            if initial_requirements and initial_requirements.strip():
                analysis["initial_requirements"] = initial_requirements.strip()
            analysis["imported_file_count"] = 0
            analysis["excluded_file_count"] = 0
            analysis["failed_file_count"] = 0
            return analysis
        except Exception as exc:
            logger.error("Empty project initialization failed for repo_id %s: %s", repo_id, exc)
            unregister_workspace_entry(self.settings, repo_id)
            self._cleanup_failed_workspace(workspace_dir)
            raise

    def process_folder_import(
        self,
        folder_name: str,
        file_entries: List[Tuple[str, bytes]],
        *,
        owner_user_id: Optional[str] = None,
        organization_id: Optional[str] = None,
        client_skipped_count: int = 0,
        client_failed_count: int = 0,
        target_directory: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Orchestrate local folder import (including empty greenfield folders) using the standard pipeline."""
        clean_folder_name = self._sanitize_folder_name(folder_name)
        validated_target: Optional[Path] = None
        if not file_entries and target_directory and target_directory.strip():
            validated_target = validate_empty_local_directory_target(
                target_directory.strip(),
                self.settings,
                require_empty=True,
            )
            clean_folder_name = self._sanitize_folder_name(validated_target.name)

        repo_id = str(uuid.uuid4())
        workspace_dir = self.settings.get_repo_workspace(repo_id)

        try:
            project_root, inferred_name, metrics = self.safe_import_folder_with_metrics(
                folder_name=clean_folder_name,
                file_entries=file_entries,
                destination_dir=workspace_dir,
                client_skipped_count=client_skipped_count,
            )
            analysis = self._finalize_workspace_ingestion(
                repo_id=repo_id,
                workspace_dir=workspace_dir,
                project_root=project_root,
                inferred_name=inferred_name,
                owner_user_id=owner_user_id,
                organization_id=organization_id,
                project_type="imported",
                source_type="folder_import",
                project_mode="empty_project" if metrics["imported_file_count"] == 0 else "existing_repo",
                lifecycle_state="EMPTY_INITIALIZED" if metrics["imported_file_count"] == 0 else "INITIALIZED",
                target_local_path=str(validated_target) if validated_target is not None else None,
            )
            total_failed = int(metrics.get("failed_file_count", 0)) + max(
                0, int(client_failed_count or 0)
            )
            analysis["imported_file_count"] = metrics["imported_file_count"]
            analysis["excluded_file_count"] = metrics["excluded_file_count"]
            analysis["failed_file_count"] = total_failed
            analysis["failure_reason"] = metrics.get("failure_reason")
            if metrics["imported_file_count"] > 0 and total_failed > 0:
                analysis["import_status"] = "PARTIAL_COMPLETED"
            return analysis
        except Exception as exc:
            logger.error("Folder import failed for repo_id %s: %s", repo_id, exc)
            unregister_workspace_entry(self.settings, repo_id)
            self._cleanup_failed_workspace(workspace_dir)
            raise

    def list_repositories_for_actor(self, actor: Optional[ActorContext] = None) -> List[Dict[str, Any]]:
        """Return repositories accessible to the requesting user/organization, newest first."""
        ws_root = Path(self.settings.WORKSPACE_DIR)
        if not ws_root.is_dir():
            return []

        with get_db_session(self.settings) as session:
            query = session.query(RepositoryRecord)
            if actor is not None:
                if actor.organization_ids:
                    query = query.filter(
                        (RepositoryRecord.owner_user_id == actor.user_id)
                        | (RepositoryRecord.organization_id.in_(list(actor.organization_ids)))
                    )
                else:
                    query = query.filter(RepositoryRecord.owner_user_id == actor.user_id)
            records = query.order_by(RepositoryRecord.updated_at.desc()).all()

            results: List[Tuple[float, Dict[str, Any]]] = []
            seen_ids: Set[str] = set()
            for rec in records:
                entry = ws_root / rec.id
                meta_path = entry / "devpilot_analysis.json"
                if is_symlink_or_reparse_point(entry) or not entry.is_dir():
                    continue
                if is_symlink_or_reparse_point(meta_path) or not meta_path.is_file():
                    continue
                try:
                    data = json.loads(meta_path.read_text(encoding="utf-8"))
                    seen_ids.add(rec.id)
                    results.append((meta_path.stat().st_mtime, data))
                except Exception as exc:
                    logger.debug("Skipping unreadable repository metadata in '%s': %s", rec.id, exc)

        results.sort(key=lambda item: item[0], reverse=True)
        return [item for _, item in results]

    def read_repository_file(
        self,
        repo_id: str,
        rel_path: str,
        *,
        max_bytes: int = 256 * 1024,
    ) -> Dict[str, Any]:
        """Safely read a non-secret text file inside an analyzed repository workspace."""
        workspace_dir = self._get_workspace_path(repo_id)
        if not workspace_dir.is_dir():
            raise FileNotFoundError(f"Repository workspace '{repo_id}' not found.")

        ignored_dirs = set(self.settings.IGNORED_DIRS)
        top_dirs = [
            p
            for p in workspace_dir.iterdir()
            if not is_symlink_or_reparse_point(p)
            and p.is_dir()
            and p.name not in ignored_dirs
            and p.name not in {"executions", "plans", "validations", "_rollback"}
        ]
        top_files = [
            p.name
            for p in workspace_dir.iterdir()
            if p.is_file()
            and p.name
            not in {
                "devpilot_analysis.json",
                "code_index.json",
                "symbols.json",
                "dependency_graph.json",
            }
        ]
        project_root = top_dirs[0] if (len(top_dirs) == 1 and not top_files) else workspace_dir
        norm_rel, _ = normalize_relative_target(rel_path, error_cls=RepositorySecurityError)

        fname_low = Path(norm_rel).name.lower()
        if fname_low.startswith(".env") and fname_low != ".env.example":
            raise RepositorySecurityError(f"Access blocked for secret file '{norm_rel}'.")
        if Path(norm_rel).suffix.lower() in {".pem", ".key", ".secret", ".p12", ".pfx", ".crt"}:
            raise RepositorySecurityError(f"Access blocked for secret file '{norm_rel}'.")

        raw = safe_read_bytes(project_root, norm_rel, error_cls=RepositorySecurityError)
        truncated = len(raw) > max_bytes
        content = raw[:max_bytes].decode("utf-8", errors="replace")
        return {
            "repository_id": repo_id,
            "file_path": norm_rel,
            "size_bytes": len(raw),
            "truncated": truncated,
            "content": content,
        }

    def _validate_repo_id_format(self, repo_id: str) -> bool:
        """Validate repository ID format (canonical UUID)."""
        return is_valid_uuid(repo_id)

    def _get_workspace_path(self, repo_id: str) -> Path:
        """Resolve a repository workspace path without creating missing directories."""
        if not self._validate_repo_id_format(repo_id):
            raise ValueError(f"Invalid repository ID format: '{repo_id}'")

        workspace_root_raw = Path(self.settings.WORKSPACE_DIR)
        if is_symlink_or_reparse_point(workspace_root_raw):
            raise RepositorySecurityError(
                f"Workspace root directory is a symlink or reparse point: '{workspace_root_raw}'"
            )

        workspace_root = workspace_root_raw.resolve()
        workspace_dir = workspace_root / repo_id

        # Reject symlink / NTFS junction at workspace target before resolving
        if is_symlink_or_reparse_point(workspace_dir):
            raise RepositorySecurityError(
                f"Workspace root is a symlink or reparse point: '{repo_id}'"
            )

        resolved_target = workspace_dir.resolve(strict=False)
        try:
            rel = resolved_target.relative_to(workspace_root)
        except ValueError as exc:
            raise RepositorySecurityError(
                f"Repository workspace path escapes WORKSPACE_DIR: '{repo_id}'"
            ) from exc

        if resolved_target == workspace_root or not rel.parts:
            raise RepositorySecurityError(
                f"Refusing to target WORKSPACE_DIR root for repository '{repo_id}'"
            )

        return workspace_dir

    @staticmethod
    def _unlink_or_rmdir_with_readonly_retry(remove_fn: Any, target_path: Path) -> None:
        """Remove a file or directory, clearing Windows read-only attributes on retry."""
        try:
            remove_fn(target_path)
        except PermissionError:
            os.chmod(target_path, stat.S_IWRITE)
            remove_fn(target_path)

    def _safe_remove_directory(self, workspace_dir: Path) -> None:
        """Safely remove a directory tree with fail-closed symlink/junction protection.

        Pre-scans the tree without following symlinks/junctions; if any symlink or
        Windows reparse point is encountered, raises RepositorySecurityError before
        deleting any target outside or inside the workspace.
        """
        workspace_root = Path(self.settings.WORKSPACE_DIR).resolve()

        # Fail-closed pre-scan: reject any symlink or NTFS junction inside workspace
        for root, dirs, files in os.walk(workspace_dir, topdown=True, followlinks=False):
            root_path = Path(root)
            try:
                root_path.resolve().relative_to(workspace_root)
            except ValueError as exc:
                raise RepositorySecurityError(
                    f"Directory traversal escaped WORKSPACE_DIR during deletion: '{root_path}'"
                ) from exc

            for dir_name in dirs:
                dir_path = root_path / dir_name
                if is_symlink_or_reparse_point(dir_path):
                    raise RepositorySecurityError(
                        f"Symlink or junction detected inside workspace directory: '{dir_path.name}'"
                    )

            for file_name in files:
                file_path = root_path / file_name
                if is_symlink_or_reparse_point(file_path):
                    raise RepositorySecurityError(
                        f"Symlink or reparse point detected inside workspace file: '{file_path.name}'"
                    )

        # Bottom-up deletion after verification
        for root, dirs, files in os.walk(workspace_dir, topdown=False, followlinks=False):
            root_path = Path(root)

            for file_name in files:
                file_path = root_path / file_name
                if is_symlink_or_reparse_point(file_path):
                    raise RepositorySecurityError(
                        f"Symlink substituted during deletion: '{file_path.name}'"
                    )
                self._unlink_or_rmdir_with_readonly_retry(os.unlink, file_path)

            for dir_name in dirs:
                dir_path = root_path / dir_name
                if is_symlink_or_reparse_point(dir_path):
                    raise RepositorySecurityError(
                        f"Symlink substituted during deletion: '{dir_path.name}'"
                    )
                self._unlink_or_rmdir_with_readonly_retry(os.rmdir, dir_path)

        self._unlink_or_rmdir_with_readonly_retry(os.rmdir, workspace_dir)

        if os.path.lexists(workspace_dir):
            raise RuntimeError(
                f"Workspace directory '{workspace_dir.name}' still exists after deletion."
            )

    @staticmethod
    @contextmanager
    def _repo_delete_lock(repo_id: str) -> Iterator[None]:
        """Serialize concurrent deletions of the same workspace without leaking locks."""
        key = repo_id.lower()
        with _DELETE_LOCKS_GUARD:
            entry = _REPO_DELETE_LOCKS.get(key)
            if entry is None:
                entry = [threading.Lock(), 0]
                _REPO_DELETE_LOCKS[key] = entry
            entry[1] += 1
            lock = entry[0]

        lock.acquire()
        try:
            yield
        finally:
            lock.release()
            with _DELETE_LOCKS_GUARD:
                current = _REPO_DELETE_LOCKS.get(key)
                if current is not None:
                    current[1] -= 1
                    if current[1] <= 0:
                        _REPO_DELETE_LOCKS.pop(key, None)

    def delete_repository(
        self,
        repo_id: str,
        *,
        authorized_actor: Optional[str] = None,
        actor: Optional[ActorContext] = None,
    ) -> Tuple[bool, str]:
        """Delete a single repository workspace and its metadata.

        Args:
            repo_id: The UUID of the repository to delete.
            authorized_actor: Legacy string actor hook.
            actor: Verified ActorContext for strict ownership checks.

        Returns:
            Tuple of (success: bool, message: str)
        """
        _ = authorized_actor
        try:
            if not self._validate_repo_id_format(repo_id):
                raise ValueError(f"Invalid repository ID format: '{repo_id}'")

            if actor is not None:
                try:
                    verify_repository_ownership(
                        repository_id=repo_id,
                        actor=actor,
                        settings=self.settings,
                        action="delete_repository",
                    )
                except FileNotFoundError:
                    return False, f"Repository workspace '{repo_id}' not found"
                except RepositoryAuthorizationError as auth_exc:
                    return False, f"Forbidden: {auth_exc}"

            with self._repo_delete_lock(repo_id):
                workspace_dir = self._get_workspace_path(repo_id)

                if not os.path.lexists(workspace_dir):
                    return False, f"Repository workspace '{repo_id}' not found"

                if not workspace_dir.is_dir():
                    raise RepositorySecurityError(
                        f"Workspace path '{repo_id}' is not a directory"
                    )

                self._safe_remove_directory(workspace_dir)

                if os.path.lexists(workspace_dir):
                    return False, f"Repository workspace '{repo_id}' still exists after deletion attempt"

                # Remove DB ownership & child history records atomically
                try:
                    with get_db_session(self.settings) as session:
                        rec = session.get(RepositoryRecord, repo_id)
                        if rec is not None:
                            session.delete(rec)
                except Exception as db_exc:
                    logger.debug("Could not delete DB repository record '%s': %s", repo_id, db_exc)

                # Keep workspaces_registry.json synchronized if present
                try:
                    unregister_workspace_entry(self.settings, repo_id)
                except Exception as reg_exc:
                    logger.debug("Could not prune '%s' from workspace registry: %s", repo_id, reg_exc)

                logger.info("Successfully deleted repository workspace: %s", repo_id)
                return True, f"Repository '{repo_id}' deleted successfully"

        except ValueError as exc:
            logger.warning("Invalid repository ID for deletion '%s': %s", repo_id, exc)
            return False, f"Invalid repository ID: {str(exc)}"
        except RepositorySecurityError as exc:
            logger.error("Security violation during deletion of '%s': %s", repo_id, exc)
            return False, f"Security violation: {str(exc)}"
        except Exception as exc:
            logger.error("Failed to delete repository '%s': %s", repo_id, exc)
            return False, f"Deletion failed: {str(exc)}"

    def delete_repositories(
        self,
        repo_ids: List[str],
        *,
        authorized_actor: Optional[str] = None,
        actor: Optional[ActorContext] = None,
    ) -> BulkDeleteResponse:
        """Bulk delete any number of repositories in controlled batches.

        Deduplicates IDs preserving first-seen order, processes them in bounded
        batches with a capped worker pool, continues on per-repository failures,
        and verifies complete workspace removal for every deleted repository.
        """
        seen: Set[str] = set()
        unique_ids: List[str] = []
        for raw_id in repo_ids:
            normalized = raw_id.strip() if isinstance(raw_id, str) else str(raw_id)
            key = normalized.lower()
            if key not in seen:
                seen.add(key)
                unique_ids.append(normalized)

        response = BulkDeleteResponse(
            deleted=[],
            failed=[],
            total_requested=len(unique_ids),
            total_deleted=0,
            total_failed=0,
        )

        if not unique_ids:
            return response

        batch_size = max(1, int(getattr(self.settings, "BULK_DELETE_BATCH_SIZE", 50)))
        configured_workers = int(getattr(self.settings, "BULK_DELETE_MAX_WORKERS", 4))
        max_workers = max(1, min(configured_workers, 16))

        supports_actor = "actor" in inspect.signature(self.delete_repository).parameters

        def _delete_one(target_id: str) -> Tuple[str, bool, str]:
            try:
                if supports_actor and actor is not None:
                    ok, msg = self.delete_repository(
                        target_id, authorized_actor=authorized_actor, actor=actor
                    )
                else:
                    ok, msg = self.delete_repository(
                        target_id, authorized_actor=authorized_actor
                    )
                return target_id, ok, msg
            except Exception as exc:  # Defensive isolation so one failure never aborts batch
                logger.error("Unhandled error deleting repository '%s': %s", target_id, exc)
                return target_id, False, f"Deletion failed: {str(exc)}"

        for start in range(0, len(unique_ids), batch_size):
            batch = unique_ids[start : start + batch_size]
            worker_count = min(max_workers, len(batch))
            if worker_count <= 1:
                batch_results = [_delete_one(repo_id) for repo_id in batch]
            else:
                with ThreadPoolExecutor(max_workers=worker_count) as pool:
                    batch_results = list(pool.map(_delete_one, batch))

            for repo_id, success, message in batch_results:
                if success:
                    response.deleted.append(repo_id)
                    response.total_deleted += 1
                else:
                    response.failed.append(
                        BulkDeleteResult(
                            repository_id=repo_id,
                            success=False,
                            message=message,
                        )
                    )
                    response.total_failed += 1

        return response


_DELETE_LOCKS_GUARD = threading.Lock()
_REPO_DELETE_LOCKS: Dict[str, list] = {}
_repository_service_instance: Optional[RepositoryService] = None


def get_repository_service(
    settings: Settings = Depends(get_settings),
) -> RepositoryService:
    """FastAPI dependency provider for RepositoryService."""
    global _repository_service_instance
    if _repository_service_instance is None or _repository_service_instance.settings != settings:
        _repository_service_instance = RepositoryService(settings=settings)
    return _repository_service_instance

