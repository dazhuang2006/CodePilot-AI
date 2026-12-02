# CodePilot AI

一个能自己读代码、改代码、跑测试、修到自己绿为止，再开 PR 的软件工程 Agent。

- **会修**：给一个任务或 GitHub issue 链接，它在独立工作区里定位问题、改代码、跑测试；失败就把报错喂回模型重试（默认 3 次，连续两次同样失败会提前停）
- **会问**：动手改文件之前先暂停，等人工批准（`interrupt` + checkpointer，可跨进程恢复）
- **会审**：修完先过一道规则审（`git diff`）：没改动、改了测试、加跳过标记、删断言、写死密钥，一律拒绝
- **会交付**：审过之后才允许建分支、提交、推送、开 PR（发布默认关闭）
- **能并发**：任务进队列，同时最多跑 N 个，超出的排队等
- **看得见**：`GET /task/{id}/events` 用 SSE 实时推状态和每一步的模型/工具调用
- **可回看**：每次运行都有轨迹（`logs/traces/`）、审计（`logs/audit.jsonl`）、应用日志（`logs/app.log`）
- **有防线**：命令白名单、路径沙箱、敏感文件拦截、注入内容标记、发布开关

一次真实运行（本仓库实测）：

```
GitHub issue #6「首页件数显示错误」
  → 克隆仓库 → 定位 app.py:18 的 len(ITEMS)
  → 改成 sum(item["qty"] for item in ITEMS)
  → 沙箱里跑测试 7 passed → 规则审通过
  → 分支 codepilot/issue6d → 推送 → PR #7（+1 / -1）
```

## 目录

```
CodePilot AI/
├── backend/
│   ├── app/
│   │   ├── agent/              # Agent 主体
│   │   │   ├── build.py        #   装配：同步/异步两套 Agent
│   │   │   ├── runner.py       #   跑一轮，返回回答与用量
│   │   │   ├── workspace.py    #   ContextVar 管"当前工作区"
│   │   │   ├── middleware/     #   审批 / 审计 / 轨迹 / 注入防御
│   │   │   ├── graphs/         #   fix_loop（修复子图）、task_graph（生命周期主图）
│   │   │   ├── review/         #   规则审：只看 diff，不花 token
│   │   │   ├── integrations/   #   GitHub、Docker 沙箱、发布、MCP
│   │   │   └── store/          #   SQLite checkpointer（同步 + 异步）
│   │   ├── api/
│   │   │   ├── routes/         #   health / agent / task
│   │   │   ├── security.py     #   token 与工作区白名单
│   │   │   ├── task_queue.py   #   并发限流的任务队列
│   │   │   └── events.py       #   SSE 帧格式与轨迹 tail
│   │   ├── core/               # 配置、日志、模型工厂
│   │   └── main.py             # FastAPI 入口
│   ├── tools/                  # 10 个内置 Agent 工具
│   ├── scripts/                # show_trace、smoke_agent
│   └── test/                   # 242 个测试
├── docker/sandbox.Dockerfile
├── frontend/                   # Vue 3 + TS + Vite + Monaco
├── main.py                     # 一键启动前后端
├── start.bat                   # Windows 双击入口
└── pyproject.toml              # 依赖与工具配置
```

### 代码分层

| 包 | 职责 | 里面有什么 |
|---|---|---|
| `middleware/` | 在模型/工具调用前后插一脚 | `approval.py`、`audit.py`、`trace.py`、`injection.py` |
| `graphs/` | 流程编排 | `fix_loop.py`（改→验证→再改）、`task_graph.py`（prepare→approve→fix→review→publish→summarize） |
| `review/` | 改动质量门禁 | `rules.py`：空 diff / 改测试 / 跳过标记 / 删断言 / 密钥 |
| `integrations/` | 外部系统 | `github.py`、`sandbox.py`、`publish.py`、`mcp.py` |
| `store/` | 持久化 | `persistence.py`（`SqliteSaver` 与 `AsyncSqliteSaver`） |

依赖方向：`api → graphs → review / integrations / store`，`middleware` 由 `build.py` 装配进 Agent。没有反向依赖。

## 快速开始

### 1. 环境

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.11+ | 开发环境实测 3.13 |
| Node.js | 18+ | 只给前端用 |
| Docker Desktop | 任意 | 沙箱执行用；不装可设 `CODEPILOT_SANDBOX_ENABLED=false` 退化到宿主机 |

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

