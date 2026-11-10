"""Repository Analysis Service for DevPilot AI.

Handles secure ZIP validation, safe archive extraction (Zip Slip & Zip Bomb defense),
deep repository structure scanning, language and framework detection,
and AI-powered project summarization via Groq.
"""

import io
import json
import logging
import os
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core.config import Settings, get_settings
from app.services.llm_service import LLMService, get_llm_service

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

        # Scan filesystem
        for root, dirs, files in os.walk(project_root):
            # Prune ignored directories in-place so os.walk does not recurse into them
            dirs[:] = [d for d in dirs if d not in ignored_dirs and not d.startswith(".")]
            dir_count += len(dirs)

            rel_root = Path(root).relative_to(project_root)
            depth = len(rel_root.parts)

            for file in files:
                if file.startswith(".") and file not in {".env.example", ".gitignore"}:
                    continue

                file_path = Path(root) / file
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
            except Exception as exc:
                logger.warning("Failed to inspect go.mod: %s", exc)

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

    def process_zip_upload(self, filename: str, content: bytes) -> Dict[str, Any]:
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

            # 4. Scan repository
            scan_data = self.scan_repository(project_root)
            scan_data["repository_id"] = repo_id
            scan_data["repository_name"] = inferred_name

            # 5. Generate AI summary
            summary, overview = self.generate_ai_summary(scan_data, project_root)
            scan_data["summary"] = summary
            scan_data["project_overview"] = overview
            scan_data["status"] = "analysis_completed"

            # Cache scan metadata in workspace for fast retrieval
            metadata_file = workspace_dir / "devpilot_analysis.json"
            try:
                with open(metadata_file, "w", encoding="utf-8") as f:
                    json.dump(scan_data, f, indent=2)
            except Exception as exc:
                logger.warning("Could not persist analysis metadata: %s", exc)

            return scan_data

        except Exception as exc:
            # Clean up on fatal failure if needed
            logger.error("Repository processing failed for repo_id %s: %s", repo_id, exc)
            raise


_repository_service_instance: Optional[RepositoryService] = None


def get_repository_service() -> RepositoryService:
    """FastAPI dependency provider for RepositoryService."""
    global _repository_service_instance
    if _repository_service_instance is None:
        _repository_service_instance = RepositoryService()
    return _repository_service_instance

