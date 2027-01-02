"""AST Code Parser Service for DevPilot AI.

Performs static Abstract Syntax Tree (AST) analysis on source code files
using Python's built-in ast module. Safely extracts functions, classes, methods,
parameters, docstrings, and import statements without executing source code.
"""

import ast
import hashlib
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.schemas.code_intelligence_schema import (
    ClassInfo,
    FileIndexResponse,
    FunctionInfo,
    ImportInfo,
    ParameterInfo,
)

logger = logging.getLogger(__name__)

# Maximum file size for full AST parsing (1 MB)
MAX_AST_PARSE_BYTES = 1024 * 1024
# Maximum lines for full AST parsing
MAX_AST_PARSE_LINES = 10_000


class ASTParser:
    """Parser performing safe, static AST analysis on Python source files."""

    @staticmethod
    def compute_file_hash(content: bytes) -> str:
        """Compute SHA-256 hash of file content."""
        return hashlib.sha256(content).hexdigest()

    @staticmethod
    def safe_unparse(node: Optional[ast.AST]) -> Optional[str]:
        """Safely unparse an AST node to source text string."""
        if node is None:
            return None
        try:
            return ast.unparse(node).strip()
        except Exception:
            return None

    def extract_parameters(self, args_node: ast.arguments) -> List[ParameterInfo]:
        """Extract declared parameters, type annotations, and default values."""
        params: List[ParameterInfo] = []

        # Position of defaults relative to non-default args
        # In Python AST, args.defaults aligns with the end of args.args
        num_args = len(args_node.args)
        num_defaults = len(args_node.defaults)
        default_offset = num_args - num_defaults

        for idx, arg in enumerate(args_node.args):
            param_name = arg.arg
            type_ann = self.safe_unparse(arg.annotation) if arg.annotation else None

            # Match default value if present
            default_val = None
            if idx >= default_offset:
                default_idx = idx - default_offset
                if default_idx < len(args_node.defaults):
                    default_val = self.safe_unparse(args_node.defaults[default_idx])

            params.append(
                ParameterInfo(
                    name=param_name,
                    type_annotation=type_ann,
                    default_value=default_val,
                )
            )

        # Handle *args (vararg)
        if args_node.vararg:
            params.append(
                ParameterInfo(
                    name=f"*{args_node.vararg.arg}",
                    type_annotation=self.safe_unparse(args_node.vararg.annotation),
                    default_value=None,
                )
            )

        # Handle **kwargs (kwarg)
        if args_node.kwarg:
            params.append(
                ParameterInfo(
                    name=f"**{args_node.kwarg.arg}",
                    type_annotation=self.safe_unparse(args_node.kwarg.annotation),
                    default_value=None,
                )
            )

        return params

    def parse_python_source(
        self,
        source_code: str,
        relative_path: str,
        file_size: int,
        content_bytes: bytes,
    ) -> FileIndexResponse:
        """Perform AST analysis on Python source string.

        Args:
            source_code: Clean decoded source string.
            relative_path: Normalized relative file path.
            file_size: File size in bytes.
            content_bytes: Raw content bytes for checksum calculation.

        Returns:
            FileIndexResponse with extracted AST entities.
        """
        line_count = len(source_code.splitlines())
        file_hash = self.compute_file_hash(content_bytes)

        # Check if file is completely empty or just comments/whitespace
        if not source_code.strip():
            return FileIndexResponse(
                file_path=relative_path,
                language="Python",
                size_bytes=file_size,
                line_count=line_count,
                file_hash=file_hash,
                parsing_status="empty",
            )

        # Check file limits
        if file_size > MAX_AST_PARSE_BYTES or line_count > MAX_AST_PARSE_LINES:
            return FileIndexResponse(
                file_path=relative_path,
                language="Python",
                size_bytes=file_size,
                line_count=line_count,
                file_hash=file_hash,
                parsing_status="skipped",
                parsing_error=f"File exceeds parsing limit ({file_size} bytes, {line_count} lines).",
            )

        # Attempt AST parsing
        try:
            tree = ast.parse(source_code, filename=relative_path)
        except SyntaxError as exc:
            logger.warning("Syntax error in %s (line %s): %s", relative_path, exc.lineno, exc.msg)
            return FileIndexResponse(
                file_path=relative_path,
                language="Python",
                size_bytes=file_size,
                line_count=line_count,
                file_hash=file_hash,
                parsing_status="syntax_error",
                parsing_error=f"SyntaxError at line {exc.lineno}: {exc.msg}",
            )
        except Exception as exc:
            logger.exception("Unexpected error parsing AST for %s: %s", relative_path, exc)
            return FileIndexResponse(
                file_path=relative_path,
                language="Python",
                size_bytes=file_size,
                line_count=line_count,
                file_hash=file_hash,
                parsing_status="error",
                parsing_error=f"AST parse error: {str(exc)}",
            )

        # Check if AST body has no statements (e.g. comments-only file or empty __init__.py)
        if not tree.body:
            return FileIndexResponse(
                file_path=relative_path,
                language="Python",
                size_bytes=file_size,
                line_count=line_count,
                file_hash=file_hash,
                parsing_status="empty",
            )

        functions: List[FunctionInfo] = []
        classes: List[ClassInfo] = []
        imports: List[ImportInfo] = []
        symbols: List[str] = []

        # Traverse AST and extract symbols
        self._traverse_node(
            node=tree,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=symbols,
            parent_scope=None,
            is_class_body=False,
        )

        return FileIndexResponse(
            file_path=relative_path,
            language="Python",
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=sorted(list(set(symbols))),
            parsing_status="success",
        )

    def _traverse_node(
        self,
        node: ast.AST,
        functions: List[FunctionInfo],
        classes: List[ClassInfo],
        imports: List[ImportInfo],
        symbols: List[str],
        parent_scope: Optional[str] = None,
        is_class_body: bool = False,
    ) -> None:
        """Recursive AST node visitor maintaining lexical scope context."""
        for item in getattr(node, "body", []):
            # 1. Standard and Async Functions
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_name = item.name
                is_nested = parent_scope is not None and not is_class_body
                qualified_name = f"{parent_scope}.{func_name}" if parent_scope else func_name

                params = self.extract_parameters(item.args)
                return_type = self.safe_unparse(item.returns) if item.returns else None
                docstring = ast.get_docstring(item)
                end_line = getattr(item, "end_lineno", item.lineno)

                func_info = FunctionInfo(
                    name=func_name,
                    parameters=params,
                    return_type=return_type,
                    docstring=docstring,
                    start_line=item.lineno,
                    end_line=end_line,
                    is_async=isinstance(item, ast.AsyncFunctionDef),
                    is_nested=is_nested,
                    parent_scope=parent_scope,
                )

                functions.append(func_info)
                symbols.append(qualified_name)

                # Recurse inside function body to find nested functions or classes
                self._traverse_node(
                    node=item,
                    functions=functions,
                    classes=classes,
                    imports=imports,
                    symbols=symbols,
                    parent_scope=qualified_name,
                    is_class_body=False,
                )

            # 2. Class Definitions
            elif isinstance(item, ast.ClassDef):
                class_name = item.name
                qualified_name = f"{parent_scope}.{class_name}" if parent_scope else class_name

                bases = [self.safe_unparse(base) for base in item.bases if self.safe_unparse(base)]
                docstring = ast.get_docstring(item)
                end_line = getattr(item, "end_lineno", item.lineno)

                # Extract direct methods from class body
                class_methods: List[FunctionInfo] = []
                nested_classes: List[str] = []

                for sub_item in item.body:
                    if isinstance(sub_item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        method_name = sub_item.name
                        method_params = self.extract_parameters(sub_item.args)
                        method_ret = self.safe_unparse(sub_item.returns) if sub_item.returns else None
                        method_doc = ast.get_docstring(sub_item)
                        method_end = getattr(sub_item, "end_lineno", sub_item.lineno)

                        method_info = FunctionInfo(
                            name=method_name,
                            parameters=method_params,
                            return_type=method_ret,
                            docstring=method_doc,
                            start_line=sub_item.lineno,
                            end_line=method_end,
                            is_async=isinstance(sub_item, ast.AsyncFunctionDef),
                            is_nested=False,
                            parent_scope=qualified_name,
                        )
                        class_methods.append(method_info)
                        symbols.append(f"{qualified_name}.{method_name}")

                        # Recurse inside method body for nested functions
                        self._traverse_node(
                            node=sub_item,
                            functions=functions,
                            classes=classes,
                            imports=imports,
                            symbols=symbols,
                            parent_scope=f"{qualified_name}.{method_name}",
                            is_class_body=False,
                        )

                    elif isinstance(sub_item, ast.ClassDef):
                        nested_classes.append(sub_item.name)

                class_info = ClassInfo(
                    name=class_name,
                    base_classes=bases,
                    docstring=docstring,
                    start_line=item.lineno,
                    end_line=end_line,
                    methods=class_methods,
                    nested_classes=nested_classes,
                )
                classes.append(class_info)
                symbols.append(qualified_name)

                # Recurse for nested classes
                for sub_item in item.body:
                    if isinstance(sub_item, ast.ClassDef):
                        self._traverse_node(
                            node=item,
                            functions=functions,
                            classes=classes,
                            imports=imports,
                            symbols=symbols,
                            parent_scope=qualified_name,
                            is_class_body=True,
                        )

            # 3. Imports: `import a, b as c`
            elif isinstance(item, ast.Import):
                for alias in item.names:
                    raw_stmt = f"import {alias.name}" + (f" as {alias.asname}" if alias.asname else "")
                    import_info = ImportInfo(
                        source=alias.name,
                        imported_names=[alias.asname or alias.name],
                        alias=alias.asname,
                        is_from_import=False,
                        level=0,
                        line_number=item.lineno,
                        raw_statement=raw_stmt,
                    )
                    imports.append(import_info)

            # 4. Imports: `from x.y import a as b, c`
            elif isinstance(item, ast.ImportFrom):
                module_source = item.module or ""
                names = [alias.name for alias in item.names]
                aliases = [alias.asname for alias in item.names if alias.asname]
                prefix = "." * item.level + module_source
                names_str = ", ".join(
                    [alias.name + (f" as {alias.asname}" if alias.asname else "") for alias in item.names]
                )
                raw_stmt = f"from {prefix} import {names_str}"

                import_info = ImportInfo(
                    source=prefix,
                    imported_names=names,
                    alias=aliases[0] if len(aliases) == 1 else None,
                    is_from_import=True,
                    level=item.level,
                    line_number=item.lineno,
                    raw_statement=raw_stmt,
                )
                imports.append(import_info)

    def parse_file(self, file_path: Path, project_root: Path) -> FileIndexResponse:
        """Parse a single file from the filesystem.

        Detects language, handles non-Python or binary files, and delegates to AST parser.
        """
        try:
            rel_path = file_path.relative_to(project_root).as_posix()
        except ValueError:
            rel_path = file_path.name

        ext = file_path.suffix.lower()
        file_size = file_path.stat().st_size

        try:
            content_bytes = file_path.read_bytes()
        except Exception as exc:
            return FileIndexResponse(
                file_path=rel_path,
                language="Unknown",
                size_bytes=file_size,
                line_count=0,
                file_hash="",
                parsing_status="error",
                parsing_error=f"Failed to read file: {str(exc)}",
            )

        # Check for binary file (presence of null byte in first 8KB)
        if b"\x00" in content_bytes[:8192]:
            return FileIndexResponse(
                file_path=rel_path,
                language="Binary",
                size_bytes=file_size,
                line_count=0,
                file_hash=self.compute_file_hash(content_bytes),
                parsing_status="skipped",
                parsing_error="Binary file omitted from AST parsing.",
            )

        # Decode source code
        source_code: Optional[str] = None
        for encoding in ["utf-8", "latin-1", "cp1252"]:
            try:
                source_code = content_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if source_code is None:
            return FileIndexResponse(
                file_path=rel_path,
                language="Unknown",
                size_bytes=file_size,
                line_count=0,
                file_hash=self.compute_file_hash(content_bytes),
                parsing_status="error",
                parsing_error="Unable to decode file with standard text encodings.",
            )

        # If file is Python, perform deep AST parsing
        if ext == ".py":
            return self.parse_python_source(
                source_code=source_code,
                relative_path=rel_path,
                file_size=file_size,
                content_bytes=content_bytes,
            )

        # For structured non-Python source languages (JS/TS/Vue, Go, Java/Kotlin, C#, PHP), run extensible extractors
        language_map = {
            ".js": "JavaScript",
            ".jsx": "JavaScript",
            ".mjs": "JavaScript",
            ".cjs": "JavaScript",
            ".ts": "TypeScript",
            ".tsx": "TypeScript",
            ".vue": "Vue",
            ".svelte": "Svelte",
            ".html": "HTML",
            ".css": "CSS",
            ".scss": "CSS",
            ".json": "JSON",
            ".md": "Markdown",
            ".yaml": "YAML",
            ".yml": "YAML",
            ".xml": "XML",
            ".java": "Java",
            ".kt": "Kotlin",
            ".go": "Go",
            ".rs": "Rust",
            ".cs": "C#",
            ".php": "PHP",
            ".rb": "Ruby",
        }
        lang = language_map.get(ext, "Plain Text")
        line_count = len(source_code.splitlines())
        file_hash = self.compute_file_hash(content_bytes)

        if ext in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue"}:
            return self._parse_js_ts_source(source_code, rel_path, lang, file_size, line_count, file_hash)
        if ext == ".go":
            return self._parse_go_source(source_code, rel_path, file_size, line_count, file_hash)
        if ext in {".java", ".kt"}:
            return self._parse_jvm_source(source_code, rel_path, lang, file_size, line_count, file_hash)
        if ext == ".cs":
            return self._parse_csharp_source(source_code, rel_path, file_size, line_count, file_hash)
        if ext == ".php":
            return self._parse_php_source(source_code, rel_path, file_size, line_count, file_hash)

        return FileIndexResponse(
            file_path=rel_path,
            language=lang,
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            parsing_status="unsupported",
            parsing_error="Config/markup/text file: indexed metadata without AST syntax extraction.",
        )

    @staticmethod
    def _line_number_at(text: str, pos: int) -> int:
        return text.count("\n", 0, pos) + 1

    def _parse_js_ts_source(
        self,
        source_code: str,
        relative_path: str,
        language: str,
        file_size: int,
        line_count: int,
        file_hash: str,
    ) -> FileIndexResponse:
        functions: List[FunctionInfo] = []
        classes: List[ClassInfo] = []
        imports: List[ImportInfo] = []
        symbols: List[str] = []

        for m in re.finditer(r"import\s+(?:(?P<names>[^;'\"]+)\s+from\s+)?['\"](?P<src>[^'\"]+)['\"]", source_code):
            ln = self._line_number_at(source_code, m.start())
            src = m.group("src")
            imports.append(ImportInfo(source=src, imported_names=[src], is_from_import=True, line_number=ln, raw_statement=m.group(0).strip()))

        for m in re.finditer(r"require\(\s*['\"](?P<src>[^'\"]+)['\"]\s*\)", source_code):
            ln = self._line_number_at(source_code, m.start())
            src = m.group("src")
            imports.append(ImportInfo(source=src, imported_names=[src], is_from_import=False, line_number=ln, raw_statement=m.group(0).strip()))

        seen_fn: set = set()
        for pat in (
            r"(?:export\s+(?:default\s+)?)?(?P<async>async\s+)?function\s+(?P<name>[A-Za-z_$][\w$]*)\s*\(",
            r"(?:export\s+)?(?:const|let)\s+(?P<name>[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?P<async>async\s+)?\(",
        ):
            for m in re.finditer(pat, source_code):
                name = m.group("name")
                if name in seen_fn:
                    continue
                seen_fn.add(name)
                ln = self._line_number_at(source_code, m.start())
                is_async = bool(m.groupdict().get("async"))
                functions.append(FunctionInfo(name=name, start_line=ln, end_line=ln, is_async=is_async))
                symbols.append(name)

        for m in re.finditer(r"(?:export\s+(?:default\s+)?)?class\s+(?P<name>[A-Za-z_$][\w$]*)(?:\s+extends\s+(?P<base>[A-Za-z_$][\w$.]*))?", source_code):
            cname = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            bases = [m.group("base")] if m.group("base") else []
            classes.append(ClassInfo(name=cname, base_classes=bases, start_line=ln, end_line=ln))
            symbols.append(cname)

        return FileIndexResponse(
            file_path=relative_path,
            language=language,
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=sorted(set(symbols)),
            parsing_status="success" if source_code.strip() else "empty",
        )

    def _parse_go_source(
        self,
        source_code: str,
        relative_path: str,
        file_size: int,
        line_count: int,
        file_hash: str,
    ) -> FileIndexResponse:
        functions: List[FunctionInfo] = []
        classes: List[ClassInfo] = []
        imports: List[ImportInfo] = []
        symbols: List[str] = []

        for m in re.finditer(r'import\s+(?:\(\s*([^)]+)\s*\)|"([^"]+)")', source_code, re.DOTALL):
            ln = self._line_number_at(source_code, m.start())
            if m.group(2):
                imports.append(ImportInfo(source=m.group(2), imported_names=[m.group(2)], is_from_import=False, line_number=ln, raw_statement=m.group(0).strip()))
            elif m.group(1):
                for pkg_m in re.finditer(r'"([^"]+)"', m.group(1)):
                    pkg = pkg_m.group(1)
                    imports.append(ImportInfo(source=pkg, imported_names=[pkg], is_from_import=False, line_number=ln, raw_statement=f'import "{pkg}"'))

        for m in re.finditer(r"func\s+(?:\([^)]+\)\s*)?(?P<name>[A-Za-z_]\w*)\s*\(", source_code):
            name = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            functions.append(FunctionInfo(name=name, start_line=ln, end_line=ln))
            symbols.append(name)

        for m in re.finditer(r"type\s+(?P<name>[A-Za-z_]\w*)\s+(?:struct|interface)\b", source_code):
            cname = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            classes.append(ClassInfo(name=cname, start_line=ln, end_line=ln))
            symbols.append(cname)

        return FileIndexResponse(
            file_path=relative_path,
            language="Go",
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=sorted(set(symbols)),
            parsing_status="success" if source_code.strip() else "empty",
        )

    def _parse_jvm_source(
        self,
        source_code: str,
        relative_path: str,
        language: str,
        file_size: int,
        line_count: int,
        file_hash: str,
    ) -> FileIndexResponse:
        functions: List[FunctionInfo] = []
        classes: List[ClassInfo] = []
        imports: List[ImportInfo] = []
        symbols: List[str] = []

        for m in re.finditer(r"import\s+(?:static\s+)?(?P<pkg>[A-Za-z0-9_.*]+)\s*;?", source_code):
            ln = self._line_number_at(source_code, m.start())
            pkg = m.group("pkg")
            imports.append(ImportInfo(source=pkg, imported_names=[pkg.split(".")[-1]], is_from_import=True, line_number=ln, raw_statement=m.group(0).strip()))

        for m in re.finditer(r"\b(?:class|interface|record|enum)\s+(?P<name>[A-Za-z_]\w*)", source_code):
            cname = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            classes.append(ClassInfo(name=cname, start_line=ln, end_line=ln))
            symbols.append(cname)

        for m in re.finditer(r"\b(?:public|private|protected)\s+(?:static\s+)?[\w<>\[\], ?]+\s+(?P<name>[a-zA-Z_]\w*)\s*\(", source_code):
            name = m.group("name")
            if name in {"if", "for", "while", "switch", "catch"}:
                continue
            ln = self._line_number_at(source_code, m.start())
            functions.append(FunctionInfo(name=name, start_line=ln, end_line=ln))
            symbols.append(name)

        return FileIndexResponse(
            file_path=relative_path,
            language=language,
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=sorted(set(symbols)),
            parsing_status="success" if source_code.strip() else "empty",
        )

    def _parse_csharp_source(
        self,
        source_code: str,
        relative_path: str,
        file_size: int,
        line_count: int,
        file_hash: str,
    ) -> FileIndexResponse:
        functions: List[FunctionInfo] = []
        classes: List[ClassInfo] = []
        imports: List[ImportInfo] = []
        symbols: List[str] = []

        for m in re.finditer(r"^\s*using\s+(?P<ns>[A-Za-z0-9_.]+)\s*;", source_code, re.MULTILINE):
            ln = self._line_number_at(source_code, m.start())
            ns = m.group("ns")
            imports.append(ImportInfo(source=ns, imported_names=[ns.split(".")[-1]], is_from_import=True, line_number=ln, raw_statement=m.group(0).strip()))

        for m in re.finditer(r"\b(?:class|interface|record)\s+(?P<name>[A-Za-z_]\w*)", source_code):
            cname = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            classes.append(ClassInfo(name=cname, start_line=ln, end_line=ln))
            symbols.append(cname)

        for m in re.finditer(r"\b(?:public|private|protected|internal)\s+(?:async\s+)?[\w<>\[\], ?]+\s+(?P<name>[A-Za-z_]\w*)\s*\(", source_code):
            name = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            functions.append(FunctionInfo(name=name, start_line=ln, end_line=ln, is_async="async" in m.group(0)))
            symbols.append(name)

        return FileIndexResponse(
            file_path=relative_path,
            language="C#",
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=sorted(set(symbols)),
            parsing_status="success" if source_code.strip() else "empty",
        )

    def _parse_php_source(
        self,
        source_code: str,
        relative_path: str,
        file_size: int,
        line_count: int,
        file_hash: str,
    ) -> FileIndexResponse:
        functions: List[FunctionInfo] = []
        classes: List[ClassInfo] = []
        imports: List[ImportInfo] = []
        symbols: List[str] = []

        for m in re.finditer(r"^\s*use\s+(?P<ns>[A-Za-z0-9_\\]+)\s*;", source_code, re.MULTILINE):
            ln = self._line_number_at(source_code, m.start())
            ns = m.group("ns")
            imports.append(ImportInfo(source=ns, imported_names=[ns.split("\\")[-1]], is_from_import=True, line_number=ln, raw_statement=m.group(0).strip()))

        for m in re.finditer(r"\bclass\s+(?P<name>[A-Za-z_]\w*)", source_code):
            cname = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            classes.append(ClassInfo(name=cname, start_line=ln, end_line=ln))
            symbols.append(cname)

        for m in re.finditer(r"\bfunction\s+(?P<name>[A-Za-z_]\w*)\s*\(", source_code):
            name = m.group("name")
            ln = self._line_number_at(source_code, m.start())
            functions.append(FunctionInfo(name=name, start_line=ln, end_line=ln))
            symbols.append(name)

        return FileIndexResponse(
            file_path=relative_path,
            language="PHP",
            size_bytes=file_size,
            line_count=line_count,
            file_hash=file_hash,
            functions=functions,
            classes=classes,
            imports=imports,
            symbols=sorted(set(symbols)),
            parsing_status="success" if source_code.strip() else "empty",
        )
