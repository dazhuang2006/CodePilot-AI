"""fastapi入口"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.routes.agent import router as agent_router
from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.task import router as task_router
from backend.app.api.task_queue import get_queue
from backend.app.core.logging import configure_logging
from backend.app.core.settings import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动队列 worker，退出时收掉。

    队列 worker 必须在事件循环里启动，所以只能放这里——
    放在模块级会在没有运行中的 loop 时报错。
    """
    queue = get_queue()
    await queue.start()
    try:
        yield
    finally:
        await queue.stop()


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(agent_router, prefix=settings.api_prefix)
    app.include_router(task_router, prefix=settings.api_prefix)
    return app


app = create_app()
