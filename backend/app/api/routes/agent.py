import asyncio
import logging

from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field

from backend.app.core.llm import MissingLLMConfigError
from backend.app.core.settings import get_settings
from backend.app.agent.runner import async_run_agent

#日志记录
logger=logging.getLogger(__name__)

router=APIRouter(tags=["agent"])

class AgentRequest(BaseModel):
    question:str=Field(
        min_length=1,
        max_length=4000,
        description="用户问题"
    )

class AgentUsage(BaseModel):
    model_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    duration_ms: int

class AgentResponse(BaseModel):
    answer:str
    usage:AgentUsage

@router.post("/agent",response_model=AgentResponse,summary="agent执行一轮")
async def run_agent_endpoint(payload: AgentRequest)->AgentResponse:
    settings=get_settings()

    try:
        result = await asyncio.wait_for(
            async_run_agent(payload.question),
            timeout=settings.agent_run_timeout_seconds,
        )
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
        usage=AgentUsage(
            model_calls=result.model_calls,
            tool_calls=result.tool_calls,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            total_tokens=result.total_tokens,
            duration_ms=result.duration_ms

        ),
    )
