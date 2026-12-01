# CodePilot AI

一个能自己读代码、改代码、跑测试、修到自己绿为止，然后开 PR 的软件工程 Agent。

- **会修**：给一个任务或 GitHub issue 链接，它在独立工作区里定位问题、改代码、跑测试；失败就把报错喂回模型重试（默认 3 次，连续两次同样失败会提前停）
- **会问**：动手改文件之前先暂停，等人工批准（`interrupt` + checkpointer，可跨进程恢复）
- **会交付**：修复通过后可自动建分支、提交、推送并开 PR
- **可回看**：每次运行都有轨迹（`logs/traces/`）、审计（`logs/audit.jsonl`）、应用日志（`logs/app.log`）

一次真实运行（本仓库实测）：

```
GitHub issue #6「首页件数显示错误」
  → 克隆仓库 → 定位 app.py:18 的 len(ITEMS)
  → 改成 sum(item["qty"] for item in ITEMS)
  → 沙箱里跑测试 7 passed
  → 分支 codepilot/issue6d → 推送 → PR #7（+1 / -1）
```

## 目录

```
CodePilot AI/
├── backend/
│   ├── app/
│   │   ├── agent/              # Agent 主体
│   │   │   ├── build.py        #   装配：模型 + 工具 + 中间件 → 图
│   │   │   ├── runner.py       #   跑一轮，返回回答与用量
│   │   │   ├── workspace.py    #   ContextVar 管"当前工作区"
│   │   │   ├── middleware/     #   审批 / 审计 / 轨迹
│   │   │   ├── graphs/         #   fix_loop（修复子图）、task_graph（生命周期主图）
│   │   │   ├── integrations/   #   GitHub、Docker 沙箱、发布
│   │   │   └── store/          #   SQLite checkpointer（同步 + 异步）
│   │   ├── api/
│   │   │   ├── routes/         #   health / agent / task
│   │   │   └── security.py     #   token 与工作区白名单
│   │   ├── core/               # 配置、日志、模型工厂
│   │   └── main.py             # FastAPI 入口
│   ├── tools/                  # 10 个 Agent 工具
│   ├── scripts/                # show_trace、smoke_agent
│   └── test/                   # 172 个测试
├── docker/sandbox.Dockerfile
├── frontend/                   # Vue 3 + TS + Vite + Monaco
├── main.py                     # 一键启动前后端
├── start.bat                   # Windows 双击入口
└── pyproject.toml              # 依赖与工具配置
```

### 代码分层

`app/agent/` 下的四个子包各自只做一件事，跨层调用方向永远是单向的：

| 包 | 职责 | 里面有什么 |
|---|---|---|
| `middleware/` | 在模型/工具调用前后插一脚 | `approval.py`（危险操作审批）、`audit.py`（JSONL 审计）、`trace.py`（执行轨迹） |
| `graphs/` | 流程编排 | `fix_loop.py`（改→验证→再改）、`task_graph.py`（prepare→approve→fix→publish→summarize） |
| `integrations/` | 外部系统 | `github.py`（API + git 命令）、`sandbox.py`（Docker 执行）、`publish.py`（分支/提交/PR） |
| `store/` | 持久化 | `persistence.py`（`SqliteSaver` 与 `AsyncSqliteSaver`） |

依赖方向：`api → graphs → integrations / store`，`middleware` 被 `build.py` 装配进 Agent。没有反向依赖，所以每一层都能单独测试。

## 快速开始

### 1. 环境

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.11+ | 开发环境实测 3.13 |
| Node.js | 18+ | 只给前端用 |
| Docker Desktop | 任意 | 沙箱执行用；不装会退化成在宿主机跑 |

### 2. 安装依赖

```powershell
cd "D:\python\xiangmu\CodePilot AI"
pip install -e ".[dev]"
```

想复现完全一致的版本：`uv pip sync requirements.lock`。

### 3. 配置 `.env`

```dotenv
# 模型（必填）
CODEPILOT_LLM_BASE_URL=https://api.deepseek.com
CODEPILOT_LLM_MODEL=deepseek-chat
CODEPILOT_LLM_API_KEY=sk-xxxx

# GitHub（要用 issue → PR 才需要）
CODEPILOT_GITHUB_TOKEN=ghp_xxxx

# 允许 Agent 改写的本地目录，多个用逗号或分号分隔
CODEPILOT_AGENT_WORKSPACE_ROOTS=D:\python\xiangmu\demo-shop

# 审批模式：auto（不暂停）/ interrupt（暂停等人工）/ cli（终端确认）/ deny（禁止破坏性操作）
CODEPILOT_AGENT_APPROVAL_MODE=interrupt

# HTTP 访问控制：不配只允许本机；配了则外部请求要带 X-CodePilot-Token
# CODEPILOT_API_TOKEN=一串随机字符
```

