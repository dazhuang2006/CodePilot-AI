"""HTTP 层的两个闸门：token 与工作区白名单。

为什么不写成中间件：
它们依赖业务配置（哪些目录允许、token 配没配），做成依赖注入更直观，
也方便单独测试；而且能按路由粒度挂载——/health 不该需要 token。
"""

import secrets
from pathlib import Path

from fastapi import HTTPException, Request, status

from backend.app.core.settings import get_settings

TOKEN_HEADER = "X-CodePilot-Token"
_LOOPBACK = {"127.0.0.1", "::1"}


def require_token(request: Request) -> None:
    """校验请求身份。

    没配 token 时只允许本机访问——避免"忘了配就是全开放"。
    """
    settings = get_settings()
    expected = settings.api_token

    if expected is None or not expected.get_secret_value().strip():
        host = request.client.host if request.client else ""
        if host in _LOOPBACK:
            return
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "未配置 CODEPILOT_API_TOKEN，且请求不是来自本机",
        )

    provided = request.headers.get(TOKEN_HEADER, "")
    if not secrets.compare_digest(provided, expected.get_secret_value()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token 不正确")


def ensure_workspace_allowed(raw: str | None) -> Path | None:
    """工作区必须落在允许的根下面。None 表示调用方没给工作区。"""
    if not raw:
        return None

    path = Path(raw).expanduser().resolve()
    settings = get_settings()
    roots = [Path(settings.agent_clone_dir).resolve(), *settings.allowed_workspace_roots]

    for root in roots:
        try:
            path.relative_to(root)
            return path
        except ValueError:
            continue

    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        f"工作区不在允许范围内：{path}",
    )