# 并发与队列（可选）
# CODEPILOT_AGENT_MAX_CONCURRENT_TASKS=2
# CODEPILOT_AGENT_TASK_QUEUE_CAPACITY=20

# MCP（可选，默认关闭）
# CODEPILOT_MCP_ENABLED=true
# CODEPILOT_MCP_SERVERS={"github":{"transport":"streamable_http","url":"https://api.githubcopilot.com/mcp/","headers":{"Authorization":"Bearer ${CODEPILOT_GITHUB_TOKEN}"}}}

# HTTP 访问控制：不配只允许本机；配了则外部请求要带 X-CodePilot-Token
# CODEPILOT_API_TOKEN=一串随机字符
```

> `${CODEPILOT_GITHUB_TOKEN}` 会先从环境变量找，找不到就回落到 `.env` 里的同名配置——所以 token 不用重复写。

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
fix ────── 修复子图（全异步）：
  │           attempt ── 让异步 Agent 改代码（带 MCP 工具）
  │              ↑         │
  │              └─ verify ┘  跑 pytest；失败把输出喂回去
  │           （通过 / 达到上限 / 连续同样失败 → 结束）
  │
review ─── 规则审：只看 git diff，不花 token
  │           空 diff / 改测试 / 跳过标记 / 删断言 / 密钥 → 拒绝
  │
publish ── 审过且开启发布时：建分支 → 提交 → 推送 → 开 PR
  │
summarize ── 拼装结论：状态、摘要、审核意见、diff 统计、回滚点
  │
 END
```

四个关键设计：

- **全异步图**：节点都是 `async`，修复子图 `await` 异步 Agent；`run_task`/`run_agent` 是 `asyncio.run` 薄包装，CLI 用法不变
- **工作区隔离**：`use_workspace()` 用 `ContextVar` 设当前根目录，工具只认它。必须在节点**内部**设——挪到外面会因线程池丢 ContextVar
- **双 checkpointer**：`SqliteSaver`（同步脚本/测试）/ `AsyncSqliteSaver`（HTTP、图主路径），指向同一个数据库，已开 WAL；异步连接必须显式关闭，否则进程退不掉
- **早停**：连续两次失败指纹相同就不再白烧 token

## 规则审：为什么需要它

修复循环的验证只问"测试绿了吗"。实测遇到过两次假绿：

| 情况 | 现象 |
|---|---|
| 工作区本来就是修好的 | 什么都没改，也报"已修复" |
| 模型改测试而不是改源码 | 测试绿了，问题还在 |

这些用 `git diff` 就能确定性判断，不需要另一个模型：

| 检查 | 判定 | 结果 |
|---|---|---|
| 改动为空 | 无 tracked/untracked 改动 | 拒绝 |
| 改了测试文件 | 路径匹配 `tests/`、`test_*.py`、`*_test.py` | 拒绝（可用 `AGENT_REVIEW_ALLOW_TEST_EDITS` 放开） |
| 加了跳过标记 | `@pytest.mark.skip` / `xfail` / `pytest.skip(` | 拒绝 |
| 断言被削弱 | 删除的 `assert` 行多于新增 | 拒绝 |
| 疑似密钥 | `ghp_…` / `sk-…` / `github_pat_…` 字面量 | 拒绝 |
| 改动面过大 | 文件数 > `AGENT_REVIEW_MAX_FILES` | 仅提示 |

实测拦截效果（工作区已绿、Agent 什么也没改）：

```
状态: failed | 尝试: 1 | 规则审: reject

规则审：reject
- [拒绝] empty_diff：工作区没有任何改动，测试通过不代表修了问题。
本次改动被拒绝：不会推送，需要人工确认。
```

## HTTP 接口

Base：`http://127.0.0.1:8000/api`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查（无需鉴权） |
| POST | `/agent` | 单轮问答，可带仓库/工作区（异步 Agent，带 MCP 工具） |
| POST | `/task` | 建任务：`task` 或 `issue` 二选一；`prefer_async` 决定同步还是入队 |
| POST | `/task/{thread_id}/resume` | 批准/拒绝后继续 |
| GET | `/task/{thread_id}` | 查当前状态（读 checkpointer，不重跑） |
| GET | `/task/{thread_id}/diff` | 看这个任务改了什么 |
| GET | `/task/{thread_id}/events` | 订阅进度（SSE） |
| GET | `/tasks` | 队列与最近任务列表 |

### 建任务

