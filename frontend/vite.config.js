import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

/**
 * 构建/开发两套 base —— 与 `createWebHistory('/')` **故意不一致**：
 * - 资源 URL 在 `base` 下解析：生产为 `/static/dist/assets/*`（由 FastAPI 的 StaticFiles 托管）；
 * - 路由 URL 由 `createWebHistory('/')` 决定，永远是 `/space` 而不是 `/static/dist/space`。
 *
 * ⚠️ 不要把 `import.meta.env.BASE_URL` 传给 `createWebHistory`，否则生产刷新即 404。
 */
export default defineConfig(({ command }) => ({
  plugins: [vue()],
  base: command === 'build' ? '/static/dist/' : '/',
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  build: {
    outDir: '../app/static/dist', // 相对 frontend/ 解析 → app/static/dist
    emptyOutDir: true, // 目标在 root 之外，必须显式声明
    assetsDir: 'assets',
    target: 'es2020',
    sourcemap: false,
  },
  server: {
    port: 5173,
    strictPort: true,
    // changeOrigin 必须 false：保住 Host，后端的 verify_write_origin 才认（true → 所有 POST 403）
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false },
      '/thumb': { target: 'http://127.0.0.1:8000', changeOrigin: false },
      '/static': { target: 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
}))
