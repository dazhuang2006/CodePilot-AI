# CodePilot 沙箱镜像：只装 pytest，运行期断网。
# 目标仓库的额外依赖不在镜像里 —— 缺依赖时让 Agent 自己用 --ignore 或说明原因，
# 而不是为了装依赖给陌生代码开网络。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

RUN pip install --no-cache-dir "pytest>=9,<10"

WORKDIR /workspace
