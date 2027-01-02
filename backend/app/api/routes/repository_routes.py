"""Repository ingestion, extraction, and structural analysis API routes.

Provides endpoints for uploading ZIP archives, safely extracting them into
isolated workspaces, and inspecting analyzed project structures.
"""

import json
import logging
from pathlib import Path
from typing import List, Tuple
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.formparsers import MultiPartException

from app.agents.path_safety import is_symlink_or_reparse_point
from app.core.config import Settings, get_settings
from app.core.security import ActorContext, authorize_route_repository_access, get_current_actor
from app.schemas.repository_schema import (
    BulkDeleteRequest,
    BulkDeleteResponse,
    CreateProjectRequest,
    CreateProjectResponse,
    DeleteResponse,
    InitEmptyProjectRequest,
    ProjectTemplateInfo,
    RepositoryAnalysisResponse,
    RepositoryInfoResponse,
    is_valid_uuid,
)
from app.services.project_scaffolder import ProjectScaffolder
from app.services.repository_service import (
    RepositorySecurityError,
    RepositoryService,
    get_repository_service,
)
from app.services.workspace_manager import WorkspaceManager, get_workspace_manager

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
    repo_service: RepositoryService = Depends(get_repository_service),
    actor: ActorContext = Depends(get_current_actor),
) -> List[RepositoryAnalysisResponse]:
    """List analyzed repositories accessible to the authenticated user or organization."""
    rows = repo_service.list_repositories_for_actor(actor)
    entries: List[RepositoryAnalysisResponse] = []
    for data in rows:
        try:
            entries.append(RepositoryAnalysisResponse(**data))
        except Exception as exc:
            logger.debug("Skipping unreadable repository metadata: %s", exc)
    return entries


@router.get(
    "/templates",
    response_model=List[ProjectTemplateInfo],
    status_code=status.HTTP_200_OK,
    summary="List available autonomous project scaffold templates",
    description="Returns supported project stacks and starter templates for autonomous initialization.",
)
async def list_project_templates() -> List[ProjectTemplateInfo]:
    """Return available project templates."""
    return [
        ProjectTemplateInfo(
            template_id=t.template_id,
            label=t.label,
            description=t.description,
            languages=t.languages,
            frameworks=t.frameworks,
            environment_steps=t.environment_steps,
        )
        for t in ProjectScaffolder.list_templates()
    ]


@router.post(
    "/create",
    response_model=CreateProjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Autonomously create, scaffold, and index a new project workspace",
    description=(
        "Creates an isolated workspace, scaffolds stack-appropriate files and configs, "
        "registers the workspace, runs repository scanning, and generates AST code intelligence."
    ),
    responses={
        201: {"description": "Project workspace created and indexed.", "model": CreateProjectResponse},
        400: {"description": "Invalid project name, unsupported template, or security violation."},
        500: {"description": "Failed to initialize project workspace."},
    },
)
async def create_project_workspace(
    request: CreateProjectRequest,
    workspace_manager: WorkspaceManager = Depends(get_workspace_manager),
    actor: ActorContext = Depends(get_current_actor),
) -> CreateProjectResponse:
    """Autonomously allocate, scaffold, register, and AST-index a new project."""
    try:
        if request.organization_id and request.organization_id not in actor.organization_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not a member of the specified organization.",
            )
        data = workspace_manager.create_project(
            project_name=request.project_name,
            description=request.description,
            project_type=request.project_type,
            authorize_env_init=request.authorize_env_init,
            owner_user_id=actor.user_id,
            organization_id=request.organization_id,
        )
        return CreateProjectResponse(**data)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except RepositorySecurityError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Security violation: {str(exc)}",
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error creating project '%s': %s", request.project_name, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create and initialize project workspace.",
        ) from exc


