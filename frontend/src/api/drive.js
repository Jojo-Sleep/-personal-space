/** 云空间接口：列表、详情、上传（XHR）、新建文件夹、改名/移动、回收站、下载。 */

import { del, get, post, uploadWithProgress } from './http'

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
 * 移动到其它目录。
 * @param {number} id 节点 id
 * @param {number|null} parentId 目标目录 id
 * @returns {Promise<{ok: boolean}>} 结果
 */
export function moveNode(id, parentId) {
  return post(`/api/files/${id}`, { action: 'move', parent_id: parentId })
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
 * 应用内下载地址（用 `<a href>` 触发，不要用 fetch+blob，否则 401 会变成"下载了一个 JSON 文件"）。
 * @param {number} id 节点 id
 * @returns {string} 下载 URL
 */
export function downloadUrl(id) {
  return `/api/files/${id}/download`
}

export default {
  listFiles,
  fileDetail,
  upload,
  createFolder,
  renameNode,
  moveNode,
  softDelete,
  restore,
  purge,
  emptyTrash,
  downloadUrl,
}
