<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  ApiError,
  createTask,
  getDiff,
  getTask,
  resumeTask,
  type CreateTaskBody,
  type TaskResponse,
} from './api'
import DiffView from './components/DiffView.vue'

type Mode = 'workspace' | 'repo' | 'issue'
type Phase = 'idle' | 'restoring' | 'submitting' | 'awaiting' | 'resuming' | 'done' | 'error'
type StepState = 'done' | 'running' | 'wait' | 'error' | 'rejected'
type Outcome = 'passed' | 'failed' | 'rejected' | 'pending'

interface Step {
  id: number
  at: number
  text: string
  detail?: string
  state: StepState
}

interface UiError {
  title: string
  detail: string
  hint: string
}

const modes = [
  {
    id: 'workspace',
    label: '本地目录',
    field: '工作区',
    maxlength: 500,
  },
  {
    id: 'repo',
    label: 'GitHub 仓库',
    field: '仓库地址',
    maxlength: 300,
  },
  {
    id: 'issue',
    label: 'Issue 链接',
    field: 'Issue',
    maxlength: 300,
  },
] as const

const mode = ref<Mode>('workspace')
const taskText = ref('')
const workspacePath = ref('')
const repoUrl = ref('')
const issueUrl = ref('')

const phase = ref<Phase>('idle')
const steps = ref<Step[]>([])
const task = ref<TaskResponse | null>(null)
const threadId = ref<string | null>(null)
const gateState = ref<'pending' | 'running' | 'receipt' | null>(null)
const rejected = ref(false)
const error = ref<UiError | null>(null)
const baseline = ref('')

const diffText = ref('')
const diffWorkspace = ref('')
const diffLoading = ref(false)
const diffLoaded = ref(false)
const diffError = ref<string | null>(null)

const startedAt = ref<number | null>(null)
const finishedAt = ref<number | null>(null)
const now = ref(Date.now())

const traceScroll = ref<HTMLElement | null>(null)

let stepSeq = 0
let ticker: number | undefined

const activeMode = computed(() => modes.find((item) => item.id === mode.value) ?? modes[0])

const targetValue = computed({
  get: () => {
    if (mode.value === 'workspace') return workspacePath.value
    if (mode.value === 'repo') return repoUrl.value
    return issueUrl.value
  },
  set: (value: string) => {
    if (mode.value === 'workspace') workspacePath.value = value
    else if (mode.value === 'repo') repoUrl.value = value
    else issueUrl.value = value
  },
})

const formLocked = computed(() =>
  ['restoring', 'submitting', 'awaiting', 'resuming'].includes(phase.value),
)

const startQuiet = computed(() =>
  ['restoring', 'awaiting', 'resuming', 'done'].includes(phase.value),
)

const outcome = computed<Outcome | null>(() => {
  const current = task.value
  if (!current) return null
  const summary = current.summary.trimStart()
  if (rejected.value || summary.startsWith('已拒绝')) return 'rejected'
  if (current.status === 'passed') return 'passed'
  if (current.status === 'failed' || summary.startsWith('未能修复')) return 'failed'
  return 'pending'
})

const tone = computed(() => {
  if (phase.value === 'error') return 'error'
  if (outcome.value) return outcome.value
  if (phase.value === 'awaiting') return 'waiting'
  if (['submitting', 'resuming', 'restoring'].includes(phase.value)) return 'running'
  return 'idle'
})

const gateClass = computed(() => [
  gateState.value,
  gateState.value === 'receipt' ? `receipt-${outcome.value ?? 'pending'}` : '',
])

const statusLabel = computed(() => {
  if (phase.value === 'restoring') return '恢复中'
  if (phase.value === 'submitting') return '提交中'
  if (phase.value === 'awaiting') return '等待审批'
  if (phase.value === 'resuming') return '执行中'
  if (phase.value === 'error') return '已中断'
  if (phase.value === 'done') {
    if (outcome.value === 'passed') return '已完成'
    if (outcome.value === 'failed') return '未通过'
    if (outcome.value === 'rejected') return '已拒绝'
    return '已结束'
  }
  return '待命'
})

const startLabel = computed(() => {
  if (phase.value === 'submitting') return '提交中'
  if (phase.value === 'restoring') return '恢复中'
  if (phase.value === 'awaiting') return '等待审批'
  if (phase.value === 'resuming') return '执行中'
  return '开始修复'
})

