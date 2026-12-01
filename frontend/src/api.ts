/**
 * 后端接口客户端。
 *
 * 接口契约见 README；这里只封装文档里列出的四个端点，不猜别的路由。
 *
 * Base URL：
 * - 默认 `/api`，由 Vite 代理到 http://127.0.0.1:8000（本仓库的 FastAPI 没挂 CORS 中间件，
 *   直接跨端口请求会被浏览器拦下；走同源代理后浏览器不再触发 CORS 预检）。
 * - 如果后端已经放行 CORS，或前端和后端同源部署，可以用 VITE_API_BASE 覆盖成完整地址。
 */

export interface Approval {
  action?: string
  task?: string
  workspace?: string
  base_commit?: string
}

export interface TaskResponse {
  thread_id: string
  status: string
  need_approval: boolean
  approval: Approval | null
  summary: string
  pr_url: string | null
  branch: string | null
}

export interface DiffResponse {
  workspace: string
  diff: string
}

export interface CreateTaskBody {
  task?: string
  issue?: string
  workspace?: string
  repo?: string
  run_id?: string
}

const rawBase = import.meta.env.VITE_API_BASE?.trim() ?? ''
export const API_BASE = (rawBase || '/api').replace(/\/+$/, '')
export const API_TOKEN = import.meta.env.VITE_API_TOKEN?.trim() ?? ''

export class ApiError extends Error {
  readonly status: number
  readonly detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

function detailFrom(payload: unknown, raw: string, status: number, statusText: string): string {
  if (payload !== null && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail: unknown }).detail
    if (typeof detail === 'string' && detail.trim()) return detail
    if (Array.isArray(detail)) {
      const parts = detail.map((item) => {
        if (typeof item === 'string') return item
        if (item !== null && typeof item === 'object' && 'msg' in item) {
          return String((item as { msg: unknown }).msg)
        }
        return JSON.stringify(item)
      })
      if (parts.length) return parts.join('；')
    }
    if (detail !== null && detail !== undefined) return JSON.stringify(detail)
  }
  if (typeof payload === 'string' && payload.trim()) return payload.trim()
  if (raw.trim()) return raw.trim()
  return `HTTP ${status}${statusText ? ` ${statusText}` : ''}`
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  if (init.body !== undefined) headers.set('Content-Type', 'application/json')
  if (API_TOKEN) headers.set('X-CodePilot-Token', API_TOKEN)

  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers })
  } catch {
    throw new ApiError(
      0,
      `无法连接后端 ${API_BASE}。确认 uvicorn 已在 http://127.0.0.1:8000 启动。`,
    )
  }

  const raw = await response.text()
  let payload: unknown = null
  if (raw) {
    try {
      payload = JSON.parse(raw) as unknown
    } catch {
      payload = raw
    }
  }

  if (!response.ok) {
    throw new ApiError(
      response.status,
      detailFrom(payload, raw, response.status, response.statusText),
    )
  }
  if (payload === null) {
    throw new ApiError(response.status, '后端返回了空响应。')
  }
  return payload as T
}

export function createTask(body: CreateTaskBody): Promise<TaskResponse> {
  return request<TaskResponse>('/task', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function resumeTask(
  threadId: string,
  approved: boolean,
  reason?: string,
): Promise<TaskResponse> {
  const body: { approved: boolean; reason?: string } = { approved }
  if (reason?.trim()) body.reason = reason.trim()
  return request<TaskResponse>(`/task/${encodeURIComponent(threadId)}/resume`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getTask(threadId: string): Promise<TaskResponse> {
  return request<TaskResponse>(`/task/${encodeURIComponent(threadId)}`)
}

export function getDiff(threadId: string): Promise<DiffResponse> {
  return request<DiffResponse>(`/task/${encodeURIComponent(threadId)}/diff`)
}
