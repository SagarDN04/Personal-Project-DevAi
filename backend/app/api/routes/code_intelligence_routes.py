"""Code Intelligence API routes for DevPilot AI.

Exposes endpoints for triggering codebase AST indexing, retrieving symbol definitions,
and querying directed dependency graphs.
"""

import logging
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings
from app.core.security import ActorContext, authorize_route_repository_access, get_current_actor
from app.schemas.code_intelligence_schema import (
    CodebaseIndexResponse,
    DependencyGraphResponse,
    SymbolResponse,
)
from app.services.code_indexer import CodeIndexer, get_code_indexer, resolve_code_indexer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/repository", tags=["Code Intelligence"])


@router.post(
    "/{repository_id}/index",
    response_model=CodebaseIndexResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate full file-level codebase index",
    description=(
        "Scans source files, computes SHA-256 hashes, performs static AST parsing, "
        "extracts functions, classes, and methods, resolves imports, and constructs "
        "a persistent repository index."
    ),
    responses={
        200: {"description": "Codebase index generated successfully.", "model": CodebaseIndexResponse},
        404: {"description": "Repository workspace not found."},
        500: {"description": "Internal error during AST indexing."},
    },
)
async def generate_codebase_index(
    repository_id: str,
    request: Request,
    indexer: CodeIndexer = Depends(get_code_indexer),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> CodebaseIndexResponse:
    """Generate or refresh file-level index for a repository."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="index_repository"
    )
    if (
        get_code_indexer not in request.app.dependency_overrides
        and Path(indexer.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        indexer = resolve_code_indexer(settings)
    try:
        return indexer.index_repository(repository_id=repository_id, force_reindex=True)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to generate index for %s: %s", repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred while indexing codebase: {str(exc)}",
        ) from exc


@router.get(
    "/{repository_id}/index",
    response_model=CodebaseIndexResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve codebase index",
    description="Returns the cached codebase index for the specified repository ID.",
    responses={
        200: {"description": "Codebase index retrieved successfully.", "model": CodebaseIndexResponse},
        404: {"description": "Repository workspace not found."},
    },
)
async def get_codebase_index(
    repository_id: str,
    request: Request,
    indexer: CodeIndexer = Depends(get_code_indexer),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> CodebaseIndexResponse:
    """Retrieve existing index metadata for a repository."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_index"
    )
    if (
        get_code_indexer not in request.app.dependency_overrides
        and Path(indexer.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        indexer = resolve_code_indexer(settings)
    try:
        return indexer.get_index(repository_id=repository_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to retrieve index for %s: %s", repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load codebase index: {str(exc)}",
        ) from exc


@router.get(
    "/{repository_id}/symbols",
    response_model=SymbolResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve extracted symbols",
    description="Returns all extracted classes, functions, and methods across the codebase.",
    responses={
        200: {"description": "Symbols retrieved successfully.", "model": SymbolResponse},
        404: {"description": "Repository workspace not found."},
    },
)
async def get_repository_symbols(
    repository_id: str,
    request: Request,
    indexer: CodeIndexer = Depends(get_code_indexer),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> SymbolResponse:
    """Retrieve all symbol definitions in the repository."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_symbols"
    )
    if (
        get_code_indexer not in request.app.dependency_overrides
        and Path(indexer.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        indexer = resolve_code_indexer(settings)
    try:
        return indexer.get_symbols(repository_id=repository_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to retrieve symbols for %s: %s", repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve symbols: {str(exc)}",
        ) from exc


@router.get(
    "/{repository_id}/dependencies",
    response_model=DependencyGraphResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve directed dependency graph",
    description="Returns file-level internal dependency graph, external packages, and detected cycles.",
    responses={
        200: {"description": "Dependency graph retrieved successfully.", "model": DependencyGraphResponse},
        404: {"description": "Repository workspace not found."},
    },
)
async def get_repository_dependencies(
    repository_id: str,
    request: Request,
    indexer: CodeIndexer = Depends(get_code_indexer),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> DependencyGraphResponse:
    """Retrieve dependency relationships and cycle analysis."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_dependencies"
    )
    if (
        get_code_indexer not in request.app.dependency_overrides
        and Path(indexer.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        indexer = resolve_code_indexer(settings)
    try:
        return indexer.get_dependencies(repository_id=repository_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to retrieve dependencies for %s: %s", repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve dependency graph: {str(exc)}",
        ) from exc

