/** 杂项接口：D1 首页聚合、待办、全局搜索、主题偏好、占位埋点。 */

import { del, get, post } from './http'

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
 *
 * `source` 表示这条待办从备忘录里选出：带上 `{note_id, line}` 后，
 * 后端会把两边待办的勾选状态双向同步。
 * @param {string} title 待办内容
 * @param {boolean} [routine] 是否日常待办
 * @param {{note_id: number, line: number}|null} [source] 备忘录来源
 * @returns {Promise<object>} `{id, title, progress:{done,total}}`
 */
export function createTodo(title, routine = false, source = null) {
  const body = { title, routine }
  if (source && source.note_id != null) {
    body.note_id = source.note_id
    body.line = source.line
  }
  return post('/api/todos', body)
}

/**
 * 删除待办。
 * @param {number} id 待办 id
 * @returns {Promise<object>} `{ok, progress:{done,total}}`
 */
export function deleteTodo(id) {
  return del(`/api/todos/${id}`)
}

/**
 * 切换待办「日常」标记。
 * @param {number} id 待办 id
 * @param {boolean} routine 是否为日常任务
 * @returns {Promise<object>} `{id, routine}`
 */
export function setTodoRoutine(id, routine) {
  return post(`/api/todos/${id}/routine`, { routine })
}

/**
 * 备忘录里未完成的待办（新增待办时可选的来源）。
 * @returns {Promise<object>} `{items:[{note_id,note_title,line,title}], total}`
 */
export function getNoteTasks() {
  return get('/api/note-tasks')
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