const outcomeCode = computed(() => {
  if (outcome.value === 'passed') return 'PASS'
  if (outcome.value === 'failed') return 'FAIL'
  if (outcome.value === 'rejected') return 'REJECTED'
  return 'PENDING'
})

const outcomeLabel = computed(() => {
  if (outcome.value === 'passed') return '修复通过'
  if (outcome.value === 'failed') return '未能修复'
  if (outcome.value === 'rejected') return '未改动任何文件'
  return '任务已返回'
})

const summaryHeadline = computed(() => {
  const text = task.value?.summary.trim() ?? ''
  return text.split(/\r?\n/).find((line) => line.trim()) ?? ''
})

const summaryBody = computed(() => {
  const text = task.value?.summary.trim() ?? ''
  if (!text) return ''
  const lines = text.split(/\r?\n/)
  const first = lines.findIndex((line) => line.trim())
  return lines.slice(first + 1).join('\n').trim()
})

const approvalWorkspace = computed(
  () => task.value?.approval?.workspace || diffWorkspace.value || '（未提供）',
)
const approvalTask = computed(() => task.value?.approval?.task || taskText.value.trim() || '（未提供）')
const approvalBase = computed(() => task.value?.approval?.base_commit || baseline.value || '—')

const projectName = computed(() => {
  const path = task.value?.approval?.workspace?.trim() ?? ''
  const parts = path.split(/[\\/]/).filter(Boolean)
  return parts[parts.length - 1] ?? '工作区'
})

const elapsed = computed(() => {
  if (startedAt.value === null) return null
  const end = finishedAt.value ?? now.value
  return formatDuration(end - startedAt.value)
})

const diffStats = computed(() => {
  let add = 0
  let del = 0
  for (const line of diffText.value.split('\n')) {
    if (line.startsWith('+++') || line.startsWith('---')) continue
    if (line.startsWith('+')) add += 1
    else if (line.startsWith('-')) del += 1
  }
  return { add, del }
})

const diffEmptyTitle = computed(() => {
  if (diffError.value) return '改动不可用'
  if (diffLoaded.value) return '（没有改动）'
  return '尚无代码改动'
})

const diffEmptyHint = computed(() => {
  if (diffError.value) return '后端没有返回 diff，任务摘要仍然可查看。'
  if (diffLoaded.value) return '本次任务没有产生文件差异。'
  return '任务完成后，这里会自动载入工作区的 unified diff。'
})

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

function formatTime(timestamp: number): string {
  const date = new Date(timestamp)
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

function formatDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  return hours > 0 ? `${pad(hours)}:${pad(minutes)}:${pad(seconds)}` : `${pad(minutes)}:${pad(seconds)}`
}

function shortPath(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean)
  if (parts.length <= 2) return path
  return `…\\${parts.slice(-2).join('\\')}`
}

function newRunId(): string {
  const bytes = new Uint8Array(4)
  crypto.getRandomValues(bytes)
  return `web-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`
}

function startTicker(): void {
  now.value = Date.now()
  if (ticker !== undefined) return
  ticker = window.setInterval(() => {
    now.value = Date.now()
  }, 1000)
}

function stopTicker(): void {
  if (ticker === undefined) return
  window.clearInterval(ticker)
  ticker = undefined
}

async function scrollTrace(): Promise<void> {
  await nextTick()
  const element = traceScroll.value
  if (element) element.scrollTop = element.scrollHeight
}

async function scrollTraceToTop(): Promise<void> {
  await nextTick()
  traceScroll.value?.scrollTo({ top: 0, behavior: 'smooth' })
}

function pushStep(text: string, state: StepState, detail?: string): number {
  const id = (stepSeq += 1)
  steps.value.push({ id, at: Date.now(), text, detail, state })
  void scrollTrace()
  return id
}

function updateStep(id: number, patch: Partial<Step>): void {
  const step = steps.value.find((item) => item.id === id)
  if (step) Object.assign(step, patch)
}

function setThreadInUrl(id: string): void {
  const url = new URL(window.location.href)
  url.searchParams.set('thread', id)
  window.history.replaceState(null, '', url)
}

function clearThreadInUrl(): void {
  const url = new URL(window.location.href)
  if (!url.searchParams.has('thread')) return
  url.searchParams.delete('thread')
  window.history.replaceState(null, '', url)
}

