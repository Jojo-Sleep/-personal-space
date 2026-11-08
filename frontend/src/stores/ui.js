/**
 * UI 状态：抽屉 / 弹层 / 确认框 / 搜索 / 移动导航 / 占位说明层。
 *
 * Esc 关闭顺序：modal → drawer → search（见 App.vue 的全局按键处理）。
 * 抽屉与弹层打开时锁 body 滚动，关闭时恢复。
 */

import { defineStore } from 'pinia'

import * as miscApi from '@/api/misc'
import { PLACEHOLDER_TEMPLATE } from '@/utils/brand'

/** 记录打开浮层前的 body.overflow，关闭时精确恢复。 */
let previousOverflow = ''

export const useUiStore = defineStore('ui', {
  state: () => ({
    /** @type {{open: boolean, nodeId: number|null}} 文件详情抽屉 */
    drawer: { open: false, nodeId: null },
    /** @type {{kind: string|null, payload: object}} 弹层：new-folder / rename / share / quota / null */
    modal: { kind: null, payload: {} },
    /** @type {{pending: object|null}} 全局确认框 */
    confirm: { pending: null },
    /** 顶栏搜索面板是否展开。 */
    searchOpen: false,
    /** 移动端导航抽屉是否展开。 */
    mobileNav: false,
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
    /** 页面级 loading（视图首屏取数）。 */
    pageLoading: false,
  }),

  getters: {
    /** 抽屉是否打开。 */
    hasDrawer: (state) => state.drawer.open,
    /** 是否有弹层打开。 */
    hasModal: (state) => state.modal.kind !== null,
  },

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
     * 打开文件详情抽屉。
     * @param {number} nodeId 节点 id
     */
    openDrawer(nodeId) {
      this.drawer = { open: true, nodeId: Number(nodeId) }
      this.lockScroll()
    },

    /** 关闭抽屉。 */
    closeDrawer() {
      this.drawer = { open: false, nodeId: null }
      if (!this.modal.kind && !this.placeholder.open) this.unlockScroll()
    },

    /**
     * 打开弹层。
     * @param {string} kind 弹层类型
     * @param {object} [payload] 附加数据
     */
    openModal(kind, payload = {}) {
      this.modal = { kind, payload }
      this.lockScroll()
    },

    /** 关闭弹层。 */
    closeModal() {
      this.modal = { kind: null, payload: {} }
      if (!this.drawer.open && !this.placeholder.open) this.unlockScroll()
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
      if (!this.drawer.open && !this.modal.kind && !this.placeholder.open) this.unlockScroll()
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
      if (!this.drawer.open && !this.modal.kind) this.unlockScroll()
    },

    /**
     * 设置页面 loading。
     * @param {boolean} value 是否加载中
     */
    setPageLoading(value) {
      this.pageLoading = Boolean(value)
    },

    /**
     * 设置顶栏面包屑。
     * @param {Array<{name: string, href: string}>} crumbs 面包屑数组
     */
    setCrumbs(crumbs) {
      this.crumbs = Array.isArray(crumbs) ? crumbs : []
    },

    /**
     * Esc 的统一关闭顺序：modal → drawer → search。
     * @returns {boolean} 是否消费了这次按键
     */
    handleEscape() {
      if (this.placeholder.open) {
        this.closePlaceholder()
        return true
      }
      if (this.modal.kind) {
        this.closeModal()
        return true
      }
      if (this.confirm.pending) {
        this.settleConfirm(false)
        return true
      }
      if (this.drawer.open) {
        this.closeDrawer()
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

export default useUiStore
