# CodePilot 沙箱镜像：git + pytest + ruff，运行期断网。
# 目标仓库的额外依赖不在镜像里 —— 缺依赖时让 Agent 自己用 --ignore 或说明原因，
# 而不是为了装依赖给陌生代码开网络。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

# git 是最高频的只读命令；ruff 用于静态检查
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "pytest>=9,<10" ruff

# 挂载进来的工作区属主不是容器用户，git 会报 dubious ownership
RUN git config --global --add safe.directory /workspace

WORKDIR /workspace