function resetForRun(): void {
  stopTicker()
  stepSeq = 0
  steps.value = []
  task.value = null
  threadId.value = null
  gateState.value = null
  rejected.value = false
  error.value = null
  baseline.value = ''
  diffText.value = ''
  diffWorkspace.value = ''
  diffLoading.value = false
  diffLoaded.value = false
  diffError.value = null
  startedAt.value = null
  finishedAt.value = null
  clearThreadInUrl()
}

function validationMessage(): string | null {
  if (mode.value === 'issue') {
    if (!issueUrl.value.trim()) return '请填写 GitHub issue 链接。'
    return null
  }
  if (!taskText.value.trim()) return '请先描述要修复的问题。'
  if (mode.value === 'workspace' && !workspacePath.value.trim()) return '请填写本地工作区路径。'
  if (mode.value === 'repo' && !repoUrl.value.trim()) return '请填写 GitHub 仓库地址。'
  return null
}

function toUiError(cause: unknown): UiError {
  if (cause instanceof ApiError) {
    if (cause.status === 0) {
      return {
        title: '连不上后端',
        detail: cause.detail,
        hint: '确认 uvicorn 已在 http://127.0.0.1:8000 启动，再重试。',
      }
    }
    if (cause.status === 401) {
      return {
        title: '鉴权失败，检查 VITE_API_TOKEN',
        detail: cause.detail,
        hint: '后端配置了 CODEPILOT_API_TOKEN 时，前端必须带同一个值；本机未配置时不要发送该请求头。',
      }
    }
    if (cause.status === 403) {
      return {
        title: '该目录未授权，请让后端登记',
        detail: cause.detail,
        hint: '把目录加进后端 .env 的 CODEPILOT_AGENT_WORKSPACE_ROOTS，重启后端后重试。',
      }
    }
    if (cause.status === 400) {
      return {
        title: 'GitHub 操作失败',
        detail: cause.detail,
        hint: '检查仓库 / issue 链接是否存在，以及 GitHub token 是否有权限。',
      }
    }
    if (cause.status === 404) {
      return {
        title: '找不到这个任务',
        detail: cause.detail,
        hint: '后端重启后内存里的任务可能已丢失；可以开始一个新任务。',
      }
    }
    if (cause.status === 422) {
      return {
        title: '请求参数不完整',
        detail: cause.detail,
        hint: '任务描述与 issue 链接至少给一个。',
      }
    }
    if (cause.status === 502) {
      // Vite 代理连不上后端时也会回 502，且 detail 是纯文本 "HTTP 502 Bad Gateway"；
      // 这种情况不是 Agent 执行失败，别把人往 logs/ 里带。
      if (!/任务执行失败|恢复失败/.test(cause.detail)) {
        return {
          title: '后端不可达（502）',
          detail: cause.detail,
          hint: 'Vite 代理没有连上 127.0.0.1:8000。确认 uvicorn 已启动，再重试。',
        }
      }
      return {
        title: '任务执行失败，查看后端日志',
        detail: cause.detail,
        hint: '后端日志在项目根目录的 logs/ 下，优先看最新一份。',
      }
    }
    if (cause.status === 504) {
      return {
        title: '任务超时，可能仍在后台运行',
        detail: cause.detail,
        hint: '稍等片刻后刷新页面，会用 thread_id 重新查询状态。',
      }
    }
    return {
      title: `请求失败（${cause.status}）`,
      detail: cause.detail,
      hint: '查看后端日志后重试。',
    }
  }
  return {
    title: '请求失败',
    detail: cause instanceof Error ? cause.message : String(cause),
    hint: '刷新页面后重试；如果持续失败，查看浏览器控制台与后端日志。',
  }
}

function fail(cause: unknown): void {
  phase.value = 'error'
  gateState.value = null
  finishedAt.value = Date.now()
  stopTicker()
  error.value = toUiError(cause)
}

async function loadDiff(id: string): Promise<void> {
  diffLoading.value = true
  diffError.value = null
  try {
    const response = await getDiff(id)
    diffText.value = response.diff
    diffWorkspace.value = response.workspace
    diffLoaded.value = true
  } catch (cause) {
    const ui = toUiError(cause)
    diffError.value = ui.detail
    diffLoaded.value = false
    error.value = { ...ui, title: `改动读取失败：${ui.title}` }
  } finally {
    diffLoading.value = false
  }
}

