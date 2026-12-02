import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

/**
 * 前后端**彻底分离**：前端自己构建、自己部署，后端只提供 `/api/*` 与两个二进制端点。
 *
 * - `base: '/'`：产物直接部署在站点根下（nginx / `vite preview` / 任意静态服务器）；
 * - `outDir: 'dist'`：产物留在 frontend 自己的目录里，**不再往 app/static 里塞**；
 * - 设计系统 CSS 放在 `frontend/public/css/`，由 public 原样拷贝到 `dist/css/`。
 *
 * 开发期浏览器只跟 5173 说话，下面几条代理把需要后端的请求转发到 8080
 * （本机 8000 被其他程序占用，故改 8080；改端口记得 dev 与 preview 两处同步）。
 */
export default defineConfig({
  plugins: [vue()],
  base: '/',
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    assetsDir: 'assets',
    target: 'es2020',
    sourcemap: false,
    // 框架运行时单独成块：业务代码变更时这一块 hash 不变，可长期命中缓存。
    // Vite 8 的 rolldown 只接受函数形式的 manualChunks（对象形式会报错）。
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            return 'vendor'
          }
        },
      },
    },
  },
  server: {
    port: 5173,
    strictPort: true,
    // changeOrigin 必须 false：保住 Host，后端的 verify_write_origin 才认（true → 所有 POST 403）
    proxy: {
      '/api': { target: 'http://127.0.0.1:8080', changeOrigin: false },
      '/thumb': { target: 'http://127.0.0.1:8080', changeOrigin: false },
      // 审计 CSV 不在 /api 下，不代理会被 SPA fallback 成 index.html（下载下来是一坨 HTML）
      '^/admin/audit/export\\.csv': { target: 'http://127.0.0.1:8080', changeOrigin: false },
    },
  },
  // `npm run preview` 也要能打通后端（否则预览时登录、缩略图全挂）
  preview: {
    port: 4173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8080', changeOrigin: false },
      '/thumb': { target: 'http://127.0.0.1:8080', changeOrigin: false },
      // 审计 CSV 不在 /api 下，不代理会被 SPA fallback 成 index.html（下载下来是一坨 HTML）
      '^/admin/audit/export\\.csv': { target: 'http://127.0.0.1:8080', changeOrigin: false },
    },
  },
})
