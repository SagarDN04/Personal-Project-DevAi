"""Codebase Indexer Service for DevPilot AI.

Coordinates file-level scanning, incremental hash-based caching, AST parsing,
symbol extraction, and dependency graph assembly for repository workspaces.
"""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.core.config import Settings, get_settings
from app.schemas.code_intelligence_schema import (
    CodebaseIndexResponse,
    DependencyGraphResponse,
    FileIndexResponse,
    SymbolResponse,
)
from app.services.ast_parser import ASTParser
from app.services.dependency_analyzer import DependencyAnalyzer
from app.services.symbol_resolver import SymbolResolver

logger = logging.getLogger(__name__)

# Sensitive and secret file patterns to exclude from codebase indexing
SECRET_FILE_PATTERNS: Set[str] = {
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    ".env.staging",
    "id_rsa",
    "id_ed25519",
}

SECRET_EXTENSIONS: Set[str] = {
    ".pem",
    ".key",
    ".secret",
    ".p12",
    ".pfx",
    ".crt",
    ".cer",
}

BINARY_EXTENSIONS: Set[str] = {
    ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyo", ".pyd",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".woff", ".woff2",
    ".ttf", ".eot", ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".mp3", ".mp4",
}


class CodeIndexer:
    """Orchestrates comprehensive source code indexing and dependency analysis."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.parser = ASTParser()

    def _get_project_root(self, repository_id: str) -> Path:
        """Locate the actual project root directory inside the workspace."""
        workspace_dir = Path(self.settings.WORKSPACE_DIR) / repository_id
        if not workspace_dir.exists():
            raise FileNotFoundError(f"Repository workspace '{repository_id}' does not exist.")

        ignored_dir_names = set(self.settings.IGNORED_DIRS)
        extracted_items = [p for p in workspace_dir.iterdir() if p.name not in ignored_dir_names and p.is_dir()]

        # If a single top-level directory exists inside workspace, use it as project root
        if len(extracted_items) == 1:
            return extracted_items[0]

        return workspace_dir

    def _is_excluded_file(self, file_path: Path) -> bool:
        """Check if file should be excluded due to secret patterns, extensions, or size."""
        name = file_path.name.lower()
        suffix = file_path.suffix.lower()

        # Check secret filenames and extensions
        if name in SECRET_FILE_PATTERNS or name.startswith(".env"):
            return True
        if suffix in SECRET_EXTENSIONS or suffix in BINARY_EXTENSIONS:
            return True

        return False

    def index_repository(self, repository_id: str, force_reindex: bool = False) -> CodebaseIndexResponse:
        """Generate or update file-level index and symbols for a repository workspace.

        Args:
            repository_id: Repository workspace UUID string.
            force_reindex: Force recalculation ignoring cached file hashes.

        Returns:
            CodebaseIndexResponse with full file index and metadata.
        """
        project_root = self._get_project_root(repository_id)
        workspace_dir = Path(self.settings.WORKSPACE_DIR) / repository_id
        index_cache_file = workspace_dir / "code_index.json"

        # Load existing cache for incremental change detection
        cached_file_map: Dict[str, Dict[str, Any]] = {}
        if not force_reindex and index_cache_file.exists():
            try:
                with open(index_cache_file, "r", encoding="utf-8") as f:
                    old_data = json.load(f)
                    for file_entry in old_data.get("files", []):
                        cached_file_map[file_entry["file_path"]] = file_entry
            except Exception as exc:
                logger.warning("Could not read existing index cache for %s: %s", repository_id, exc)

        ignored_dirs = set(self.settings.IGNORED_DIRS)
        indexed_files: List[FileIndexResponse] = []
        languages_set: Set[str] = set()
        total_loc = 0

        # Traverse project root
        for root, dirs, files in os.walk(project_root):
            # Prune ignored directories in-place
            dirs[:] = [d for d in dirs if d not in ignored_dirs and not d.startswith(".")]

            for file in files:
                file_path = Path(root) / file

                if self._is_excluded_file(file_path):
                    continue

                rel_path = file_path.relative_to(project_root).as_posix()

                # Check if file has unchanged hash in cache
                try:
                    content_bytes = file_path.read_bytes()
                    current_hash = self.parser.compute_file_hash(content_bytes)

                    cached_entry = cached_file_map.get(rel_path)
                    if cached_entry and cached_entry.get("file_hash") == current_hash and not force_reindex:
                        file_index = FileIndexResponse(**cached_entry)
                    else:
                        file_index = self.parser.parse_file(file_path, project_root)

                    indexed_files.append(file_index)
                    if file_index.language not in {"Unknown", "Binary"}:
                        languages_set.add(file_index.language)
                    total_loc += file_index.line_count

                except Exception as exc:
                    logger.warning("Error processing file %s: %s", rel_path, exc)
                    indexed_files.append(
                        FileIndexResponse(
                            file_path=rel_path,
                            language="Unknown",
                            size_bytes=file_path.stat().st_size if file_path.exists() else 0,
                            line_count=0,
                            file_hash="",
                            parsing_status="error",
                            parsing_error=str(exc),
                        )
                    )

        # Sort files deterministically
        indexed_files.sort(key=lambda x: x.file_path)

        # Count total symbols
        total_functions = sum(len(f.functions) for f in indexed_files)
        total_classes = sum(len(f.classes) for f in indexed_files)
        total_methods = sum(sum(len(c.methods) for c in f.classes) for f in indexed_files)

        repo_name = project_root.name
        created_timestamp = datetime.now(timezone.utc).isoformat()

        response = CodebaseIndexResponse(
            repository_id=repository_id,
            repository_name=repo_name,
            total_files_indexed=len(indexed_files),
            total_lines_of_code=total_loc,
            indexed_languages=sorted(list(languages_set)),
            total_functions=total_functions,
            total_classes=total_classes,
            total_methods=total_methods,
            files=indexed_files,
            summary=f"Indexed {len(indexed_files)} files containing {total_functions} functions and {total_classes} classes.",
            created_at=created_timestamp,
        )

        # Save index cache and companion symbol/dependency data
        try:
            with open(index_cache_file, "w", encoding="utf-8") as f:
                json.dump(response.model_dump(), f, indent=2)

            # Generate and persist symbols
            resolver = SymbolResolver(indexed_files)
            symbols_resp = resolver.extract_all_symbols(repository_id)
            symbols_cache_file = workspace_dir / "symbols.json"
            with open(symbols_cache_file, "w", encoding="utf-8") as f:
                json.dump(symbols_resp.model_dump(), f, indent=2)

            # Generate and persist dependency graph
            analyzer = DependencyAnalyzer(indexed_files)
            dep_resp = analyzer.analyze_dependencies(repository_id)
            dep_cache_file = workspace_dir / "dependency_graph.json"
            with open(dep_cache_file, "w", encoding="utf-8") as f:
                json.dump(dep_resp.model_dump(), f, indent=2)

        except Exception as exc:
            logger.error("Failed to persist index files for %s: %s", repository_id, exc)

        return response

    def get_index(self, repository_id: str) -> CodebaseIndexResponse:
        """Retrieve existing index from cache or generate on-demand."""
        workspace_dir = Path(self.settings.WORKSPACE_DIR) / repository_id
        if not workspace_dir.exists():
            raise FileNotFoundError(f"Repository '{repository_id}' does not exist.")

        cache_file = workspace_dir / "code_index.json"
        if cache_file.exists():
            try:
                with open(cache_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return CodebaseIndexResponse(**data)
            except Exception as exc:
                logger.warning("Failed to load cached index: %s. Reindexing...", exc)

        return self.index_repository(repository_id)

    def get_symbols(self, repository_id: str) -> SymbolResponse:
        """Retrieve symbol definitions across repository."""
        workspace_dir = Path(self.settings.WORKSPACE_DIR) / repository_id
        if not workspace_dir.exists():
            raise FileNotFoundError(f"Repository '{repository_id}' does not exist.")

        symbols_file = workspace_dir / "symbols.json"
        if symbols_file.exists():
            try:
                with open(symbols_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return SymbolResponse(**data)
            except Exception as exc:
                logger.warning("Failed to load symbols cache: %s", exc)

        # Re-index to produce symbols
        self.index_repository(repository_id)
        with open(symbols_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return SymbolResponse(**data)

    def get_dependencies(self, repository_id: str) -> DependencyGraphResponse:
        """Retrieve dependency graph and cycle analysis."""
        workspace_dir = Path(self.settings.WORKSPACE_DIR) / repository_id
        if not workspace_dir.exists():
            raise FileNotFoundError(f"Repository '{repository_id}' does not exist.")

        dep_file = workspace_dir / "dependency_graph.json"
        if dep_file.exists():
            try:
                with open(dep_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return DependencyGraphResponse(**data)
            except Exception as exc:
                logger.warning("Failed to load dependency cache: %s", exc)

        # Re-index to produce dependency graph
        self.index_repository(repository_id)
        with open(dep_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return DependencyGraphResponse(**data)


_code_indexer_instance: Optional[CodeIndexer] = None


def get_code_indexer() -> CodeIndexer:
    """FastAPI dependency provider for CodeIndexer."""
    global _code_indexer_instance
    if _code_indexer_instance is None:
        _code_indexer_instance = CodeIndexer()
    return _code_indexer_instance