function finish(response: TaskResponse): void {
  task.value = response
  threadId.value = response.thread_id

  if (response.need_approval) {
    phase.value = 'awaiting'
    gateState.value = 'pending'
    if (response.approval?.base_commit) baseline.value = response.approval.base_commit
    pushStep('等待人工审批', 'wait')
    return
  }

  phase.value = 'done'
  gateState.value = 'receipt'
  finishedAt.value = Date.now()
  stopTicker()

  const wasRejected = response.summary.trimStart().startsWith('已拒绝')
  rejected.value = wasRejected

  if (wasRejected) {
    pushStep('已拒绝，未改动任何文件', 'rejected')
    diffText.value = ''
    diffLoaded.value = true
    void scrollTraceToTop()
    return
  }

  pushStep(
    `完成（${response.status || 'done'}）`,
    response.status === 'failed' ? 'error' : 'done',
  )
  void scrollTraceToTop()
  void loadDiff(response.thread_id)
}

async function submit(): Promise<void> {
  if (formLocked.value) return

  const problem = validationMessage()
  if (problem) {
    error.value = { title: '还不能开始', detail: problem, hint: '' }
    return
  }

  resetForRun()
  phase.value = 'submitting'
  startedAt.value = Date.now()
  startTicker()

  const stepId = pushStep('提交任务', 'running')
  const body: CreateTaskBody = { run_id: newRunId() }
  if (mode.value === 'issue') {
    body.issue = issueUrl.value.trim()
  } else {
    body.task = taskText.value.trim()
    if (mode.value === 'workspace') body.workspace = workspacePath.value.trim()
    else body.repo = repoUrl.value.trim()
  }

  try {
    const response = await createTask(body)
    task.value = response
    threadId.value = response.thread_id
    setThreadInUrl(response.thread_id)
    if (response.approval?.base_commit) baseline.value = response.approval.base_commit
    updateStep(stepId, { state: 'done', detail: response.thread_id })

    if (response.need_approval) {
      phase.value = 'awaiting'
      gateState.value = 'pending'
      pushStep('等待人工审批', 'wait')
    } else {
      finish(response)
    }
  } catch (cause) {
    updateStep(stepId, { state: 'error' })
    diffLoaded.value = true
    fail(cause)
  }
}

async function approve(): Promise<void> {
  const id = threadId.value
  if (!id || phase.value !== 'awaiting') return

  error.value = null
  gateState.value = 'running'
  phase.value = 'resuming'
  if (startedAt.value === null) startedAt.value = Date.now()
  startTicker()

  const stepId = pushStep('已批准，开始修改', 'running')
  try {
    const response = await resumeTask(id, true)
    updateStep(stepId, {
      state: 'done',
      detail: response.branch ? `分支 ${response.branch}` : undefined,
    })
    finish(response)
  } catch (cause) {
    updateStep(stepId, { state: 'error' })
    gateState.value = null
    fail(cause)
  }
}

async function reject(): Promise<void> {
  const id = threadId.value
  if (!id || phase.value !== 'awaiting') return

  error.value = null
  gateState.value = 'running'
  phase.value = 'resuming'
  if (startedAt.value === null) startedAt.value = Date.now()
  startTicker()

  const stepId = pushStep('提交拒绝决定', 'running')
  try {
    const response = await resumeTask(id, false)
    updateStep(stepId, { state: 'done' })
    finish(response)
  } catch (cause) {
    updateStep(stepId, { state: 'error' })
    gateState.value = null
    fail(cause)
  }
}

async function restoreTask(id: string): Promise<void> {
  phase.value = 'restoring'
  threadId.value = id
  const stepId = pushStep('恢复上次任务', 'running', id)

  try {
    const response = await getTask(id)
    task.value = response
    threadId.value = response.thread_id
    if (response.approval?.base_commit) baseline.value = response.approval.base_commit
    updateStep(stepId, { state: 'done' })

    if (response.need_approval) {
      phase.value = 'awaiting'
      gateState.value = 'pending'
      pushStep('等待人工审批', 'wait')
      return
    }

    if (response.summary) {
      phase.value = 'done'
      gateState.value = 'receipt'
      rejected.value = response.summary.trimStart().startsWith('已拒绝')
      pushStep(
        rejected.value ? '已拒绝，未改动任何文件' : `完成（${response.status || 'done'}）`,
        rejected.value ? 'rejected' : response.status === 'failed' ? 'error' : 'done',
      )
      void scrollTraceToTop()
      if (!rejected.value) void loadDiff(response.thread_id)
      else diffLoaded.value = true
      return
    }

    phase.value = 'idle'
    pushStep('任务还没有结果，稍后刷新可再次查询', 'wait')
  } catch (cause) {
    updateStep(stepId, { state: 'error' })
    fail(cause)
  }
}

