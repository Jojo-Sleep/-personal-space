import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { syncViewport } from './router/guards'
import { useAuthStore } from './stores/auth'
import { useThemeStore } from './stores/theme'
import { useToastStore } from './stores/toast'
import './styles/spa.css'

/**
 * 启动顺序（docs/04-VUE-MIGRATION.md 附图 A）：
 * 1. 建 Pinia / app；
 * 2. `auth.bootstrap()` 拿到外壳上下文（否则守卫会把已登录用户误送登录页）；
 * 3. 装 router、等首屏路由解析完成；
 * 4. mount → 移除 `#boot` → 置 `window.__APP_READY__`。
 */
async function boot() {
  const app = createApp(App)
  const pinia = createPinia()

  app.use(pinia)

  // 主题：index.html 的内联脚本已按 Cookie 写好 data-theme，这里只同步 store
  const theme = useThemeStore(pinia)
  theme.init()
  theme.apply(theme.theme)

  // `?viewport=390` 在 Vue 挂载前再同步一次（覆盖 body 类）
  syncViewport()

  const auth = useAuthStore(pinia)
  await auth.bootstrap()

  app.use(router)
  await router.isReady()

  app.mount('#app')

  const bootLayer = document.getElementById('boot')
  if (bootLayer && bootLayer.parentNode) {
    bootLayer.parentNode.removeChild(bootLayer)
  }
  document.body.removeAttribute('v-cloak')

  // 全局兜底：未捕获的 Promise 异常 → 提示，避免"点了没反应"
  window.addEventListener('unhandledrejection', (event) => {
    const reason = event.reason || {}
    if (reason && (reason.code === 'UNAUTHORIZED' || reason.name === 'AbortError')) return
    useToastStore(pinia).error(reason)
  })

  window.__APP_READY__ = true
}

boot().catch((error) => {
  // 启动期异常：把骨架换成可读提示，而不是白屏
  const bootLayer = document.getElementById('boot')
  if (bootLayer) {
    bootLayer.innerHTML =
      '<span class="boot__brand">共享空间</span>' +
      '<span class="boot__hint">页面初始化失败，请刷新重试（' +
      String((error && error.message) || '未知错误') +
      '）</span>'
  }
  if (window.console && window.console.error) window.console.error(error)
})
