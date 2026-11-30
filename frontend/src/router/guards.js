/**
 * 路由守卫。
 *
 * - `meta.requiresAuth` → 未登录去 `/login?next=当前路径`；
 * - `meta.requiresAdmin` → 无后台身份或缺少 `meta.cap` → 跳 `/space`；
 * - `meta.public && 已登录 && to.name === 'login'` → 回首页（`next` 优先）；
 * - `afterEach` 写 `document.title` 并同步 `?viewport=390`。
 *
 * `meta.cap` 只是客户端体验优化，不是安全边界：每个后台接口仍会返回 403。
 */

import { useAuthStore } from '@/stores/auth'

/**
 * 安装守卫。
 * @param {import('vue-router').Router} router 路由实例
 */
export function setupGuards(router) {
  router.beforeEach(async (to) => {
    const auth = useAuthStore()

    // 首次进入（含直链刷新）先确保外壳就绪，否则会把已登录用户误送登录页
    if (!auth.ready) {
      await auth.bootstrap()
    }

    // 根路径分流：管理员去后台，其余去个人空间，未登录去登录页
    if (to.name === 'root') {
      if (!auth.isAuthed) return { name: 'login' }
      return { name: auth.isAdmin ? 'admin' : 'space' }
    }

    // 已登录访问登录页 → 回 next 或首页
    if (to.name === 'login' && auth.isAuthed) {
      const next = typeof to.query.next === 'string' ? to.query.next : ''
      if (next && next.startsWith('/') && !next.startsWith('//')) return next
      return { name: auth.isAdmin ? 'admin' : 'space' }
    }

    if (to.meta.requiresAuth && !auth.isAuthed) {
      return { name: 'login', query: { next: to.fullPath } }
    }

    if (to.meta.requiresAdmin) {
      if (!auth.isAuthed) {
        return { name: 'login', query: { next: to.fullPath } }
      }
      const cap = to.meta.cap
      if (!auth.isAdmin) return { name: 'space' }
      if (cap && !auth.caps.includes(cap)) return { name: 'space' }
    }

    return true
  })

  router.afterEach((to) => {
    const brand = '共享空间'
    const title = to.meta && to.meta.title ? `${to.meta.title} · ${brand}` : brand
    document.title = title
    syncViewport()
  })
}

/**
 * `?viewport=390` 在 SPA 内部跳转后同步一次（挂 `<html>`，不是 `<body>`）。
 */
export function syncViewport() {
  const forced = new URLSearchParams(window.location.search).get('viewport') === '390'
  const root = document.documentElement
  if (forced) {
    root.dataset.vp = '390'
    root.classList.add('vp-mobile')
    document.body.classList.add('vp-mobile')
  } else {
    delete root.dataset.vp
    root.classList.remove('vp-mobile')
    document.body.classList.remove('vp-mobile')
  }
}

export default setupGuards
