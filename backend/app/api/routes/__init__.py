"""Routes package for DevPilot AI API."""

from app.api.routes.ai_routes import router as ai_router
from app.api.routes.auth_routes import router as auth_router
from app.api.routes.repository_routes import router as repository_router
from app.api.routes.code_intelligence_routes import router as code_intelligence_router
from app.api.routes.planning_routes import router as planning_router
from app.api.routes.execution_routes import router as execution_router
from app.api.routes.validation_routes import router as validation_router

__all__ = [
    "ai_router",
    "auth_router",
    "repository_router",
    "code_intelligence_router",
    "planning_router",
    "execution_router",
    "validation_router",
]
