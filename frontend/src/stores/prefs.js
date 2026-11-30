/**
 * 本地偏好（**只存 localStorage，不进数据库**）。
 *
 * 为什么落本地而不落库：这些开关（提示音 / 列表密度 / 通知）目前没有任何后端消费者
 * —— `outbox` 表只落不发，改了也不会真发信。等真要接发件服务时再迁到 `user_pref` 表。
 *
 * 主题不在这里：它必须走 Cookie + `user.theme`（服务端首屏要读），见 `stores/theme.js`。
 */

import { defineStore } from 'pinia'

const STORAGE_KEY = 'zs_prefs_v1'

/** 默认值。 */
const DEFAULTS = Object.freeze({
  /** 站内消息提示 */
  notifySite: true,
  /** 邮件通知 */
  notifyMail: false,
  /** 每周摘要 */
  notifyDigest: true,
  /** 列表紧凑模式（行高更小，一屏多看两行） */
  compact: false,
  /** 上传完成后提示 */
  toastOnUpload: true,
})

export const usePrefsStore = defineStore('prefs', {
  state: () => ({ ...DEFAULTS, loaded: false }),

  actions: {
    /** 从 localStorage 读回（幂等）。 */
    load() {
      if (this.loaded) return
      try {
        const raw = window.localStorage.getItem(STORAGE_KEY)
        if (raw) {
          const parsed = JSON.parse(raw)
          for (const key of Object.keys(DEFAULTS)) {
            if (typeof parsed[key] === 'boolean') this[key] = parsed[key]
          }
        }
      } catch (error) {
        /* 隐私模式 / 坏 JSON：用默认值，不阻断页面 */
      }
      this.loaded = true
    },

    /** 写回 localStorage。 */
    persist() {
      try {
        const payload = {}
        for (const key of Object.keys(DEFAULTS)) payload[key] = Boolean(this[key])
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(payload))
      } catch (error) {
        /* 存不进去就算了，本次会话仍然生效 */
      }
    },

    /**
     * 设置单个开关。
     * @param {string} key 键名
     * @param {boolean} value 值
     */
    set(key, value) {
      if (!(key in DEFAULTS)) return
      this[key] = Boolean(value)
      this.persist()
    },

  },
})
