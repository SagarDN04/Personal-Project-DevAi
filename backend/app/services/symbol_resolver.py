"""Symbol Resolver Service for DevPilot AI.

Identifies declared symbols (functions, classes, methods), builds repository-wide
symbol catalogs, and maps import statements to internal files or external packages.
"""

import logging
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from app.schemas.code_intelligence_schema import (
    FileIndexResponse,
    ImportInfo,
    ImportRelationshipResponse,
    SymbolItem,
    SymbolResponse,
)

logger = logging.getLogger(__name__)

# Standard library module names in Python 3.10+
STANDARD_LIBRARY_MODULES: Set[str] = {
    "abc", "argparse", "array", "ast", "asyncio", "base64", "binascii", "bisect",
    "builtins", "calendar", "cmath", "cmd", "code", "codecs", "collections",
    "colorsys", "compileall", "concurrent", "configparser", "contextlib", "contextvars",
    "copy", "copyreg", "crypt", "csv", "ctypes", "curses", "dataclasses", "datetime",
    "dbm", "decimal", "difflib", "dis", "distutils", "doctest", "email", "encodings",
    "enum", "errno", "faulthandler", "fcntl", "filecmp", "fileinput", "fnmatch",
    "fractions", "ftplib", "functools", "gc", "getopt", "getpass", "gettext", "glob",
    "graphlib", "gzip", "hashlib", "heapq", "hmac", "html", "http", "idlelib", "imaplib",
    "imghdr", "imp", "importlib", "inspect", "io", "ipaddress", "itertools", "json",
    "keyword", "linecache", "locale", "logging", "lzma", "mailbox", "mailcap", "marshal",
    "math", "mimetypes", "mmap", "modulefinder", "msilib", "msvcrt", "multiprocessing",
    "netrc", "nis", "nntplib", "numbers", "operator", "optparse", "os", "ossaudiodev",
    "pathlib", "pdb", "pickle", "pickletools", "pipes", "pkgutil", "platform", "plistlib",
    "poplib", "posix", "pprint", "profile", "pstats", "pty", "pwd", "py_compile",
    "pyclbr", "pydoc", "queue", "quopri", "random", "re", "readline", "reprlib",
    "resource", "rlcompleter", "runpy", "sched", "secrets", "select", "selectors",
    "shelve", "shlex", "shutil", "signal", "site", "smtpd", "smtplib", "sndhdr",
    "socket", "socketserver", "spwd", "sqlite3", "ssl", "stat", "statistics",
    "string", "stringprep", "struct", "subprocess", "sunau", "symbol", "symtable",
    "sys", "sysconfig", "syslog", "tabnanny", "tarfile", "telnetlib", "tempfile",
    "termios", "test", "textwrap", "threading", "time", "timeit", "tkinter",
    "token", "tokenize", "trace", "traceback", "tracemalloc", "tty", "turtle",
    "turtledemo", "types", "typing", "unicodedata", "unittest", "urllib", "uu",
    "uuid", "venv", "warnings", "wave", "weakref", "webbrowser", "winreg", "winsound",
    "wsgiref", "xdrlib", "xml", "xmlrpc", "zipapp", "zipfile", "zipimport", "zlib",
}