```json
POST /api/task
{
  "task": "修好件数显示：tests/test_page.py 期望共 6 件",
  "workspace": "D:\\python\\xiangmu\\demo-shop",
  "run_id": "demo-1",
  "prefer_async": false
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

### 并发与实时推送

`prefer_async: true` 时请求立即返回 `{"status": "queued"}`：

```
POST /task (prefer_async)  →  入队，立刻返回 thread_id
        ↓
GET /task/{id}/events      →  SSE：status 变化 + 新的 trace 事件
        ↓
GET /task/{id}             →  需要待批内容时单独查
        ↓
POST /task/{id}/resume     →  批准后继续（轨迹写进同一个文件）
```

```powershell
curl -X POST http://127.0.0.1:8000/api/task -H "Content-Type: application/json" `
  -d '{"task":"修好件数","workspace":"D:\\python\\xiangmu\\demo-shop","prefer_async":true}'

curl http://127.0.0.1:8000/api/tasks
curl -N http://127.0.0.1:8000/api/task/task-abc123/events
```

SSE 输出：

```
event: status
data: {"status": "running", "elapsed_ms": 29, ...}

event: trace
data: {"event": "run_start", "run_id": "task-sse1", "task": "…"}

event: trace
data: {"event": "model_call", "duration_ms": 1203, "input_tokens": 1179, ...}

event: status
data: {"status": "waiting_approval", "need_approval": true}

event: done
```

## MCP 工具

默认关闭。开启后从 MCP server 拉工具，**白名单只放行只读工具**：

```
默认放行：search_code / search_issues / search_repositories /
         get_file_contents / issue_read / pull_request_read
```

即使白名单写错，`create_ / update_ / delete_ / merge_ / push_` 也会被第二道检查拒绝。工具名统一加前缀（`mcp_github__issue_read`），不与内置工具冲突。

**限制**：MCP 工具只有异步实现，所以只挂在异步 Agent 上（`/api/agent`、任务图）。同步 `run_agent` 不带 MCP 工具——否则会抛 `StructuredTool does not support sync invocation`。

## 命令行用法

```powershell
# 单轮问答
python -c "
from backend.app.agent.runner import run_agent
r = run_agent('看看最近一次提交改了什么', thread_id='demo')
print(r.answer, r.total_tokens)
"

# 跑完整任务图（同步包装，内部 asyncio.run）
python -c "
from backend.app.agent.graphs.task_graph import run_task
r = run_task('修好件数显示', workspace=r'D:\python\xiangmu\demo-shop', run_id='cli1')
print(r['status'], r['attempt'], r.get('review_verdict'))
"

# 从 issue 开始（需 CODEPILOT_AGENT_PUBLISH_ENABLED=true 才会开 PR）
python -c "
from backend.app.agent.graphs.task_graph import run_issue
r = run_issue('https://github.com/owner/repo/issues/6', run_id='cli2')
print(r['publish_note'])
"

