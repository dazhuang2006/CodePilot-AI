"""fastapi入口"""
from fastapi import FastAPI

from backend.app.api.routes.agent import router as agent_router
from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.task import router as task_router
from backend.app.core.logging import configure_logging
from backend.app.core.settings import get_settings

def create_app()-> FastAPI:
    configure_logging()
    settings=get_settings()
    app = FastAPI(title=settings.app_name, version=settings.app_version)
    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(agent_router, prefix=settings.api_prefix)
    app.include_router(task_router, prefix=settings.api_prefix)
    return app
app = create_app()