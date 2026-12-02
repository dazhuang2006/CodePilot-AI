"""全局配置"""
import re
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings,SettingsConfigDict


# backend/app/core/settings.py -> parents[0]=core, [1]=app, [2]=backend, [3]=仓库根目录
BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config =SettingsConfigDict(
        env_file=PROJECT_ROOT/ ".env",
        env_file_encoding = 'utf-8',
        env_prefix = 'CODEPILOT_',
        extra='ignore',
    )
    #系统信息
    app_name: str = "CodePilot AI"
    app_version: str = "0.1.0"
    environment: str = "local"
    debug: bool = False
    api_prefix: str = '/api'

    #大模型配置
    llm_base_url: str
    llm_model: str
    llm_api_key: SecretStr | None = None
    llm_temperature: float = 0.2    #热度0-2，越靠近0越适合数理
    llm_max_retries: int = 2       #最大调用次数
    llm_timeout_seconds: float = 60.0  #最大反应时间

    #agent设置
    agent_max_model_calls: int = 20  # 单轮任务里模型最多被调几次（防死循环）
    agent_max_tool_calls: int = 30  # 单轮任务里工具最多被调几次
    agent_run_timeout_seconds: float = 120.0  # 单次 HTTP 请求允许的最长执行时间
    agent_tool_max_list_entries: int = 200  # list_dir 最多返回的条目数
    agent_tool_max_search_results: int = 50  # search_code 最多返回的匹配数
    agent_tool_outline_threshold_lines: int = 300  # 超过这个行数就先返回结构概览
    _MAX_OUTLINE_CHARS = 8000

    # ---- 上下文管理 ----

    agent_context_trigger_tokens: int = 60_000   # 输入 token 超过它才清理旧工具结果
    agent_context_keep_tool_results: int = 4     # 保留最近几条工具结果
    agent_context_placeholder: str = "[已清理：旧工具结果被压缩以节省上下文]"

    #工具传入限制，工作区
    agent_workspace_root:Path = PROJECT_ROOT
    agent_tool_max_read_bytes: int = 64_000
    agent_tool_max_read_lines: int =2_000
    # ---- GitHub ----
    github_token: SecretStr | None = None
    agent_clone_dir: Path = PROJECT_ROOT / "workspaces"
    agent_clone_timeout_seconds: float = 120.0
    agent_publish_enabled: bool = False #推送开关

    # ---- 执行与沙箱 ----
    agent_tool_exec_timeout_seconds: float = 120.0
    agent_tool_exec_max_output_chars: int = 6_000
    # ---- 审批与审计 ----
    agent_approval_mode: str = "auto"          # auto | cli | deny
    agent_audit_enabled: bool = True
    agent_audit_dir: Path = PROJECT_ROOT / "logs"
    # ---- 持久化 ----
    checkpoint_enabled: bool = True
    checkpoint_db_path: Path = PROJECT_ROOT / "data" / "checkpoints.sqlite3"
    # ---- 修复循环 ----
    agent_max_fix_attempts: int = 3  # 含首次，也就是最多重试 2 回
    agent_no_progress_limit: int = 2  # 连续这么多次失败指纹相同 → 提前终止
    # ---- 规则审（不花 token，只看 diff）----
    agent_review_enabled: bool = True
    agent_review_allow_test_edits: bool = False   # 默认不允许改测试文件
    agent_review_max_files: int = 5               # 超过只提示
    # ---- 轨迹 ----
    agent_trace_enabled: bool = True
    agent_trace_dir: Path = PROJECT_ROOT / "logs" / "traces"
    # ---- 日志 ----
    log_level: str = "INFO"
    log_to_file: bool = True
    log_dir: Path = PROJECT_ROOT / "logs"
    # ---- SQLite ----
    sqlite_busy_timeout_ms: int = 5_000
    # ---- 任务队列 ----
    agent_max_concurrent_tasks: int = 2  # 同时跑几个任务
    agent_task_queue_capacity: int = 20  # 排队上限，超了返回 429

    sandbox_enabled: bool = True                      # 走 Docker；设 false 回退宿主机
    sandbox_image: str = "codepilot-sandbox:latest"
    sandbox_memory: str = "512m"
    sandbox_cpus: str = "1"
    sandbox_pids_limit: int = 256
    sandbox_timeout_seconds: float = 180.0

    # ---- API 安全 ----
    api_token: SecretStr | None = None          # 配了就校验请求头；没配只允许本机
    agent_workspace_roots: str = ""             # 额外允许的工作区根，逗号或分号分隔

    # ---- MCP ----
    mcp_enabled: bool = False
    # JSON：{"github": {"transport": "streamable_http", "url": "...", "headers": {...}}}
    # headers 里支持 ${VAR} 占位，由环境变量注入，避免把 token 写进配置文件
    mcp_servers: str = ""
    # 只放行这些工具（裸名，逗号分隔）；留空 = 一个都不放行
    mcp_allowed_tools: str = (
        "search_code,search_issues,search_repositories,"
        "get_file_contents,issue_read,pull_request_read"
    )


    @property
    def llm_configured(self) -> bool:
        """是否具备调用模型的最小条件。
        property 不进 model_fields，也不进 repr。"""
        key = self.llm_api_key
        return key is not None and key.get_secret_value().strip() != ""

    @property
    def allowed_workspace_roots(self) -> list[Path]:
        """额外允许的工作区根；agent_clone_dir 由调用方另行加入。"""
        parts = re.split(r"[;,]", self.agent_workspace_roots)
        return [Path(item.strip()).expanduser().resolve() for item in parts if item.strip()]


@lru_cache
#这个相当于给函数写了缓存
def get_settings()->Settings:
    """返回Settings实例"""
    return Settings()