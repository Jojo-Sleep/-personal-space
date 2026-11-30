/** 备忘录接口（D3/M3）+ 标签域（R2）。 */

import { del, get, patch, post, put } from './http'

/**
 * 列表 + 标签计数 + 搜索。
 *
 * 三个筛选参数各管一件事：`tag` = 标签名；`notebook` = 笔记本名；
 * `untagged = 1` = 只看没有任何标签的笔记（「其他」视图）。
 * @param {{tag?: string, notebook?: string, untagged?: number, q?: string, page?: number}} params 参数
 * @returns {Promise<object>} `{items, counts_by_tag, counts, tag, notebook, untagged, q, page, active_default_id}`
 */
export function listNotes(params = {}) {
  return get('/api/notes', params)
}

/**
 * 单篇详情（含渲染后的 HTML）。
 * @param {number} id 笔记 id
 * @returns {Promise<object>} 详情（`{id, title, content_md, html, tags, word_count, meta_line, updated_at}`）
 */
export function noteDetail(id) {
  return get(`/api/notes/${id}`)
}

/**
 * 新建笔记。
 * @param {{title?: string, content_md?: string, tags?: string[], notebook_id?: number|null}} payload 参数
 * @returns {Promise<{id: number, title: string, tags: string[], notebook_id: number|null}>} 结果
 */
export function createNote(payload = {}) {
  return post('/api/notes', payload)
}

/**
 * 保存（自动保存 / Ctrl+S）。响应里带最新 `html`，右侧阅读区直接用。
 *
 * `tags` 是**全量替换**：传 `[]` 表示清空（该篇落到「其他」），省略表示不动标签。
 * @param {number} id 笔记 id
 * @param {{title?: string, content_md?: string, tags?: string[]}} payload 变更字段
 * @returns {Promise<object>} `{saved_at, word_count, excerpt, title, meta_line, html, tags}`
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

// ---------------------------------------------------------------------------
// 标签域：列表 / 新建（幂等）/ 改名 / 删除
// ---------------------------------------------------------------------------

/**
 * 当前用户全部标签 + **未删除**笔记计数。
 *
 * 与 `listNotes().counts.tags` 同口径（都排除回收站里的笔记），但这里多带 `id`
 * 且包含 `count = 0` 的新标签——标签管理器要能看见并删掉自己刚建的空标签。
 * @returns {Promise<{items: Array<{id: number, name: string, count: number}>, total: number}>} 标签列表
 */
export function listTags() {
  return get('/api/tags')
}

/**
 * 新建标签。**幂等**：已存在（大小写不敏感）时返回既有标签且 `created=false`，不报 409。
 * @param {string} name 标签名（后端会剥离前导 `#` 并校验 1–32 字、保留名）
 * @returns {Promise<{tag: {id: number, name: string, count: number}, created: boolean}>} 结果
 */
export function createTag(name) {
  return post('/api/tags', { name })
}

/**
 * 标签改名（引用它的笔记自动跟着改名，`note_tag` 一行都不动）。
 * @param {number} id 标签 id
 * @param {string} name 新名字
 * @returns {Promise<{tag: {id: number, name: string, count: number}, renamed: boolean}>} 结果
 */
export function renameTag(id, name) {
  return patch(`/api/tags/${id}`, { name })
}

/**
 * 删除标签：清关联 + 删标签行，**笔记一律不删**。
 * @param {number} id 标签 id
 * @returns {Promise<{ok: boolean, tag: {id: number, name: string}, affected_notes: number, orphan_notes: number}>} 结果
 *   `affected_notes` = 带过该标签的未删除笔记数；`orphan_notes` = 其中删完一个标签都不剩的数量。
 */
export function deleteTag(id) {
  return del(`/api/tags/${id}`)
}