class SymbolResolver:
    """Resolves symbols and maps import relationships across an indexed codebase."""

    def __init__(self, indexed_files: List[FileIndexResponse]):
        """Initialize resolver with indexed files.

        Args:
            indexed_files: List of FileIndexResponse objects representing codebase files.
        """
        self.indexed_files = indexed_files
        self.file_map: Dict[str, FileIndexResponse] = {f.file_path: f for f in indexed_files}
        self.module_to_file: Dict[str, str] = self._build_module_map()

    def _build_module_map(self) -> Dict[str, str]:
        """Map Python module dot paths to relative file paths.

        Example:
            'app.core.config' -> 'app/core/config.py'
            'app.main' -> 'app/main.py'
            'app' -> 'app/__init__.py'
        """
        module_map: Dict[str, str] = {}

        for rel_path in self.file_map.keys():
            if not rel_path.endswith(".py"):
                continue

            path_obj = Path(rel_path)
            parts = list(path_obj.parts)

            # Strip .py from the last part
            if parts[-1].endswith(".py"):
                parts[-1] = parts[-1][:-3]

            # If last part is __init__, also register the package directory module
            if parts[-1] == "__init__":
                package_parts = parts[:-1]
                if package_parts:
                    module_map[".".join(package_parts)] = rel_path
                module_map[".".join(parts)] = rel_path
            else:
                module_map[".".join(parts)] = rel_path

            # Also support sub-module prefixes if repository has a root package
            # e.g., if file is backend/app/main.py, also register app.main
            for i in range(1, len(parts)):
                sub_parts = parts[i:]
                if sub_parts[-1] == "__init__":
                    if len(sub_parts) > 1:
                        module_map[".".join(sub_parts[:-1])] = rel_path
                else:
                    module_map[".".join(sub_parts)] = rel_path

        return module_map

    def resolve_import(
        self,
        current_file: str,
        import_info: ImportInfo,
    ) -> List[ImportRelationshipResponse]:
        """Resolve an import statement into internal, external, or unresolved relationships.

        Args:
            current_file: Relative path of the file declaring the import.
            import_info: Parsed ImportInfo schema.

        Returns:
            List of ImportRelationshipResponse objects.
        """
        relationships: List[ImportRelationshipResponse] = []
        source_module = import_info.source
        level = import_info.level
        current_dir = Path(current_file).parent

        # 1. Handle Relative Imports (level > 0, e.g. from .config import Settings)
        if level > 0:
            resolved_file = self._resolve_relative_import(current_dir, source_module, level)
            import_type = "internal" if resolved_file else "unresolved"

            names = import_info.imported_names or [None]
            for name in names:
                relationships.append(
                    ImportRelationshipResponse(
                        source_file=current_file,
                        imported_module=source_module or f"{'.' * level}",
                        imported_symbol=name,
                        resolved_target_file=resolved_file,
                        import_type=import_type,
                        statement=import_info.raw_statement,
                        line_number=import_info.line_number,
                    )
                )
            return relationships

        # 2. Handle Absolute Imports
        # Clean leading dots if any
        clean_source = source_module.lstrip(".")
        top_level_pkg = clean_source.split(".")[0]

        # Check if source directly matches an internal module
        resolved_file = self.module_to_file.get(clean_source)

        # If not direct match, check if clean_source without last part matches a module (e.g. from app.config import Settings)
        if not resolved_file and "." in clean_source:
            parent_module = clean_source.rsplit(".", 1)[0]
            resolved_file = self.module_to_file.get(parent_module)

        # If still not resolved, check whether top-level package or clean source matches any file path
        if not resolved_file:
            resolved_file = self._match_file_by_path(clean_source)

        if resolved_file:
            import_type = "internal"
        elif top_level_pkg in STANDARD_LIBRARY_MODULES or top_level_pkg in sys.stdlib_module_names:
            import_type = "external"
        elif self._is_known_external(top_level_pkg):
            import_type = "external"
        else:
            # If top-level package is not internal and not recognized standard library, classify as external if valid identifier
            import_type = "external" if top_level_pkg.isidentifier() else "unresolved"

        names = import_info.imported_names or [None]
        for name in names:
            # If from-import, check if 'name' is actually an internal sub-module
            actual_resolved = resolved_file
            if not actual_resolved and import_type == "external":
                sub_candidate = f"{clean_source}.{name}"
                if sub_candidate in self.module_to_file:
                    actual_resolved = self.module_to_file[sub_candidate]
                    import_type = "internal"

            relationships.append(
                ImportRelationshipResponse(
                    source_file=current_file,
                    imported_module=clean_source,
                    imported_symbol=name,
                    resolved_target_file=actual_resolved,
                    import_type=import_type,
                    statement=import_info.raw_statement,
                    line_number=import_info.line_number,
                )
            )

        return relationships

    def _resolve_relative_import(self, current_dir: Path, source_module: str, level: int) -> Optional[str]:
        """Resolve a dot-relative import statement to a target file path."""
        # level=1 -> current_dir, level=2 -> current_dir.parent, etc.
        target_dir = current_dir
        for _ in range(level - 1):
            target_dir = target_dir.parent

        # Clean source relative sub-path
        sub_module = source_module.lstrip(".")
        if sub_module:
            rel_candidate_parts = list(target_dir.parts) + sub_module.split(".")
        else:
            rel_candidate_parts = list(target_dir.parts)

        # Check candidate as file: dir/sub_module.py
        candidate_file = Path(*rel_candidate_parts).with_suffix(".py").as_posix()
        if candidate_file in self.file_map:
            return candidate_file

        # Check candidate as package: dir/sub_module/__init__.py
        candidate_pkg = (Path(*rel_candidate_parts) / "__init__.py").as_posix()
        if candidate_pkg in self.file_map:
            return candidate_pkg

        # Try matching against known module_to_file keys
        dot_name = ".".join(rel_candidate_parts)
        if dot_name in self.module_to_file:
            return self.module_to_file[dot_name]

        return None

    def _match_file_by_path(self, clean_source: str) -> Optional[str]:
        """Match module string directly against normalized file paths."""
        path_candidate = clean_source.replace(".", "/")
        for ext in [".py", "/__init__.py"]:
            candidate = f"{path_candidate}{ext}"
            if candidate in self.file_map:
                return candidate
            # Check with sub-directory match
            for existing_file in self.file_map.keys():
                if existing_file.endswith(candidate):
                    return existing_file
        return None

    @staticmethod
    def _is_known_external(pkg_name: str) -> bool:
        """Check if package is a popular third-party framework or utility."""
        known_third_party = {
            "fastapi", "uvicorn", "pydantic", "pydantic_settings", "dotenv",
            "groq", "pytest", "httpx", "starlette", "requests", "numpy", "pandas",
            "torch", "tensorflow", "sklearn", "flask", "django", "sqlalchemy",
            "celery", "redis", "boto3", "botocore", "yaml", "jwt", "passlib",
            "PIL", "click", "typer", "rich", "alembic", "jinja2", "bs4",
        }
        return pkg_name.lower() in known_third_party

    def extract_all_symbols(self, repository_id: str) -> SymbolResponse:
        """Aggregate all functions, classes, and methods across all indexed files."""
        symbol_items: List[SymbolItem] = []
        total_functions = 0
        total_classes = 0
        total_methods = 0

        for file_info in self.indexed_files:
            rel_path = file_info.file_path

            # Add functions
            for fn in file_info.functions:
                if fn.parent_scope is None or fn.is_nested:
                    total_functions += 1
                    sig_params = ", ".join(
                        [p.name + (f": {p.type_annotation}" if p.type_annotation else "") for p in fn.parameters]
                    )
                    sig = f"def {fn.name}({sig_params})" + (f" -> {fn.return_type}" if fn.return_type else "")
                    symbol_items.append(
                        SymbolItem(
                            name=fn.name,
                            kind="function",
                            file_path=rel_path,
                            line_number=fn.start_line,
                            end_line=fn.end_line,
                            signature=sig,
                            docstring=fn.docstring,
                            parent=fn.parent_scope,
                        )
                    )

            # Add classes and their methods
            for cls in file_info.classes:
                total_classes += 1
                bases_str = f"({', '.join(cls.base_classes)})" if cls.base_classes else ""
                sig = f"class {cls.name}{bases_str}"
                symbol_items.append(
                    SymbolItem(
                        name=cls.name,
                        kind="class",
                        file_path=rel_path,
                        line_number=cls.start_line,
                        end_line=cls.end_line,
                        signature=sig,
                        docstring=cls.docstring,
                        parent=None,
                    )
                )

                for meth in cls.methods:
                    total_methods += 1
                    sig_params = ", ".join(
                        [p.name + (f": {p.type_annotation}" if p.type_annotation else "") for p in meth.parameters]
                    )
                    method_sig = f"def {meth.name}({sig_params})" + (f" -> {meth.return_type}" if meth.return_type else "")
                    symbol_items.append(
                        SymbolItem(
                            name=meth.name,
                            kind="method",
                            file_path=rel_path,
                            line_number=meth.start_line,
                            end_line=meth.end_line,
                            signature=method_sig,
                            docstring=meth.docstring,
                            parent=cls.name,
                        )
                    )

        return SymbolResponse(
            repository_id=repository_id,
            total_symbols=len(symbol_items),
            total_functions=total_functions,
            total_classes=total_classes,
            total_methods=total_methods,
            symbols=symbol_items,
        )

