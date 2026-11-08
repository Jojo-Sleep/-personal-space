/** 杂项接口：D1 首页聚合、待办、全局搜索、主题偏好、占位埋点。 */

import { get, post } from './http'

/**
 * D1/M1 首页全量聚合。
 * @returns {Promise<object>} Dashboard 数据
 */
export function getDashboard() {
  return get('/api/dashboard')
}

/**
 * 勾选/取消待办。
 * @param {number} id 待办 id
 * @param {boolean} done 目标状态
 * @returns {Promise<object>} `{id, done, progress:{done,total}}`
 */
export function toggleTodo(id, done) {
  return post(`/api/todos/${id}`, { done })
}

/**
 * 新增待办。
 * @param {string} title 内容
 * @returns {Promise<object>} `{id, title, progress}`
 */
export function createTodo(title) {
  return post('/api/todos', { title })
}

/**
 * 全局搜索（文件 / 笔记 / 标签各 ≤5 条）。
 * @param {string} q 关键词
 * @param {AbortSignal} [signal] 取消信号（防抖后取消上一次）
 * @returns {Promise<object>} `{q, files, notes, tags}`
 */
export function search(q, signal) {
  return get('/api/search', { q }, { signal })
}

/**
 * 保存主题偏好（写 Cookie + 同步 user.theme）。
 * @param {'light'|'dark'} theme 主题
 * @returns {Promise<{theme: string}>} 结果
 */
export function setTheme(theme) {
  return post('/api/prefs/theme', { theme })
}

/**
 * 占位功能点击埋点。
 * @param {string} feature 功能名
 * @param {string} dependency 依赖的系统
 * @returns {Promise<{message: string, feature: string}>} 说明文案
 */
export function reportPlaceholder(feature, dependency) {
  return post('/api/placeholder', { feature, dependency })
}

export default {
  getDashboard,
  toggleTodo,
  createTodo,
  search,
  setTheme,
  reportPlaceholder,
}