### 4. 构建沙箱镜像

```powershell
docker build -f docker/sandbox.Dockerfile -t codepilot-sandbox:latest .
```

### 5. 启动

一键（同时起后端 8000 与前端 5173）：

```powershell
.\start.bat
```

或分开起：

```powershell
python -m uvicorn backend.app.main:app --port 8000
cd frontend; npm run dev
```

打开 <http://127.0.0.1:5173>。

## 它怎么工作

```
START
  │
prepare ── 准备（或复用并重置）工作区，记录基线 commit
  │
approve ── interrupt 暂停，等人批准（auto 模式直接过）
  │
fix ────── 修复子图：
  │           attempt ── 让 Agent 改代码
  │              ↑         │
  │              └─ verify ┘  沙箱跑 pytest；失败把输出喂回去
  │           （通过 / 达到上限 / 连续同样失败 → 结束）
  │
publish ── 通过且开启发布时：建分支 → 提交 → 推送 → 开 PR
  │
summarize ── 拼装结论：状态、摘要、diff 统计、回滚点
  │
 END
```

三个关键设计：

- **工作区隔离**：`use_workspace()` 用 `ContextVar` 设当前根目录，工具只认它。这一点必须在节点内部设——挪到 `ainvoke` 外面会因为线程池丢掉 ContextVar，工具会悄悄跑回默认目录
- **持久化**：`SqliteSaver`（同步）/ `AsyncSqliteSaver`（异步）两套，指向同一个 `data/checkpoints.sqlite3`，已开 WAL
- **早停**：连续两次失败指纹相同就不再白烧 token

## HTTP 接口

Base：`http://127.0.0.1:8000/api`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查（无需鉴权） |
| POST | `/agent` | 单轮问答，可带仓库/工作区 |
| POST | `/task` | 建任务：`task` 或 `issue` 二选一 |
| POST | `/task/{thread_id}/resume` | 批准/拒绝后继续 |
| GET | `/task/{thread_id}` | 查当前状态（读 checkpointer，不重跑） |
| GET | `/task/{thread_id}/diff` | 看这个任务改了什么 |

`POST /task` 示例：

```json
{
  "task": "修好件数显示：tests/test_page.py 期望共 6 件",
  "workspace": "D:\\python\\xiangmu\\demo-shop",
  "run_id": "demo-1"
}
```

审批模式下返回：

```json
{
  "thread_id": "task-demo-1",
  "status": "pending",
  "need_approval": true,
  "approval": {
    "action": "modify_workspace",
    "task": "修好件数显示：…",
    "workspace": "D:\\python\\xiangmu\\demo-shop",
    "base_commit": "beca44f"
  }
}
```

此时**一行代码都还没改**。批准：

```json
POST /api/task/task-demo-1/resume
{ "approved": true }
```

## 命令行用法

```powershell
# 单轮问答
python -c "
from backend.app.agent.runner import run_agent
r = run_agent('看看最近一次提交改了什么', thread_id='demo')
print(r.answer, r.total_tokens)
"

# 跑完整任务图
python -c "
from backend.app.agent.graphs.task_graph import run_task
r = run_task('修好件数显示', workspace=r'D:\python\xiangmu\demo-shop', run_id='cli1')
print(r['status'], r['attempt'])
"

# 从 issue 开始（会真的推分支、开 PR，需 CODEPILOT_AGENT_PUBLISH_ENABLED=true）
python -c "
from backend.app.agent.graphs.task_graph import run_issue
r = run_issue('https://github.com/owner/repo/issues/6', run_id='cli2')
print(r['publish_note'])
"

# 看执行轨迹
python -m backend.scripts.show_trace --list
python -m backend.scripts.show_trace <run_id>
```

产物位置：

| 内容 | 位置 |
|---|---|
| 会话状态 | `data/checkpoints.sqlite3` |
| 工具调用审计 | `logs/audit.jsonl` |
| 执行轨迹 | `logs/traces/<run_id>.jsonl` |
| 应用日志 | `logs/app.log`（5MB × 3 轮转） |
| 克隆的仓库 | `workspaces/<repo>` |

## 测试

```powershell
python -m pytest
```

