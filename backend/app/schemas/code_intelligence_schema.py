"""Pydantic schemas for code intelligence, AST parsing, dependency graphs, and symbol resolution."""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ParameterInfo(BaseModel):
    """Schema representing a function parameter."""

    name: str = Field(..., description="Parameter name.")
    type_annotation: Optional[str] = Field(None, description="Type annotation string if provided.")
    default_value: Optional[str] = Field(None, description="Default parameter value expression if present.")


class FunctionInfo(BaseModel):
    """Schema representing an extracted function or method."""

    name: str = Field(..., description="Function or method name.")
    parameters: List[ParameterInfo] = Field(default_factory=list, description="List of declared parameters.")
    return_type: Optional[str] = Field(None, description="Return type annotation string if provided.")
    docstring: Optional[str] = Field(None, description="Extracted docstring text.")
    start_line: int = Field(..., description="Starting line number (1-indexed).")
    end_line: int = Field(..., description="Ending line number (inclusive).")
    is_async: bool = Field(default=False, description="Whether the function is an async def coroutine.")
    is_nested: bool = Field(default=False, description="Whether the function is declared within another function or class.")
    parent_scope: Optional[str] = Field(None, description="Enclosing class or function scope name.")


class ClassInfo(BaseModel):
    """Schema representing an extracted class definition."""

    name: str = Field(..., description="Class name.")
    base_classes: List[str] = Field(default_factory=list, description="Names of inherited base classes.")
    docstring: Optional[str] = Field(None, description="Extracted docstring text.")
    start_line: int = Field(..., description="Starting line number (1-indexed).")
    end_line: int = Field(..., description="Ending line number (inclusive).")
    methods: List[FunctionInfo] = Field(default_factory=list, description="Methods declared within the class.")
    nested_classes: List[str] = Field(default_factory=list, description="Names of nested classes defined inside.")


class ImportInfo(BaseModel):
    """Schema representing an import statement."""

    source: str = Field(..., description="Imported module path or package name.")
    imported_names: List[str] = Field(default_factory=list, description="Specific symbol names imported.")
    alias: Optional[str] = Field(None, description="Import alias if specified with 'as'.")
    is_from_import: bool = Field(default=False, description="Whether this is a 'from ... import ...' statement.")
    level: int = Field(default=0, description="Relative import level (dots: 0 for absolute, 1 for '.', 2 for '..').")
    line_number: int = Field(..., description="Line number of the import statement.")
    raw_statement: str = Field(..., description="Normalized import statement text.")


class FileIndexResponse(BaseModel):
    """Schema representing the index of an individual source code file."""

    file_path: str = Field(..., description="Relative file path from project root (forward slashes).")
    language: str = Field(..., description="Detected programming language.")
    size_bytes: int = Field(..., description="File size in bytes.")
    line_count: int = Field(..., description="Total line count.")
    file_hash: str = Field(..., description="SHA-256 checksum of file content.")
    functions: List[FunctionInfo] = Field(default_factory=list, description="Functions defined in the file.")
    classes: List[ClassInfo] = Field(default_factory=list, description="Classes defined in the file.")
    imports: List[ImportInfo] = Field(default_factory=list, description="Imports declared in the file.")
    symbols: List[str] = Field(default_factory=list, description="All declared symbols (classes, functions, methods).")
    parsing_status: str = Field(
        default="success",
        description="Status of AST parsing: 'success', 'syntax_error', 'empty', 'skipped', or 'error'.",
    )
    parsing_error: Optional[str] = Field(None, description="Error description if parsing failed.")


class ImportRelationshipResponse(BaseModel):
    """Schema representing an import relationship between modules."""

    source_file: str = Field(..., description="Source file declaring the import (relative path).")
    imported_module: str = Field(..., description="Imported module string as written in source code.")
    imported_symbol: Optional[str] = Field(None, description="Specific symbol imported if applicable.")
    resolved_target_file: Optional[str] = Field(None, description="Resolved relative file path if internal.")
    import_type: str = Field(..., description="'internal', 'external', or 'unresolved'.")
    statement: str = Field(..., description="Import statement text.")
    line_number: int = Field(..., description="Line number where import occurs.")


class CircularDependencyInfo(BaseModel):
    """Schema representing a detected circular dependency cycle."""

    cycle: List[str] = Field(..., description="Ordered list of file paths forming the circular reference cycle.")
    description: str = Field(..., description="Human-readable description of the circular dependency.")


class DependencyGraphResponse(BaseModel):
    """Schema representing the directed dependency graph of the codebase."""

    repository_id: str = Field(..., description="Repository workspace identifier.")
    nodes: List[str] = Field(default_factory=list, description="List of all indexed file paths in the graph.")
    edges: List[Dict[str, Any]] = Field(default_factory=list, description="Directed edges with source, target, and imported symbols.")
    adjacency_list: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="Adjacency list mapping source file to list of imported internal files.",
    )
    internal_dependencies_count: int = Field(default=0, description="Total internal dependency connections.")
    external_dependencies: List[str] = Field(default_factory=list, description="Unique third-party/standard packages detected.")
    circular_dependencies: List[CircularDependencyInfo] = Field(
        default_factory=list,
        description="List of detected circular dependency chains.",
    )


class SymbolItem(BaseModel):
    """Schema for a single resolved symbol entry."""

    name: str = Field(..., description="Symbol identifier.")
    kind: str = Field(..., description="Symbol kind: 'function', 'class', or 'method'.")
    file_path: str = Field(..., description="Relative file path where the symbol is defined.")
    line_number: int = Field(..., description="Line number of symbol definition.")
    end_line: int = Field(..., description="Ending line number.")
    signature: Optional[str] = Field(None, description="Function or method signature string.")
    docstring: Optional[str] = Field(None, description="Symbol docstring summary.")
    parent: Optional[str] = Field(None, description="Parent class name for methods.")


class SymbolResponse(BaseModel):
    """Schema representing all extracted symbols across the repository."""

    repository_id: str = Field(..., description="Repository workspace identifier.")
    total_symbols: int = Field(default=0, description="Total number of extracted symbols.")
    total_functions: int = Field(default=0, description="Total number of functions.")
    total_classes: int = Field(default=0, description="Total number of classes.")
    total_methods: int = Field(default=0, description="Total number of methods.")
    symbols: List[SymbolItem] = Field(default_factory=list, description="Flat list of all extracted symbols.")


class CodebaseIndexResponse(BaseModel):
    """Schema representing the complete codebase index for a repository."""

    repository_id: str = Field(..., description="Repository workspace identifier.")
    repository_name: str = Field(..., description="Repository name.")
    total_files_indexed: int = Field(default=0, description="Number of source files successfully indexed.")
    total_lines_of_code: int = Field(default=0, description="Total lines of code across indexed files.")
    indexed_languages: List[str] = Field(default_factory=list, description="Languages present in indexed files.")
    total_functions: int = Field(default=0, description="Total number of functions.")
    total_classes: int = Field(default=0, description="Total number of classes.")
    total_methods: int = Field(default=0, description="Total number of methods.")
    files: List[FileIndexResponse] = Field(default_factory=list, description="File-level index details.")
    summary: Optional[str] = Field(None, description="Executive summary of codebase architecture.")
    created_at: str = Field(..., description="ISO 8601 timestamp of index generation.")

