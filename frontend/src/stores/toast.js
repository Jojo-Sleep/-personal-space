/**
 * 全局提示队列（ToastHost 消费）。
 *
 * 规则：同时最多 3 条，超出丢弃最旧；`onAction` 用于"已移入回收站 · 撤销"这类提示。
 */

import { defineStore } from 'pinia'

/** 自增 id（提示之间互相独立）。 */
let seq = 0

export const useToastStore = defineStore('toast', {
  state: () => ({
    /** @type {Array<{id: number, message: string, tone: string, actionLabel: string, onAction: Function|null}>} */
    items: [],
  }),

  getters: {
    /** 当前可见的提示（最多 3 条）。 */
    visible: (state) => state.items.slice(-3),
  },

  actions: {
    /**
     * 推入一条提示。
     * @param {object} payload 提示内容
     * @param {string} payload.message 文案
     * @param {'ok'|'warn'|'error'} [payload.tone] 语气
     * @param {number} [payload.timeout] 自动消失毫秒数（0 = 不自动消失）
     * @param {string} [payload.actionLabel] 动作按钮文案
     * @param {Function|null} [payload.onAction] 动作回调
     * @returns {number} 提示 id
     */
    push({ message, tone = 'ok', timeout = 2400, actionLabel = '', onAction = null }) {
      const id = ++seq
      this.items.push({ id, message, tone, actionLabel, onAction })
      while (this.items.length > 3) this.items.shift()
      if (timeout > 0) {
        window.setTimeout(() => this.dismiss(id), timeout)
      }
      return id
    },

    /**
     * 关闭指定提示。
     * @param {number} id 提示 id
     */
    dismiss(id) {
      this.items = this.items.filter((item) => item.id !== id)
    },

    /**
     * 成功提示。
     * @param {string} message 文案
     * @param {object} [options] 附加选项
     */
    success(message, options = {}) {
      return this.push({ message, tone: 'ok', ...options })
    },

    /**
     * 警告提示。
     * @param {string} message 文案
     * @param {object} [options] 附加选项
     */
    warn(message, options = {}) {
      return this.push({ message, tone: 'warn', ...options })
    },

    /**
     * 错误提示：FORBIDDEN 用服务端原文，其余用通用文案。
     * @param {unknown} error 异常（{@link ApiError} 或普通 Error）
     */
    error(error) {
      const code = error && error.code ? String(error.code) : ''
      const raw = error && error.message ? String(error.message) : ''
      let message = '操作未完成，请稍后再试'
      if (code === 'FORBIDDEN' || code === 'VALIDATION_ERROR' || code === 'RATE_LIMITED') {
        message = raw || message
      } else if (code === 'QUOTA_EXCEEDED') {
        message = raw || '空间配额已满，请清理后再试'
      } else if (code === 'FILE_TOO_LARGE') {
        message = raw || '文件超过单文件上限'
      } else if (code === 'CONFLICT') {
        message = raw || '该操作已被处理'
      } else if (code === 'BAD_RESPONSE') {
        message = '服务返回了非 JSON 响应，请刷新页面后重试'
      } else if (raw && code === '') {
        message = raw
      }
      return this.push({ message, tone: 'error', timeout: 3200 })
    },

    /** 清空全部提示。 */
    clear() {
      this.items = []
    },
  },
})

export default useToastStore
