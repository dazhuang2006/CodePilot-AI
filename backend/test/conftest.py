"""pytest 全局夹具。

测试会构造真实的 Agent 图（用于验证装配），那些图在运行时会把
trace / audit / 应用日志写进真实的 logs/ 目录。
这里统一关掉，避免测试污染运行时数据。
"""

import os

# 必须在任何 Settings() 之前设置：get_settings 有 lru_cache，构造过一次就不再读环境
os.environ.setdefault("CODEPILOT_AGENT_TRACE_ENABLED", "false")
os.environ.setdefault("CODEPILOT_LOG_TO_FILE", "false")
# 测试里的 TestClient 模拟本机来源；把 token 置空，避免受 .env 影响
os.environ.setdefault("CODEPILOT_API_TOKEN", "")
