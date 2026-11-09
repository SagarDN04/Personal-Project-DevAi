"""Routes package for DevPilot AI API."""

from app.api.routes.ai_routes import router as ai_router
from app.api.routes.repository_routes import router as repository_router

__all__ = ["ai_router", "repository_router"]
