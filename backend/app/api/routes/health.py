"""健康检测"""
from fastapi import APIRouter,Depends
from pydantic import BaseModel
from typing import Annotated
from backend.app.core.settings import Settings, get_settings

SettingsDep = Annotated[Settings, Depends(get_settings)]
#依赖注入，给一堆参数集合并起了别名并初始化


router = APIRouter(tags=["health"])
class HealthResponse(BaseModel):
    status: str
    version: str
    app:str
    environment: str


@router.get("/health", response_model=HealthResponse,summary='存活探针')
def health(settings: SettingsDep) -> HealthResponse:
    return HealthResponse(
        status="ok",
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )