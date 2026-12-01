# CodePilot AI · 前端

自主修代码 Agent 的单页控制台：提交任务 → 人工审批 → 查看执行轨迹与代码改动。

技术栈：Vue 3 `<script setup>` + TypeScript（strict）+ Vite 8 + Monaco Editor。
没有 UI 框架、没有 Pinia、没有路由。

## 一键启动（Windows）

双击项目根目录的 `start.bat`，或在项目根目录执行：

```powershell
python main.py
```

它会：

- 自动选择能 `import langgraph.checkpoint.sqlite` 的后端 Python（默认回退到本机 `langgraph` conda 环境）
- 清掉 shell 里带 `[::1]` 的 `no_proxy`，避免 httpx 报 `Invalid port` 导致审批后 502
- 启动后端 `127.0.0.1:8000` 和前端 `127.0.0.1:5173`
- 首次运行发现 `frontend/node_modules` 不存在时自动 `npm install`
- 自动打开浏览器；`python main.py --no-browser` 可关闭
- `Ctrl+C` 同时停止前后端；其中一个崩了也会收掉另一个

端口被占用时会直接提示先关闭旧进程。

## 手动启动

```bash
cd frontend
npm install
npm run dev
```

打开 http://127.0.0.1:5173 。后端按项目根目录的说明启动在 `127.0.0.1:8000`。

```bash
npm run build      # vue-tsc -b + vite build
npm run typecheck  # vue-tsc --noEmit
```

## 为什么默认走 `/api` 代理

`backend/app/main.py` 目前没有挂 `CORSMiddleware`。浏览器从 5173 直接请求 8000 会被跨域策略拦下，
所以开发服务器把同源的 `/api/*` 代理到 `http://127.0.0.1:8000`。这样也满足后端的“本机请求”判定。

如果后端以后加上 CORS，或前后端同源部署，在 `frontend/.env` 里设置：

```bash
VITE_API_BASE=http://127.0.0.1:8000/api
```

后端配置了 `CODEPILOT_API_TOKEN` 时：

```bash
VITE_API_TOKEN=同一个值
```

没有 token 就不发送 `X-CodePilot-Token` 头。`vite preview` 也配置了同样的代理。

## 接口

只使用任务文档里给出的四个端点：

- `POST /api/task`
- `POST /api/task/{thread_id}/resume`
- `GET  /api/task/{thread_id}`
- `GET  /api/task/{thread_id}/diff`

`GET /api/task/{thread_id}` 用于刷新后恢复：URL 会带上 `?thread=task-…`，打开时重新查询状态，
恢复审批卡片或结果。没有轮询、没有调用不存在的轨迹接口。

`GET /api/task/{thread_id}/diff` 已在 `backend/app/api/routes/task.py` 实现：从 checkpointer 读出
workspace，调用 `github.full_diff()` 做只读 diff（不会 `git add`，不改变仓库状态），超过 8000 字符截断。
前端只依赖这里的 HTTP 路径和 JSON 字段，后端内部目录/文件重命名不影响它。

## 后端配置

审批卡片依赖 `interrupt` 审批模式；demo-shop 需要进入工作区白名单。项目根目录 `.env` 已追加：

```bash
CODEPILOT_AGENT_WORKSPACE_ROOTS=D:\python\xiangmu\demo-shop
CODEPILOT_AGENT_APPROVAL_MODE=interrupt
```

### Windows 代理环境（会导致审批后 502）

一键启动 `main.py` 会自动处理这个问题；下面是手动启动后端时的做法。

如果 shell 里同时有 `no_proxy` / `NO_PROXY`，且值包含 `[::1]`，`httpx` 会抛
`Invalid port: ':1]'`，表现为点“批准”后立刻 502。启动后端前，在同一个 PowerShell 里执行：

```powershell
[Environment]::SetEnvironmentVariable('no_proxy', $null, 'Process')
[Environment]::SetEnvironmentVariable('NO_PROXY', 'localhost,127.0.0.1,::1', 'Process')
```

只设 `$env:NO_PROXY` 不够，重复的小写 `no_proxy` 仍会被 `httpx` 读到。

## 执行轨迹

后端暂时没有轨迹查询接口，左栏是前端自己的步骤日志（请求开始/结束/错误 + 时间戳）。
等后端提供 `/api/traces/{run_id}` 后，把 `App.vue` 里的 `pushStep` / `steps` 换成真实事件流即可。

## Monaco

按需引入 `monaco-editor/esm/vs/editor/editor.api` 和 editor worker，不加载整包 basic-languages。
Monaco 的 ESM 包里没有 `diff` 语言，`DiffView.vue` 注册了一个最小 Monarch 语法
（文件头 / hunk / 增删行），语言 id 仍是 `diff`。

依赖锁定在 `monaco-editor@0.52.2`：0.58 的 ESM 目录结构改了，`editor.api` 的 worker 工厂会把
整套编辑器特性一起拖进来，和“按需引入”的目标相反。升级前先确认 worker 与语言注册方式。

## 设计说明

视觉方向是“白色纸面上的观察室”：纯白画布、暖白面板、发丝级分隔线、墨水色文字，
琥珀色只留给审批闸门和主操作。审批卡片是页面唯一被橙色占据的主体，因为它是整个产品的人工控制点。
风格约束：不使用 UI 框架、渐变光效、玻璃拟态和大圆角卡片。
