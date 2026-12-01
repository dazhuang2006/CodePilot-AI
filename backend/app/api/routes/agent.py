import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field

from backend.app.agent.integrations.github import GitHubError,clone, parse_url
from backend.app.api.security import ensure_workspace_allowed, require_token
from backend.app.core.llm import MissingLLMConfigError
from backend.app.core.settings import get_settings
from backend.app.agent.runner import async_run_agent

#日志记录
logger=logging.getLogger(__name__)

router=APIRouter(tags=["agent"], dependencies=[Depends(require_token)])

class AgentRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000, description="用户的开发需求或问题")
    workspace: str | None = Field(
        default=None,
        max_length=500,
        description="要分析的仓库目录（相对或绝对路径）；省略时用服务端默认工作区",
    )
    repo: str | None = Field(
        default=None,
        max_length=300,
        description="GitHub 仓库地址，例：https://github.com/pallets/itsdangerous",
    )
    thread_id: str | None = Field(
        default=None, max_length=64,
        description="会话标识；不填则新建一个，多轮对话要把返回的 thread_id 带回来",
    )

class AgentUsage(BaseModel):
    model_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    duration_ms: int


class AgentResponse(BaseModel):
    answer: str
    thread_id: str
    usage: AgentUsage

@router.post("/agent",response_model=AgentResponse,summary="agent执行一轮")
async def run_agent_endpoint(payload: AgentRequest)->AgentResponse:
    settings=get_settings()

    # 工作区校验放在 try 外面：HTTPException 不能被下面那个兜底 except 吞成 502
    allowed = ensure_workspace_allowed(payload.workspace)
    workspace = str(allowed) if allowed else None

    try:
        if payload.repo:
            repo = parse_url(payload.repo)
            dest = Path(settings.agent_clone_dir) / repo.name
            # 已经克隆过就复用，避免每次请求都重新下载
            workspace = str(dest if dest.is_dir() else clone(repo, dest))

        result = await asyncio.wait_for(
            async_run_agent(payload.question, workspace, payload.thread_id),
            timeout=settings.agent_run_timeout_seconds,
        )
    except GitHubError as exc:
        raise HTTPException(status_code=400, detail=f"仓库地址或克隆失败: {exc}")
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail=f"agent执行超过{settings.agent_run_timeout_seconds},已终止"

        )
    except MissingLLMConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception:
        # 完整堆栈只进服务端日志
        logger.exception("Agent 执行失败")
        raise HTTPException(status_code=502, detail="Agent 执行失败，请查看服务端日志")
    return AgentResponse(
        answer=result.answer,
        thread_id=result.thread_id,
        usage=AgentUsage(
            model_calls=result.model_calls,
            tool_calls=result.tool_calls,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            total_tokens=result.total_tokens,
            duration_ms=result.duration_ms

        ),
    )