function onInput(): void {
  if (error.value) error.value = null
}

function onModeChange(): void {
  if (error.value) error.value = null
}

onMounted(() => {
  const id = new URL(window.location.href).searchParams.get('thread')?.trim()
  if (id) void restoreTask(id)
})

onBeforeUnmount(() => {
  stopTicker()
})
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <div class="brand">
        <svg class="brand-mark" viewBox="0 0 24 24" aria-hidden="true">
          <rect x="3.5" y="3" width="2" height="18" rx="0.5" />
          <rect x="18.5" y="3" width="2" height="18" rx="0.5" />
          <path d="M9 12h6" stroke-dasharray="2 2.4" />
          <circle class="brand-mark-dot" cx="12" cy="12" r="2.4" />
        </svg>
        <span class="brand-word">CODEPILOT<span class="brand-ai">AI</span></span>
        <span class="brand-divider" aria-hidden="true"></span>
        <span class="brand-cn">自主修复控制台</span>
      </div>
    </header>

    <div class="stage">
      <section class="composer" :class="{ 'is-locked': formLocked }">
        <div class="section-head">
          <span class="section-index">01</span>
          <h1>下达修复任务</h1>
          <p>描述问题，或指向一个 GitHub issue。审批前不会改动任何文件。</p>
        </div>

        <label class="sr-only" for="task-text">任务描述</label>
        <div class="textarea-wrap">
          <textarea
            id="task-text"
            v-model="taskText"
            class="task-input"
            rows="3"
            maxlength="4000"
            spellcheck="false"
            :disabled="formLocked || mode === 'issue'"
            @input="onInput"
          />
          <span class="char-count" aria-hidden="true">{{ taskText.length }} / 4000</span>
        </div>
        <p v-if="mode === 'issue'" class="field-note">
          Issue 模式的任务描述取自 issue 标题与正文，上面的输入不会提交。
        </p>

        <div class="target-row">
          <div class="modes" role="radiogroup" aria-label="任务来源">
            <label
              v-for="item in modes"
              :key="item.id"
              class="mode"
              :class="{ active: mode === item.id, disabled: formLocked }"
            >
              <input
                v-model="mode"
                type="radio"
                name="task-mode"
                :value="item.id"
                :disabled="formLocked"
                @change="onModeChange"
              />
              <span>{{ item.label }}</span>
            </label>
          </div>

          <label class="target-field">
            <span class="target-label">{{ activeMode.field }}</span>
            <input
              v-model="targetValue"
              type="text"
              spellcheck="false"
              :maxlength="activeMode.maxlength"
              :disabled="formLocked"
              @input="onInput"
            />
          </label>

          <button
            class="start"
            :class="{ 'start--quiet': startQuiet }"
            type="button"
            :disabled="formLocked"
            @click="submit"
          >
            <span
              v-if="phase === 'submitting' || phase === 'restoring'"
              class="spinner"
              aria-hidden="true"
            ></span>
            <span>{{ startLabel }}</span>
            <span v-if="!formLocked" class="start-arrow" aria-hidden="true">→</span>
          </button>
        </div>

        <div class="composer-foot">
          <span class="promise">审批前不改动任何文件</span>
        </div>

        <div v-if="error" class="alert" role="alert">
          <div class="alert-head">
            <span class="alert-mark" aria-hidden="true">!</span>
            <strong>{{ error.title }}</strong>
          </div>
          <p class="alert-detail">{{ error.detail }}</p>
          <p v-if="error.hint" class="alert-hint">{{ error.hint }}</p>
        </div>
      </section>

      <section v-if="gateState" class="gate" :class="gateClass" aria-live="polite">
        <div v-if="gateState === 'receipt'" class="receipt">
          <span class="receipt-code">{{ outcomeCode }}</span>
          <strong class="receipt-label">{{ outcomeLabel }}</strong>
          <span class="receipt-facts">
            <span>基线 {{ approvalBase }}</span>
            <span class="receipt-sep" aria-hidden="true">·</span>
            <span>耗时 {{ elapsed ?? '—' }}</span>
          </span>
          <a
            v-if="task?.pr_url"
            class="outcome-link"
            :href="task.pr_url"
            target="_blank"
            rel="noreferrer"
            >打开 PR ↗</a
          >
        </div>

        <template v-else>
          <header class="gate-head">
            <span class="gate-stamp">{{
              gateState === 'pending' ? 'APPROVAL REQUIRED' : 'APPROVED · RUNNING'
            }}</span>
            <span class="gate-title">{{
              gateState === 'pending' ? '机器已暂停，等待你的决定' : '正在执行'
            }}</span>
            <span v-if="gateState === 'pending'" class="gate-note">尚未改动任何文件</span>
          </header>

          <div v-if="gateState === 'pending'" class="gate-body">
            <div class="gate-intent">
              <p class="gate-sentence">
                Agent 将在 <strong>{{ projectName }}</strong> 中修改代码并运行测试。
              </p>
              <p class="gate-task" :title="approvalTask">
                <span class="gate-task-label">任务</span>
                <span class="gate-task-text">{{ approvalTask }}</span>
              </p>
              <p class="gate-meta">
                <span class="mono gate-path" :title="approvalWorkspace">{{
                  approvalWorkspace
                }}</span>
                <span class="gate-meta-sep" aria-hidden="true">·</span>
                <span class="mono">基线 {{ approvalBase }}</span>
              </p>
            </div>
            <div class="gate-actions">
              <button class="approve" type="button" @click="approve">批准并执行</button>
              <button class="reject" type="button" @click="reject">拒绝</button>
            </div>
          </div>

          <div v-else class="gate-running">
            <span class="spinner amber" aria-hidden="true"></span>
            <span class="gate-running-text">执行中…</span>
            <span class="gate-running-note">Agent 正在工作区里修改代码并运行测试</span>
            <span class="gate-running-time mono">{{ elapsed ?? '00:00' }}</span>
            <span class="scanline" aria-hidden="true"></span>
          </div>
        </template>
      </section>

      <main class="work">
        <section class="panel trace-panel">
          <header class="panel-head">
            <span class="section-index">02</span>
            <h2>执行轨迹</h2>
            <span class="status-chip" :class="tone"><i aria-hidden="true"></i>{{ statusLabel }}</span>
          </header>

          <div ref="traceScroll" class="trace-scroll">
            <div v-if="task?.summary" class="outcome" :class="outcome ?? 'pending'">
              <p class="outcome-headline">{{ summaryHeadline }}</p>
              <pre v-if="summaryBody" class="summary">{{ summaryBody }}</pre>
              <p v-if="task.branch" class="outcome-branch">
                分支 <code>{{ task.branch }}</code>
              </p>
            </div>

            <div v-if="!steps.length" class="trace-empty">
              <p>还没有执行记录</p>
              <span>提交任务后，这里按时间顺序记录每一步。</span>
            </div>

            <ol v-else class="steps">
              <li v-for="step in steps" :key="step.id" class="step" :class="step.state">
                <time>{{ formatTime(step.at) }}</time>
                <span class="node" aria-hidden="true"></span>
                <div class="step-copy">
                  <p>{{ step.text }}</p>
                  <span v-if="step.detail" class="step-detail">{{ step.detail }}</span>
                </div>
              </li>
            </ol>
          </div>

          <footer class="panel-foot">
            <span class="foot-item">
              <span class="foot-label">THREAD</span>
              <code class="thread-id" :title="threadId ?? ''">{{ threadId ?? '—' }}</code>
            </span>
            <span class="foot-item">
              <span class="foot-label">耗时</span>
              <code>{{ elapsed ?? '—' }}</code>
            </span>
          </footer>
        </section>

        <section class="panel diff-panel">
          <header class="panel-head">
            <span class="section-index">03</span>
            <h2>代码改动</h2>
            <span class="diff-meta">
              <code v-if="diffWorkspace" class="diff-path" :title="diffWorkspace">{{
                shortPath(diffWorkspace)
              }}</code>
              <span v-if="diffStats.add" class="stat add">+{{ diffStats.add }}</span>
              <span v-if="diffStats.del" class="stat del">−{{ diffStats.del }}</span>
              <span v-if="diffLoading" class="diff-loading">读取中…</span>
            </span>
          </header>
          <div class="diff-body">
            <DiffView
              :diff="diffText"
              :loading="diffLoading"
              :empty-title="diffEmptyTitle"
              :empty-hint="diffEmptyHint"
            />
            <div v-if="diffError" class="diff-error" role="status">
              改动读取失败：{{ diffError }}
            </div>
          </div>
        </section>
      </main>
    </div>
  </div>
</template>