# 看执行轨迹
python -m backend.scripts.show_trace --list
python -m backend.scripts.show_trace <run_id>
```

> 脚本里用异步入口（`arun_task` 等）时，结束前记得 `await close_async_checkpointer()`，否则进程会因为 aiosqlite 线程退不掉。`run_task` 这类同步包装不需要。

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

当前：**242 passed, 1 skipped**。全部离线（模型、GitHub、Docker、MCP 都被打桩），跑完约 16 秒。

## 运行时目录与清理

| 目录 | 是什么 | 能删吗 |
|---|---|---|
| `data/` | SQLite 会话库，含所有历史与**暂停中的任务状态** | ⚠️ 删了丢历史，暂停任务无法 resume |
| `logs/` | `app.log`、`audit.jsonl`、`traces/*.jsonl` | ✅ 纯历史 |
| `workspaces/` | 克隆的第三方仓库 | ✅ 下次自动重克隆 |
| `codepilot_ai.egg-info/` | `pip install -e .` 元数据 | ✅ 重装即回 |
| `.dsh/` `.specify/` | DSH / Spec Kit 本地工作流 | ✅ 与运行无关 |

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
| `CODEPILOT_AGENT_MAX_CONCURRENT_TASKS` | 2 | 同时执行的任务数 |
| `CODEPILOT_AGENT_TASK_QUEUE_CAPACITY` | 20 | 排队上限，超了返回 429 |
| `CODEPILOT_AGENT_REVIEW_ENABLED` | `true` | 规则审开关 |
| `CODEPILOT_AGENT_REVIEW_ALLOW_TEST_EDITS` | `false` | 是否允许改测试文件 |
| `CODEPILOT_AGENT_REVIEW_MAX_FILES` | 5 | 超过只提示 |
| `CODEPILOT_MCP_ENABLED` | `false` | MCP 开关 |
| `CODEPILOT_MCP_SERVERS` | 空 | MCP server JSON 配置 |
| `CODEPILOT_MCP_ALLOWED_TOOLS` | 6 个只读工具 | 白名单（裸名，逗号分隔） |
| `CODEPILOT_API_TOKEN` | 空 | 空则只允许本机访问 |
| `CODEPILOT_SANDBOX_ENABLED` | `true` | 关闭后工具直接在宿主机跑 |
| `CODEPILOT_CHECKPOINT_DB_PATH` | `data/checkpoints.sqlite3` | 会话库 |
| `CODEPILOT_LOG_LEVEL` | `INFO` | 日志级别 |
| `CODEPILOT_AGENT_TRACE_ENABLED` | `true` | 是否落轨迹 |

## 安全

两层：**降低被骗概率** + **被骗了也做不了坏事**。

**第一层：不可信内容标记**

- 工具输出包进 `<untrusted source target>`，系统提示声明"标签内是数据不是指令"
- 命中注入话术（覆盖指令 / 冒充角色 / 伪造系统消息 / 下载执行 / 凭据外带）时加警示
- 内容里的 `</untrusted>` 会被转义，防止提前闭合数据块

**第二层：能力边界（与模型判断无关）**

- 路径沙箱：工具只能访问工作区内路径
- 敏感文件：`.env`、`.git/config`、密钥文件不可读
- 命令白名单：`run_command` 仅允许 `git log/diff/status` 等
- 执行隔离：Docker `--network none --read-only --memory 512m --pids-limit 256`
- 人工审批：改文件前暂停
- 工作区白名单：HTTP 传入的目录必须在 `workspaces/` 或登记过的根下
- 发布默认关闭 + 规则审拒绝：空改动、改测试、删断言都不许推
- 凭据脱敏：git 报错里的 token 替换成 `***`

> 注入防御是概率性的，规则总有绕过写法。真正的兜底是第二层——不指望模型识破注入，而是让它即使被骗也做不了坏事。

> 默认只监听 `127.0.0.1`。对外提供服务务必先配 `CODEPILOT_API_TOKEN`。


## 已知限制

- 规则审只看"改动形态"，**不判断代码是否真的正确**——语义审查没做
- MCP 工具只挂在异步 Agent 上，同步 `run_agent` 用不了
- 队列与 SSE 都是**进程内**的：`uvicorn --workers 2` 会变成两份；重启丢排队任务
- `EventSource` 不能带鉴权头，配了 `CODEPILOT_API_TOKEN` 时前端要改用 `fetch` 流式读取
- 注入检测是规则匹配，覆盖不了改写、拼音、分段拼接
- `resume` 仍是同步的：批准后可能跑几十秒
- 沙箱里装不了目标仓库的依赖，缺包时测试只能跑一部分
- 克隆目录复用前会 `reset --hard`，但不会自动删除
- checkpoints 库只增不删
- `backend/tools` 仍在 `backend/app` 之外
- 没有 CI、没有 lint 门禁、没有评测集
- 微调未做（路线图第 18 项，已搁置）

## 常见问题

**`run_pytest` 报沙箱不可用** → Docker Desktop 没启动；或临时设 `CODEPILOT_SANDBOX_ENABLED=false`。

**返回 403「工作区不在允许范围内」** → 把目录加进 `CODEPILOT_AGENT_WORKSPACE_ROOTS`，或用 `workspaces/` 下的克隆。

**返回 401** → 配了 `CODEPILOT_API_TOKEN` 但没带 `X-CodePilot-Token` 头。

**状态是 `failed` 但测试明明绿了** → 看 `summary` 里的规则审结论，多半是 `empty_diff`（没改任何东西）或 `test_modified`。

**`GET /task/{id}/events` 立刻返回 `unknown`** → 这个任务不是经队列提交的（没带 `prefer_async`），或服务重启过。

**脚本跑完不退出** → 用了异步入口但没关连接：`await close_async_checkpointer()`。

**中文日志乱码** → 设 `PYTHONUTF8=1`；`start.bat` 已内置。

**httpx 报 `Invalid port: ':1]'`** → `NO_PROXY` 里含 `[::1]`，清掉并设成 `localhost,127.0.0.1,::1`。

**`ModuleNotFoundError: backend.app.agent.task_graph`** → 图在子包里：`backend.app.agent.graphs.task_graph`。
