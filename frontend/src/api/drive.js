/** 云空间接口：列表、详情、上传（XHR）、新建文件夹/文档、在线编辑、改名/移动、回收站、下载。 */

import { del, get, post, put, uploadWithProgress } from './http'

/**
 * 目录列举。
 * @param {object} params 查询参数
 * @param {string} [params.owner_type] `user` | `space`
 * @param {number|null} [params.owner_id] 归属 id
 * @param {number|null} [params.folder] 目录 id（缺省 = 根）
 * @param {number|null} [params.space] 共享空间 id
 * @param {boolean} [params.trash] 是否回收站
 * @param {'list'|'grid'} [params.view] 视图模式
 * @param {string} [params.sort] 排序
 * @param {string} [params.q] 关键词
 * @param {string} [params.type] 类型过滤
 * @returns {Promise<object>} `{items, breadcrumb, total, quota, masks, root, spaces, sort_options, view}`
 */
export function listFiles(params = {}) {
  const query = { ...params }
  if (query.trash !== undefined) query.trash = query.trash ? 1 : 0
  return get('/api/files', query)
}

/**
 * 抽屉详情。
 * @param {number} id 节点 id
 * @returns {Promise<object>} 全字段（含 `thumb_url`）
 */
export function fileDetail(id) {
  return get(`/api/files/${id}`)
}

/**
 * 上传单个文件（带进度）。
 * @param {File} file 文件
 * @param {object} options 归属
 * @param {'user'|'space'} [options.ownerType] 归属类型
 * @param {number|null} [options.ownerId] 归属 id
 * @param {number|null} [options.parentId] 父目录 id
 * @param {(percent: number) => void} [onProgress] 进度回调
 * @returns {Promise<object>} `{node_id, name, size, size_text, quota}`
 */
export function upload(file, { ownerType = 'user', ownerId = null, parentId = null } = {}, onProgress) {
  const form = new FormData()
  form.append('file', file)
  form.append('owner_type', ownerType)
  if (ownerId) form.append('owner_id', String(ownerId))
  if (parentId) form.append('parent_id', String(parentId))
  return uploadWithProgress('/api/files/upload', form, onProgress)
}

/**
 * 新建文件夹。
 * @param {object} payload `{owner_type, owner_id, parent_id, name}`
 * @returns {Promise<{node_id: number, name: string}>} 结果
 */
export function createFolder(payload) {
  return post('/api/folders', payload)
}

/**
 * 重命名。
 * @param {number} id 节点 id
 * @param {string} name 新名字
 * @returns {Promise<{ok: boolean}>} 结果
 */
export function renameNode(id, name) {
  return post(`/api/files/${id}`, { action: 'rename', name })
}

/**
 * 软删除（进回收站）。
 * @param {number} id 节点 id
 * @returns {Promise<object>} `{ok, node_id, quota}`
 */
export function softDelete(id) {
  return del(`/api/files/${id}`)
}

/**
 * 从回收站还原。
 * @param {number} id 节点 id
 * @returns {Promise<object>} `{ok, quota}`
 */
export function restore(id) {
  return post(`/api/files/${id}/restore`, {})
}

/**
 * 彻底删除。
 * @param {number} id 节点 id
 * @returns {Promise<object>} `{ok, freed_bytes, quota}`
 */
export function purge(id) {
  return del(`/api/files/${id}/purge`)
}

/**
 * 清空回收站。
 * @param {object} payload `{owner_type, owner_id}`
 * @returns {Promise<object>} `{ok, freed_bytes, quota}`
 */
export function emptyTrash(payload) {
  return post('/api/files/trash/empty', payload)
}

/**
 * 新建在线文档（Word / Excel / PPT / 纯文本）。
 *
 * 后端会写好初始内容（一行提示语 / 一行表头），因此新文件立刻可预览可下载，
 * 不是 0 字节的空壳。
 *
 * @param {object} payload `{owner_type, owner_id, parent_id, kind, name}`
 *   `kind` 取 `word|excel|ppt|text`；`name` 留空则用后端默认名。
 * @returns {Promise<{node_id: number, name: string, kind: string, size_text: string, quota: object}>} 新建结果
 */
export function createDoc(payload) {
  return post('/api/files/doc', payload)
}

/**
 * 读取在线编辑所需的内容。
 *
 * `editable` 已经合入了「权限」与「内容可用性」（占位/不支持类型一律 false），
 * 前端不需要再自己拼条件。`html` 只有 Word 有值：它是后端白名单消毒过的
 * 受限富文本（字体/字号/颜色/对齐/列表），前端可以安全地 `v-html`。
 *
 * @param {number} id 节点 id
 * @returns {Promise<{id: number, name: string, kind: string, text: string, html: string, editable: boolean, hint: string, size_text: string, truncated: boolean}>} 内容
 */
export function getContent(id) {
  return get(`/api/files/${id}/content`)
}

/**
 * 保存在线编辑的内容（整份覆盖原文件）。
 *
 * 两种入参形态都支持：
 *   1. `saveContent(id, '纯文本')` —— 老的调用方式，等价于 `{text}`；
 *   2. `saveContent(id, {html: '<p>…</p>'})` —— Word 富文本；
 *      `saveContent(id, {text: '…'})` —— 显式纯文本（Excel / PPT / 文本）。
 *
 * 后端在同时收到两者时以 `html` 优先，且非 Word 类型会忽略 `html`，
 * 所以这里不需要按类型分支，调用方给什么就是什么。
 *
 * @param {number} id 节点 id
 * @param {string|{text?: string, html?: string}} payload 内容
 * @returns {Promise<{ok: boolean, kind: string, size: number, size_text: string, quota: object}>} 保存结果
 */
export function saveContent(id, payload) {
  const body = typeof payload === 'string' ? { text: payload } : payload || {}
  return put(`/api/files/${id}/content`, body)
}

/**
 * 复制节点到指定目录（「复制 + 粘贴」的粘贴动作）。
 *
 * 后端生成的是**副本**（同目录粘贴会自动去重成 `名称(1).ext`），不是移动；
 * 文件夹会连子节点一起复制。
 *
 * @param {number} id 源节点 id
 * @param {number|null} parentId 目标目录（null = 根）
 * @returns {Promise<{node_id: number, name: string, size: number, size_text: string, quota: object}>} 副本
 */
export function copyNode(id, parentId = null) {
  return post(`/api/files/${id}/copy`, { parent_id: parentId })
}

/**
 * 应用内下载地址（用 `<a href>` 触发，不要用 fetch+blob，否则 401 会变成"下载了一个 JSON 文件"）。
 * @param {number} id 节点 id
 * @returns {string} 下载 URL
 */
export function downloadUrl(id) {
  return `/api/files/${id}/download`
}

/**
 * 原始字节地址（内联预览用）：图片放大、视频播放、音频试听都指向它。
 *
 * 与 `downloadUrl` 的区别是响应头 `Content-Disposition: inline`——
 * `<img src>` / `<video src>` 拿到 attachment 会拒绝渲染，只能下载。
 *
 * @param {number} id 节点 id
 * @returns {string} 内联预览 URL
 */
export function rawUrl(id) {
  return `/api/files/${id}/raw`
}
