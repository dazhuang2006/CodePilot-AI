import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

/**
 * 本仓库的 FastAPI 入口没有挂 CORSMiddleware，浏览器直接请求 8000 会被跨域策略拦下。
 * 开发/预览时统一走同源 `/api` 代理；如果后端以后加上 CORS，可用 VITE_API_BASE 直连。
 */
const apiProxy = {
  '/api': {
    target: 'http://127.0.0.1:8000',
    changeOrigin: false,
  },
}

export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: apiProxy,
  },
  preview: {
    host: '127.0.0.1',
    port: 4173,
    proxy: apiProxy,
  },
  build: {
    // Monaco 的 editor + worker 本身就有几 MB，单独告警没有意义。
    chunkSizeWarningLimit: 4096,
  },
})