当前：**172 passed, 1 skipped**。全部离线（模型、GitHub、Docker 都被打桩），跑完约 10 秒。

测试按对象分文件，命名即用途：`test_task_graph.py` 测图、`test_security_api.py` 测安全闸门、`test_fix_loop.py` 测修复循环的边界。

## 配置项

| 变量 | 默认 | 说明 |
|---|---|---|
| `CODEPILOT_LLM_BASE_URL` | 必填 | 兼容 OpenAI 协议的地址 |
| `CODEPILOT_LLM_MODEL` | 必填 | 模型名 |
| `CODEPILOT_LLM_API_KEY` | 空 | 本地模型可留空 |
| `CODEPILOT_GITHUB_TOKEN` | 空 | 需要 issue/PR 时配置 |
| `CODEPILOT_AGENT_MAX_MODEL_CALLS` | 20 | 单轮模型调用上限 |
| `CODEPILOT_AGENT_MAX_TOOL_CALLS` | 30 | 单轮工具调用上限 |
| `CODEPILOT_AGENT_MAX_FIX_ATTEMPTS` | 3 | 修复尝试次数（含首次） |
| `CODEPILOT_AGENT_NO_PROGRESS_LIMIT` | 2 | 连续相同失败几次就停 |
| `CODEPILOT_AGENT_APPROVAL_MODE` | `auto` | `auto` / `interrupt` / `cli` / `deny` |
| `CODEPILOT_AGENT_PUBLISH_ENABLED` | `false` | 允许推分支开 PR |
| `CODEPILOT_AGENT_WORKSPACE_ROOTS` | 空 | 额外允许的工作区根目录 |
| `CODEPILOT_API_TOKEN` | 空 | 空则只允许本机访问 |
| `CODEPILOT_SANDBOX_ENABLED` | `true` | 关闭后工具直接在宿主机跑 |
| `CODEPILOT_CHECKPOINT_DB_PATH` | `data/checkpoints.sqlite3` | 会话库 |
| `CODEPILOT_LOG_LEVEL` | `INFO` | 日志级别 |
| `CODEPILOT_LOG_TO_FILE` | `true` | 是否写 `logs/app.log` |
| `CODEPILOT_AGENT_TRACE_ENABLED` | `true` | 是否落轨迹 |

完整列表见 `backend/app/core/settings.py`。

## 安全

- **路径沙箱**：工具只能访问工作区内路径，`..` 和绝对路径越界会被拒
- **敏感文件**：`.env`、`.git/config`、密钥文件不可读
- **命令白名单**：`run_command` 仅允许 `git log/diff/status` 等，禁 shell 语法
- **执行隔离**：Docker `--network none --read-only --memory 512m --pids-limit 256`
- **人工审批**：改文件前暂停，批准了才动
- **工作区白名单**：HTTP 传入的目录必须在 `workspaces/` 或登记过的根下
- **凭据脱敏**：git 报错里的 token 会被替换成 `***`

> 默认只监听 `127.0.0.1`。要对外提供服务，务必先配 `CODEPILOT_API_TOKEN`。

## 已知限制

- `POST /api/task` 是阻塞的，跑几十秒期间前端只能等；没有任务列表、没有实时进度流
- 沙箱里装不了目标仓库的依赖，缺包时测试只能跑一部分
- 克隆目录会被复用（每次复用前会 `reset --hard` 到默认分支），不会自动删除
- checkpoints 库只增不删，没有清理策略
- `backend/tools` 仍在 `backend/app` 之外（`backend.app.tools` 那次搬迁尚未做，import 路径不统一）
- 没有 CI、没有 lint 门禁
- 评测集与微调未做（路线图的第 16、18 项，已明确搁置）

## 常见问题

**`run_pytest` 报沙箱不可用** → Docker Desktop 没启动。启动后重试。

**接口返回 403「工作区不在允许范围内」** → 把目录加进 `CODEPILOT_AGENT_WORKSPACE_ROOTS`，或用 `workspaces/` 下的克隆。

**接口返回 401** → 配了 `CODEPILOT_API_TOKEN` 但没带 `X-CodePilot-Token` 头。

**中文日志乱码** → 设置 `PYTHONUTF8=1`；`start.bat` 已内置。

**httpx 报 `Invalid port: ':1]'`** → 环境变量 `NO_PROXY` 里含 `[::1]`，需要清掉并设成 `localhost,127.0.0.1,::1`。

**`ModuleNotFoundError: backend.app.agent.task_graph`** → 图已经移到子包，正确路径是 `backend.app.agent.graphs.task_graph`。
