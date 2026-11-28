from functools import lru_cache
from langchain.chat_models import init_chat_model
from backend.app.core.settings import get_settings


class MissingLLMConfigError(RuntimeError):
    """
    模型异常抛出
    """
@lru_cache
def get_chat_model():
    settings=get_settings()
    if not settings.llm_configured:
        raise MissingLLMConfigError(
            "未配置 CODEPILOT_LLM_API_KEY，请在项目根目录 .env 中设置后重启进程"
        )

    return init_chat_model(
        settings.llm_model,
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        temperature=settings.llm_temperature,
        max_retries=settings.llm_max_retries,
        timeout=settings.llm_timeout_seconds,
    )
