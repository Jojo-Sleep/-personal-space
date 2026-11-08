/**
 * 认证与外壳状态。
 *
 * `bootstrap()` 是唯一的入口：一次 `GET /api/bootstrap` 写满 user / admin / brand / nav。
 * 幂等（`ready` 后不重复请求），并发调用共享同一个 Promise。
 */

import { defineStore } from 'pinia'

import * as authApi from '@/api/auth'
import { BRAND_FALLBACK } from '@/utils/brand'

/** 空配额（bootstrap 失败时的兜底，避免模板里判空）。 */
const EMPTY_QUOTA = Object.freeze({
  occupied: 0,
  used: 0,
  trash: 0,
  capacity: 0,
  percent: 0,
  occupied_percent: 0,
  level: 'ok',
  used_text: '0 B',
  capacity_text: '0 B',
  trash_text: '0 B',
  summary: '0 B / 0 B · 0%',
  file_count: 0,
  folder_count: 0,
})

export const useAuthStore = defineStore('auth', {
  state: () => ({
    /** @type {object|null} 前台身份 */
    user: null,
    /** @type {object|null} 后台身份（caps 等派生字段） */
    admin: null,
    /** @type {object} 品牌常量 */
    brand: { ...BRAND_FALLBACK },
    /** @type {{spaces: Array<object>, quota: object}} 侧栏导航数据 */
    nav: { spaces: [], quota: { ...EMPTY_QUOTA } },
    /** @type {'light'|'dark'} */
    theme: 'light',
    /** bootstrap 是否已完成 */
    ready: false,
    /** 是否正在 bootstrap（并发去重） */
    booting: false,
  }),

  getters: {
    /** 是否已登录。 */
    isAuthed: (state) => Boolean(state.user),
    /** 是否拥有后台身份。 */
    isAdmin: (state) => Boolean(state.admin),
    /** 后台能力集合。 */
    caps: (state) => (state.admin && state.admin.caps) || [],
    /** 是否具备任一写能力。 */
    canWrite: (state) => Boolean(state.admin && state.admin.can_write),
    /** 是否可见系统设置。 */
    canSettings: (state) => Boolean(state.admin && state.admin.can_settings),
    /** 是否可导出审计。 */
    canExport: (state) => Boolean(state.admin && state.admin.can_export),
    /** 显示名。 */
    displayName: (state) => (state.user ? state.user.display_name : ''),
    /** 头像色。 */
    avatarColor: (state) => (state.user ? state.user.avatar_color : '#14161A'),
    /** 个人空间配额。 */
    quota: (state) => state.nav.quota || EMPTY_QUOTA,
    /** 侧栏空间列表。 */
    spaces: (state) => state.nav.spaces || [],
  },

  actions: {
    /**
     * 拉取外壳上下文（幂等 + 并发去重）。
     * @param {boolean} [force] 强制重新拉取
     * @returns {Promise<boolean>} 是否已登录
     */
    async bootstrap(force = false) {
      if (this.ready && !force) return this.isAuthed
      if (this.booting) {
        await new Promise((resolve) => {
          const timer = window.setInterval(() => {
            if (!this.booting) {
              window.clearInterval(timer)
              resolve()
            }
          }, 20)
        })
        return this.isAuthed
      }

      this.booting = true
      try {
        const data = await authApi.getBootstrap()
        this.applyBootstrap(data)
        return this.isAuthed
      } catch (error) {
        // 外壳拉不到时保持匿名态，守卫会把用户送去登录页
        this.user = null
        this.admin = null
        return false
      } finally {
        this.booting = false
        this.ready = true
      }
    },

    /**
     * 把 bootstrap 数据写进 state。
     * @param {object} data `/api/bootstrap` 的 data
     */
    applyBootstrap(data) {
      if (!data) return
      this.user = data.user || null
      this.admin = data.admin || null
      this.brand = data.brand ? { ...BRAND_FALLBACK, ...data.brand } : { ...BRAND_FALLBACK }
      this.theme = data.theme === 'dark' ? 'dark' : 'light'
      this.nav = {
        spaces: (data.nav && data.nav.spaces) || [],
        quota: (data.nav && data.nav.quota) || { ...EMPTY_QUOTA },
      }
      document.documentElement.dataset.theme = this.theme
    },

    /**
     * 登录。
     * @param {{email: string, password: string, remember?: boolean, next?: string}} payload 表单
     * @returns {Promise<object>} `{ok, next, remaining, requires_captcha, lock_seconds}`
     */
    async login(payload) {
      const data = await authApi.login(payload)
      if (data && data.ok) {
        this.user = data.user || null
        this.admin = data.admin || null
        this.ready = true
        // 会话建立后重新拉一次外壳，拿到侧栏空间与配额
        await this.bootstrap(true)
      }
      return data
    },

    /**
     * 登出：撤销会话 → 清空 state → 回登录页。
     */
    async logout() {
      try {
        await authApi.logout()
      } catch (error) {
        /* 登出失败也要清本地态，避免看起来"退不出去" */
      }
      this.user = null
      this.admin = null
      this.nav = { spaces: [], quota: { ...EMPTY_QUOTA } }
      this.ready = true
      const { default: router } = await import('@/router')
      await router.replace({ name: 'login', query: { logout: '1' } })
    },

    /**
     * 401 处理：清 auth（**不清 theme**）→ 跳 `/login?next=`。
     * 并发去重由 `api/http.js` 的 `redirecting` 标志完成。
     */
    async handle401() {
      const { default: router } = await import('@/router')
      this.user = null
      this.admin = null
      this.ready = true
      const current = router.currentRoute.value
      if (current.name === 'login') return
      await router.replace({ name: 'login', query: { next: current.fullPath } })
    },

    /**
     * 重新拉取外壳（改配额 / 改角色后调用）。
     */
    async refresh() {
      await this.bootstrap(true)
    },
  },
})

export default useAuthStore
