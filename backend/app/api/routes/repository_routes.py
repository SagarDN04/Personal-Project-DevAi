"""Repository ingestion, extraction, and structural analysis API routes.

Provides endpoints for uploading ZIP archives, safely extracting them into
isolated workspaces, and inspecting analyzed project structures.
"""

import json
import logging
from pathlib import Path
from typing import List
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.agents.path_safety import is_symlink_or_reparse_point
from app.core.config import Settings, get_settings
from app.schemas.repository_schema import RepositoryAnalysisResponse, RepositoryInfoResponse
from app.services.repository_service import (
    RepositorySecurityError,
    RepositoryService,
    get_repository_service,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/repository", tags=["Repository Analysis"])


@router.get(
    "",
    response_model=List[RepositoryAnalysisResponse],
    status_code=status.HTTP_200_OK,
    summary="List analyzed repository workspaces",
    description="Returns stored analysis metadata for uploaded repository workspaces without exposing host paths.",
)
async def list_repositories(
    settings: Settings = Depends(get_settings),
) -> List[RepositoryAnalysisResponse]:
    """List analyzed repositories persisted in WORKSPACE_DIR."""
    ws_root = Path(settings.WORKSPACE_DIR)
    if not ws_root.is_dir():
        return []

    entries: list[tuple[float, RepositoryAnalysisResponse]] = []
    for entry in ws_root.iterdir():
        if is_symlink_or_reparse_point(entry) or not entry.is_dir():
            continue
        meta_path = entry / "devpilot_analysis.json"
        if is_symlink_or_reparse_point(meta_path) or not meta_path.is_file():
            continue
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            entries.append((meta_path.stat().st_mtime, RepositoryAnalysisResponse(**data)))
        except Exception as exc:
            logger.debug("Skipping unreadable repository metadata in '%s': %s", entry.name, exc)

    entries.sort(key=lambda item: item[0], reverse=True)
    return [repo for _, repo in entries]


@router.post(
    "/upload",
    response_model=RepositoryAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and analyze a repository ZIP archive",
    description=(
        "Accepts a project ZIP archive, validates safety constraints, extracts it into "
        "an isolated workspace, detects programming languages and frameworks, builds the file tree, "
        "and generates an AI-powered repository summary via Groq."
    ),
    responses={
        201: {
            "description": "Repository extracted and analyzed successfully.",
            "model": RepositoryAnalysisResponse,
        },
        400: {"description": "Invalid archive, size limit exceeded, or malicious path traversal (Zip Slip)."},
        500: {"description": "Internal server error during repository processing."},
    },
)
async def upload_repository(
    file: UploadFile = File(..., description="ZIP archive of the software project to analyze"),
    repo_service: RepositoryService = Depends(get_repository_service),
    settings: Settings = Depends(get_settings),
) -> RepositoryAnalysisResponse:
    """Handle ZIP upload, extraction, and automated repository analysis.

    Args:
        file: Uploaded file object.
        repo_service: RepositoryService dependency.
        settings: Application settings.

    Returns:
        RepositoryAnalysisResponse containing structural metadata and AI summary.
    """
    filename = file.filename or "project.zip"

    if not filename.lower().endswith(".zip"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file format for '{filename}'. Only .zip archives are permitted.",
        )

    try:
        # Read uploaded bytes asynchronously
        content = await file.read()

        if len(content) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded archive file is empty.",
            )

        if len(content) > settings.MAX_UPLOAD_SIZE_BYTES:
            max_mb = settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Uploaded file exceeds the maximum allowed size of {max_mb} MB.",
            )

        logger.info("Processing repository upload: '%s' (%d bytes)", filename, len(content))
        analysis_data = repo_service.process_zip_upload(filename=filename, content=content)

        return RepositoryAnalysisResponse(**analysis_data)

    except HTTPException:
        raise

    except ValueError as exc:
        logger.warning("Validation error on repository upload '%s': %s", filename, exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except RepositorySecurityError as exc:
        logger.error("Security violation detected during extraction of '%s': %s", filename, exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Security violation: {str(exc)}",
        ) from exc

    except Exception as exc:
        logger.exception("Unexpected error while analyzing repository '%s': %s", filename, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while processing and analyzing the repository archive.",
        ) from exc


@router.get(
    "/{repository_id}",
    response_model=RepositoryAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Get analysis for an existing repository workspace",
    description="Retrieve cached structural analysis and AI summary for a previously uploaded repository.",
    responses={
        200: {"description": "Repository analysis retrieved."},
        404: {"description": "Repository workspace not found."},
    },
)
async def get_repository_analysis(
    repository_id: str,
    settings: Settings = Depends(get_settings),
) -> RepositoryAnalysisResponse:
    """Retrieve existing analysis metadata for a repository ID."""
    metadata_path = Path(settings.WORKSPACE_DIR) / repository_id / "devpilot_analysis.json"

    if not metadata_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Repository workspace with ID '{repository_id}' does not exist or has not been analyzed.",
        )

    try:
        with open(metadata_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return RepositoryAnalysisResponse(**data)
    except Exception as exc:
        logger.error("Failed to read analysis metadata for repository '%s': %s", repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve stored repository analysis.",
        ) from exc

