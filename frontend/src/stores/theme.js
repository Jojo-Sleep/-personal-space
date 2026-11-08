/**
 * 主题：`light` / `dark`。
 *
 * 三处一致：① `document.documentElement.dataset.theme`（视觉）
 * ② `zs_theme` Cookie（服务端 `resolve_theme` 读）③ `user.theme`（DB 兜底）。
 * SPA 负责 ①②，③ 由 `POST /api/prefs/theme` 顺手写库。
 * **只用 Cookie，不用 localStorage**。
 */

import { defineStore } from 'pinia'

import * as miscApi from '@/api/misc'

export const useThemeStore = defineStore('theme', {
  state: () => ({
    /** @type {'light'|'dark'} */
    theme: 'light',
    syncing: false,
  }),

  getters: {
    /** 是否深色。 */
    isDark: (state) => state.theme === 'dark',
    /** 按钮文案。 */
    nextLabel: (state) => (state.theme === 'dark' ? '切换到浅色' : '切换到深色'),
    /** 当前图标名。 */
    iconName: (state) => (state.theme === 'dark' ? 'sun' : 'moon'),
  },

  actions: {
    /**
     * 从 `<html data-theme>` 初始化（index.html 内联脚本已按 Cookie 预设）。
     */
    init() {
      const current = document.documentElement.dataset.theme
      this.theme = current === 'dark' ? 'dark' : 'light'
    },

    /**
     * 应用视觉主题。
     * @param {'light'|'dark'} theme 主题
     */
    apply(theme) {
      this.theme = theme === 'dark' ? 'dark' : 'light'
      document.documentElement.dataset.theme = this.theme
    },

    /**
     * 切换并持久化（失败只提示，不回滚视觉 —— Cookie 已经生效）。
     */
    async toggle() {
      const next = this.isDark ? 'light' : 'dark'
      this.apply(next)
      this.syncing = true
      try {
        await miscApi.setTheme(next)
      } catch (error) {
        const { useToastStore } = await import('@/stores/toast')
        useToastStore().push({
          message: '主题偏好未同步到账号，刷新后可能恢复为上次的值',
          tone: 'warn',
        })
      } finally {
        this.syncing = false
      }
    },
  },
})

export default useThemeStore
