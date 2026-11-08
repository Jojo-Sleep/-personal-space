/** 备忘录接口（D3/M3）。 */

import { del, get, post, put } from './http'

/**
 * 列表 + 标签计数 + 搜索。
 * @param {{tag?: string, q?: string, page?: number}} params 参数
 * @returns {Promise<object>} `{items, counts_by_tag, tag, q, page, active_default_id}`
 */
export function listNotes(params = {}) {
  return get('/api/notes', params)
}

/**
 * 单篇详情（含渲染后的 HTML）。
 * @param {number} id 笔记 id
 * @returns {Promise<object>} 详情
 */
export function noteDetail(id) {
  return get(`/api/notes/${id}`)
}

/**
 * 新建笔记。
 * @param {{title?: string, notebook_id?: number}} payload 参数
 * @returns {Promise<{id: number, title: string}>} 结果
 */
export function createNote(payload = {}) {
  return post('/api/notes', payload)
}

/**
 * 保存（自动保存 / Ctrl+S）。响应里带最新 `html`，右侧阅读区直接用。
 * @param {number} id 笔记 id
 * @param {{title?: string, content_md?: string}} payload 变更字段
 * @returns {Promise<object>} `{saved_at, word_count, excerpt, title, meta_line, html}`
 */
export function saveNote(id, payload) {
  return put(`/api/notes/${id}`, payload)
}

/**
 * 删除笔记（软删）。
 * @param {number} id 笔记 id
 * @returns {Promise<{ok: boolean}>} 结果
 */
export function deleteNote(id) {
  return del(`/api/notes/${id}`)
}

export default { listNotes, noteDetail, createNote, saveNote, deleteNote }
