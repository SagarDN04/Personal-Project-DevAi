"""Main FastAPI application entrypoint for DevPilot AI.

Configures application metadata, CORS middleware, API route registration,
and system health-check endpoints.
"""

import logging
from contextlib import asynccontextmanager
from typing import Dict, Any

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.ai_routes import router as ai_router
from app.api.routes.auth_routes import router as auth_router
from app.api.routes.repository_routes import router as repository_router
from app.api.routes.code_intelligence_routes import router as code_intelligence_router
from app.api.routes.planning_routes import router as planning_router
from app.api.routes.execution_routes import router as execution_router
from app.api.routes.validation_routes import router as validation_router
from app.core.config import get_settings
from app.core.database import get_engine_and_sessionmaker
from app.schemas.ai_schema import HealthResponse

# Configure root logger
settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("devpilot.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for startup and shutdown events."""
    logger.info("Initializing %s v%s...", settings.PROJECT_NAME, settings.API_VERSION)
    logger.info("Environment: %s", settings.ENVIRONMENT)
    logger.info("Groq Model: %s", settings.GROQ_MODEL)
    logger.info("Groq API configured: %s", settings.is_groq_configured)
    logger.info("Allowed CORS origins: %s", settings.ALLOWED_ORIGINS)
    get_engine_and_sessionmaker(settings)
    yield
    logger.info("Shutting down %s...", settings.PROJECT_NAME)


app = FastAPI(
    title=settings.PROJECT_NAME,
    description=settings.DESCRIPTION,
    version=settings.API_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# Configure CORS Middleware for frontend integration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API routers
app.include_router(auth_router)
app.include_router(ai_router)
app.include_router(repository_router)
app.include_router(code_intelligence_router)
app.include_router(planning_router)
app.include_router(execution_router)
app.include_router(validation_router)


@app.get(
    "/",
    status_code=status.HTTP_200_OK,
    summary="Application Welcome & Status",
    description="Returns a welcome message, system status, and link to interactive API documentation.",
    tags=["General"],
)
async def root() -> Dict[str, Any]:
    """Root endpoint welcoming users and providing system info."""
    return {
        "message": "Welcome to DevPilot AI - Autonomous AI Software Engineer API",
        "status": "online",
        "version": settings.API_VERSION,
        "docs_url": "/docs",
    }


@app.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Service Health Check",
    description="Checks the health status of the backend application and Groq integration.",
    tags=["General"],
)
async def health_check() -> HealthResponse:
    """Health check endpoint reporting API and LLM provider readiness."""
    return HealthResponse(
        status="healthy",
        app=settings.PROJECT_NAME,
        version=settings.API_VERSION,
        groq_configured=settings.is_groq_configured,
        groq_model=settings.GROQ_MODEL,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=True,
    )