@router.post(
    "/init-empty",
    response_model=RepositoryAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register an explicitly opened empty local directory as a new project",
    description=(
        "Initializes a new greenfield DevPilot project bound to an empty local directory "
        "without writing any files into that directory until execution changes are finalized."
    ),
)
async def init_empty_project(
    request: InitEmptyProjectRequest,
    repo_service: RepositoryService = Depends(get_repository_service),
    actor: ActorContext = Depends(get_current_actor),
) -> RepositoryAnalysisResponse:
    """Register an explicitly opened empty local folder as a new project workspace."""
    try:
        if request.organization_id and request.organization_id not in actor.organization_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not a member of the specified organization.",
            )
        data = repo_service.init_empty_local_project(
            folder_name=request.folder_name,
            target_directory=request.target_directory,
            project_type=request.project_type,
            initial_requirements=request.initial_requirements,
            owner_user_id=actor.user_id,
            organization_id=request.organization_id,
        )
        return RepositoryAnalysisResponse(**data)
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Security violation: {str(exc)}",
        ) from exc
    except (ValueError, RepositorySecurityError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Unexpected error initializing empty project '%s': %s", request.folder_name, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to initialize empty local folder project.",
        ) from exc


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
    actor: ActorContext = Depends(get_current_actor),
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
        analysis_data = repo_service.process_zip_upload(
            filename=filename,
            content=content,
            owner_user_id=actor.user_id,
        )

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


@router.post(
    "/import-folder",
    response_model=RepositoryAnalysisResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Import and analyze a local project folder",
    description=(
        "Accepts files and relative paths from a user-selected local project folder, "
        "validates path safety and size/count limits, filters ignored directories, "
        "and runs the standard repository analysis and summarization pipeline."
    ),
    responses={
        201: {
            "description": "Local folder imported and analyzed successfully.",
            "model": RepositoryAnalysisResponse,
        },
        400: {"description": "Invalid folder import request, size/file limit exceeded, or path traversal blocked."},
        500: {"description": "Internal server error during folder import."},
    },
)
async def import_local_folder(
    request: Request,
    repo_service: RepositoryService = Depends(get_repository_service),
    settings: Settings = Depends(get_settings),
    actor: ActorContext = Depends(get_current_actor),
) -> RepositoryAnalysisResponse:
    """Handle multipart local folder upload with strict path-safety and limit enforcement."""
    max_files = int(settings.MAX_FOLDER_IMPORT_FILES)
    max_bytes = int(settings.MAX_FOLDER_IMPORT_BYTES)

    try:
        try:
            async with request.form(
                max_files=max_files + 5,
                max_fields=(max_files * 2) + 25,
                max_part_size=max_bytes,
            ) as form:
                raw_folder_name = form.get("folder_name")
                if not isinstance(raw_folder_name, str) or not raw_folder_name.strip():
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="folder_name is required.",
                    )

                try:
                    client_skipped_count = max(0, int(str(form.get("skipped_ignored_count") or "0")))
                except ValueError:
                    client_skipped_count = 0

                raw_target_dir = form.get("target_directory")
                target_directory = raw_target_dir if isinstance(raw_target_dir, str) and raw_target_dir.strip() else None

                relative_paths = [
                    value for value in form.getlist("relative_paths") if isinstance(value, str)
                ]
                uploaded_files = [
                    item for item in form.getlist("files") if isinstance(item, StarletteUploadFile)
                ]

                if len(uploaded_files) != len(relative_paths):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Mismatched files and relative_paths counts in folder import request.",
                    )

                if len(uploaded_files) > max_files:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Selected folder exceeds the maximum allowed limit of {max_files} files.",
                    )

                file_entries: List[Tuple[str, bytes]] = []
                total_bytes = 0
                client_failed_count = 0
                for rel_path, upload in zip(relative_paths, uploaded_files):
                    try:
                        content = await upload.read()
                    except Exception:
                        client_failed_count += 1
                        continue
                    total_bytes += len(content)
                    if total_bytes > max_bytes:
                        max_mb = max(1, max_bytes // (1024 * 1024))
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Selected folder exceeds the maximum allowed import size of {max_mb} MB.",
                        )
                    file_entries.append((rel_path, content))

                logger.info(
                    "Processing local folder import: '%s' (%d files, %d bytes, client_skipped=%d)",
                    raw_folder_name,
                    len(file_entries),
                    total_bytes,
                    client_skipped_count,
                )
                analysis_data = repo_service.process_folder_import(
                    folder_name=raw_folder_name,
                    file_entries=file_entries,
                    owner_user_id=actor.user_id,
                    client_skipped_count=client_skipped_count,
                    client_failed_count=client_failed_count,
                    target_directory=target_directory,
                )
                return RepositoryAnalysisResponse(**analysis_data)
        except (PermissionError, FileNotFoundError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid destination directory: {str(exc)}",
            ) from exc
        except MultiPartException as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid or oversized folder import payload: {str(exc)}",
            ) from exc

    except HTTPException:
        raise
    except ValueError as exc:
        logger.warning("Validation error during folder import: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except RepositorySecurityError as exc:
        logger.error("Security violation during folder import: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Security violation: {str(exc)}",
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during folder import: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while importing the local folder.",
        ) from exc


@router.get(
    "/{repository_id}/file",
    status_code=status.HTTP_200_OK,
    summary="Read a non-secret source file inside an authorized repository workspace",
)
async def get_repository_file(
    repository_id: str,
    path: str,
    repo_service: RepositoryService = Depends(get_repository_service),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
):
    """Safely read raw text content of a workspace file for an authorized user."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="read_file"
    )
    try:
        return repo_service.read_repository_file(repository_id, path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RepositorySecurityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Security violation: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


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
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> RepositoryAnalysisResponse:
    """Retrieve existing analysis metadata for a repository ID."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_repository"
    )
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


