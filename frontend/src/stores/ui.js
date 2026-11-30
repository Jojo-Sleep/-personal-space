/**
 * UI 状态：确认框 / 搜索 / 占位说明层 / 面包屑。
 *
 * 说明：各弹窗（新建、重命名、邀请…）的开关由组件自己的 `open` prop 管，
 * 没有"全局弹层管理器"——所以这里只有占位说明层与确认框需要锁 body 滚动。
 *
 * Esc 关闭顺序：placeholder → confirm → search（见 App.vue 的全局按键处理）。
 */

import { defineStore } from 'pinia'

import * as miscApi from '@/api/misc'
import { PLACEHOLDER_TEMPLATE } from '@/utils/brand'

/** 记录打开浮层前的 body.overflow，关闭时精确恢复。 */
let previousOverflow = ''

export const useUiStore = defineStore('ui', {
  state: () => ({
    /** @type {{pending: object|null}} 全局确认框 */
    confirm: { pending: null },
    /** 顶栏搜索面板是否展开。 */
    searchOpen: false,
    /** @type {{open: boolean, feature: string, dep: string, message: string}} 占位说明层 */
    placeholder: { open: false, feature: '', dep: '', message: '' },
    /**
     * 顶栏面包屑。
     *
     * 设计文档只给了 `meta.title`，但 D2 需要显示目录路径（`云空间 / 文档 / 2026`），
     * 由视图在取数后调用 `setCrumbs()` 覆盖；缺省时 AppShell 用路由标题兜底。
     * @type {Array<{name: string, href: string}>}
     */
    crumbs: [],
  }),

  actions: {
    /** 锁 body 滚动。 */
    lockScroll() {
      previousOverflow = document.body.style.overflow
      document.body.style.overflow = 'hidden'
    },

    /** 恢复 body 滚动。 */
    unlockScroll() {
      document.body.style.overflow = previousOverflow || ''
    },

    /**
     * 通用确认框（返回 Promise<boolean>）。
     * @param {{title: string, desc?: string, okLabel?: string, tone?: string, onOk?: Function|null}} options 选项
     * @returns {Promise<boolean>} 用户是否确认
     */
    ask({ title, desc = '', okLabel = '确认', tone = 'primary', onOk = null }) {
      return new Promise((resolve) => {
        this.confirm.pending = { title, desc, okLabel, tone, onOk, resolve }
        this.lockScroll()
      })
    },

    /**
     * 结算确认框。
     * @param {boolean} accepted 用户选择
     */
    settleConfirm(accepted) {
      const pending = this.confirm.pending
      this.confirm.pending = null
      if (!this.placeholder.open) this.unlockScroll()
      if (!pending) return
      if (accepted && typeof pending.onOk === 'function') pending.onOk()
      pending.resolve(accepted)
    },

    /**
     * 打开占位功能说明层（同时埋点）。
     * @param {string} feature 功能名
     * @param {string} dep 依赖系统
     */
    async openPlaceholder(feature, dep) {
      this.placeholder = {
        open: true,
        feature,
        dep,
        message: PLACEHOLDER_TEMPLATE(feature, dep),
      }
      this.lockScroll()
      try {
        const data = await miscApi.reportPlaceholder(feature, dep)
        if (data && data.message) this.placeholder.message = data.message
      } catch (error) {
        /* 埋点失败不影响说明层展示 */
      }
    },

    /** 关闭占位说明层。 */
    closePlaceholder() {
      this.placeholder = { open: false, feature: '', dep: '', message: '' }
      this.unlockScroll()
    },

    /**
     * 设置顶栏面包屑。
     * @param {Array<{name: string, href: string}>} crumbs 面包屑数组
     */
    setCrumbs(crumbs) {
      this.crumbs = Array.isArray(crumbs) ? crumbs : []
    },

    /**
     * Esc 的统一关闭顺序：placeholder → confirm → search。
     * @returns {boolean} 是否消费了这次按键
     */
    handleEscape() {
      if (this.placeholder.open) {
        this.closePlaceholder()
        return true
      }
      if (this.confirm.pending) {
        this.settleConfirm(false)
        return true
      }
      if (this.searchOpen) {
        this.searchOpen = false
        return true
      }
      return false
    },
  },
})
