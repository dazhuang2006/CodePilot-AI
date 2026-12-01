<script setup lang="ts">
/**
 * 只读的 unified diff 视图。
 *
 * Monaco 0.52 的 ESM 包里没有内置 `diff` 语言（basic-languages 列表里没有），
 * 所以这里自己注册一个最小 Monarch 语法：文件头 / hunk / 增删行。
 * 这样既满足 `language="diff"` 的语义，也不用把整包 monaco 的 basic-languages 拖进来。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'

self.MonacoEnvironment = {
  getWorker() {
    return new EditorWorker()
  },
}

const THEME = 'codepilot-diff'
let languageReady = false

function registerDiffLanguage(): void {
  if (languageReady) return
  languageReady = true

  monaco.languages.register({ id: 'diff' })
  monaco.languages.setMonarchTokensProvider('diff', {
    tokenizer: {
      root: [
        [/^diff --git\b.*/, 'diff.file'],
        [/^index\b.*/, 'diff.meta'],
        [/^---\s.*/, 'diff.header.old'],
        [/^\+\+\+\s.*/, 'diff.header.new'],
        [/^@@.*@@.*/, 'diff.hunk'],
        [/^\\ No newline.*/, 'diff.meta'],
        [/^\+.*/, 'diff.added'],
        [/^-.*/, 'diff.removed'],
        [/^!.*/, 'diff.changed'],
      ],
    },
  })

  monaco.editor.defineTheme(THEME, {
    base: 'vs',
    inherit: true,
    rules: [
      { token: 'diff.file', foreground: '9a5a05', fontStyle: 'bold' },
      { token: 'diff.meta', foreground: '6e7977' },
      { token: 'diff.header.old', foreground: '7a7168' },
      { token: 'diff.header.new', foreground: '7a7168' },
      { token: 'diff.hunk', foreground: '2f7c8f' },
      { token: 'diff.added', foreground: '176b49' },
      { token: 'diff.removed', foreground: 'a63f30' },
      { token: 'diff.changed', foreground: '8a6a14' },
    ],
    colors: {
      'editor.background': '#fbfaf7',
      'editor.foreground': '#2b312f',
      'editorGutter.background': '#fbfaf7',
      'editorLineNumber.foreground': '#b3b0a7',
      'editorLineNumber.activeForeground': '#6e7977',
      'editor.selectionBackground': '#f1d9b1',
      'editor.inactiveSelectionBackground': '#f6e8cf',
      'editor.lineHighlightBackground': '#fbfaf7',
      'editorCursor.foreground': '#9a5a05',
      'editorWidget.background': '#ffffff',
      'editorWidget.border': '#dfdcd3',
      'editorIndentGuide.background1': '#eceae3',
      'editorIndentGuide.activeBackground1': '#d8d5cc',
      'scrollbarSlider.background': '#c9c6bd80',
      'scrollbarSlider.hoverBackground': '#b8b5aca0',
      'scrollbarSlider.activeBackground': '#a8a59ca0',
    },
  })
}

const props = withDefaults(
  defineProps<{
    diff: string
    loading?: boolean
    emptyTitle?: string
    emptyHint?: string
  }>(),
  {
    loading: false,
    emptyTitle: '尚无代码改动',
    emptyHint: '任务完成后，这里会自动载入工作区的 unified diff。',
  },
)

const host = ref<HTMLElement | null>(null)
const hasDiff = computed(() => props.diff.trim().length > 0)

let editor: monaco.editor.IStandaloneCodeEditor | null = null
let decorationCollection: monaco.editor.IEditorDecorationsCollection | null = null

function decorationFor(line: string): string | null {
  if (line.startsWith('diff --git') || line.startsWith('index ')) return 'cp-dl-file'
  if (line.startsWith('@@')) return 'cp-dl-hunk'
  if (line.startsWith('+++') || line.startsWith('---')) return 'cp-dl-header'
  if (line.startsWith('+')) return 'cp-dl-add'
  if (line.startsWith('-')) return 'cp-dl-del'
  return null
}