@router.delete(
    "/bulk",
    response_model=BulkDeleteResponse,
    status_code=status.HTTP_200_OK,
    summary="Bulk delete multiple repository workspaces",
    description="Deletes any number of repositories in controlled batches with partial failure reporting.",
    responses={
        200: {"description": "Bulk deletion completed (check response for individual results)."},
        400: {"description": "Invalid request (empty list or invalid ID format)."},
        500: {"description": "Internal server error."},
    },
)
async def bulk_delete_repositories(
    request: BulkDeleteRequest,
    repo_service: RepositoryService = Depends(get_repository_service),
    actor: ActorContext = Depends(get_current_actor),
) -> BulkDeleteResponse:
    """Bulk delete multiple repository workspaces."""
    if not request.repository_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="repository_ids list cannot be empty",
        )

    seen_keys = set()
    unique_ids: List[str] = []
    for raw_id in request.repository_ids:
        repo_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if not is_valid_uuid(repo_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid repository ID format: '{raw_id}'",
            )
        key = repo_id.lower()
        if key not in seen_keys:
            seen_keys.add(key)
            unique_ids.append(repo_id)

    return repo_service.delete_repositories(unique_ids, actor=actor)


@router.delete(
    "/{repository_id}",
    response_model=DeleteResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete a single repository workspace",
    description="Permanently removes the repository workspace, extracted files, and analysis metadata.",
    responses={
        200: {"description": "Repository deleted successfully."},
        400: {"description": "Invalid repository ID format."},
        404: {"description": "Repository workspace not found."},
        500: {"description": "Failed to delete repository."},
    },
)
async def delete_repository(
    repository_id: str,
    repo_service: RepositoryService = Depends(get_repository_service),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> DeleteResponse:
    """Delete a single repository workspace."""
    if not is_valid_uuid(repository_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid repository ID format: '{repository_id}'",
        )

    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="delete_repository"
    )
    success, message = repo_service.delete_repository(repository_id, actor=actor)

    if not success:
        lowered = message.lower()
        if "not found" in lowered:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=message,
            )
        if "invalid repository id" in lowered or "security violation" in lowered:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=message,
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=message,
        )

    return DeleteResponse(success=True, repository_id=repository_id, message=message)

