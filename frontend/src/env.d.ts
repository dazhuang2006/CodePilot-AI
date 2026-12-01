/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** 可选：后端 API 基地址。默认走 Vite 代理 `/api`。 */
  readonly VITE_API_BASE?: string
  /** 可选：后端配置了 CODEPILOT_API_TOKEN 时填同一个值。 */
  readonly VITE_API_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