function applyValue(): void {
  if (!editor || !decorationCollection) return

  const text = props.diff
  editor.setValue(text)
  decorationCollection.clear()
  if (!text) return

  const decorations: monaco.editor.IModelDeltaDecoration[] = []
  text.split('\n').forEach((line, index) => {
    const className = decorationFor(line)
    if (!className) return
    decorations.push({
      range: new monaco.Range(index + 1, 1, index + 1, 1),
      options: { isWholeLine: true, className },
    })
  })
  decorationCollection.set(decorations)
  editor.setScrollPosition({ scrollTop: 0, scrollLeft: 0 })
}

onMounted(async () => {
  registerDiffLanguage()
  if (!host.value) return

  editor = monaco.editor.create(host.value, {
    value: '',
    language: 'diff',
    theme: THEME,
    readOnly: true,
    domReadOnly: true,
    automaticLayout: true,
    ariaLabel: '代码改动（只读 unified diff）',
    minimap: { enabled: false },
    lineNumbers: 'off',
    lineDecorationsWidth: 18,
    lineNumbersMinChars: 0,
    folding: false,
    glyphMargin: false,
    renderLineHighlight: 'none',
    renderWhitespace: 'none',
    scrollBeyondLastLine: false,
    scrollbar: {
      verticalScrollbarSize: 10,
      horizontalScrollbarSize: 10,
      useShadows: false,
    },
    overviewRulerLanes: 0,
    hideCursorInOverviewRuler: true,
    contextmenu: false,
    links: false,
    smoothScrolling: true,
    cursorStyle: 'line-thin',
    cursorBlinking: 'solid',
    fontFamily:
      '"Cascadia Mono", "Cascadia Code", "JetBrains Mono", "SFMono-Regular", Consolas, monospace',
    fontSize: 13,
    lineHeight: 21,
    padding: { top: 14, bottom: 18 },
    tabSize: 4,
    detectIndentation: false,
    wordWrap: 'off',
  })
  decorationCollection = editor.createDecorationsCollection()
  applyValue()
  await nextTick()
  editor.layout()
})

watch(
  () => props.diff,
  () => {
    applyValue()
  },
)

watch(hasDiff, async (visible) => {
  if (!visible) return
  await nextTick()
  editor?.layout()
})

onBeforeUnmount(() => {
  decorationCollection?.clear()
  decorationCollection = null
  editor?.dispose()
  editor = null
})
</script>

<template>
  <div class="diff-view">
    <div v-show="hasDiff" ref="host" class="diff-host" />

    <div v-if="!hasDiff" class="diff-empty">
      <p class="diff-empty-title">{{ loading ? '正在读取改动…' : emptyTitle }}</p>
      <p v-if="!loading && emptyHint" class="diff-empty-hint">{{ emptyHint }}</p>
    </div>
  </div>
</template>

<style scoped>
.diff-view {
  position: relative;
  height: 100%;
  min-height: 0;
  background: #fbfaf7;
}

.diff-host {
  position: absolute;
  inset: 0;
}

.diff-empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 8px;
  padding: 28px 24px;
  text-align: left;
}

.diff-empty-title {
  margin: 0;
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--text-dim);
  letter-spacing: 0.02em;
}

.diff-empty-hint {
  margin: 0;
  max-width: 60ch;
  font-size: 12px;
  line-height: 1.7;
  color: var(--faint);
  text-wrap: pretty;
}

.diff-host :deep(.cp-dl-add) {
  background: rgba(23, 107, 73, 0.1);
}

.diff-host :deep(.cp-dl-del) {
  background: rgba(166, 63, 48, 0.08);
}

.diff-host :deep(.cp-dl-hunk) {
  background: rgba(47, 124, 143, 0.08);
}

.diff-host :deep(.cp-dl-file) {
  background: rgba(154, 90, 5, 0.05);
}

.diff-host :deep(.cp-dl-header) {
  background: rgba(25, 35, 32, 0.025);
}

.diff-host :deep(.view-line) {
  white-space: pre;
}
</style>
