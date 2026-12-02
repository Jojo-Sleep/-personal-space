/** 公开分享页接口（`/s/:code` 四态）。 */

import { get, post, put, uploadWithProgress } from './http'

/**
 * 四态：`invalid` | `gate` | `browse` | `deliver`。
 * @param {string} code 短码
 * @returns {Promise<object>} `{state, link, share_url, items, can_download, attempts_left, blocked, upload_max_mb}`
 */
export function shareState(code) {
  return get(`/api/share/${encodeURIComponent(code)}`)
}

/**
 * 校验提取码（正确时后端写 `zs_share_{code}` Cookie）。
 * @param {string} code 短码
 * @param {string} accessCode 提取码
 * @returns {Promise<{ok: boolean, remaining: number, blocked: boolean}>} 结果
 */
export function verifyCode(code, accessCode) {
  return post(`/api/share/${encodeURIComponent(code)}/verify`, { access_code: accessCode })
}

/**
 * 投递箱上传。
 * @param {string} code 短码
 * @param {File} file 文件
 * @param {(percent: number) => void} [onProgress] 进度回调
 * @returns {Promise<{ok: boolean, filename: string}>} 结果
 */
export function deliverUpload(code, file, onProgress) {
  const form = new FormData()
  form.append('file', file)
  return uploadWithProgress(`/api/share/${encodeURIComponent(code)}/upload`, form, onProgress)
}

/**
 * 公开分享页的缩略图地址（预览 / 下载模式）。
 * @param {string} code 短码
 * @param {number} nodeId 节点 id
 * @returns {string} 缩略图 URL
 */
export function thumbUrl(code, nodeId) {
  return `/api/share/${encodeURIComponent(code)}/files/${nodeId}/thumb`
}

/**
 * 下载地址（仅 `can_download` 为 true 时可用）。
 * @param {string} code 短码
 * @param {number} nodeId 节点 id
 * @returns {string} 下载 URL
 */
export function downloadUrl(code, nodeId) {
  return `/api/share/${encodeURIComponent(code)}/download/${nodeId}`
}

/**
 * 读取可在线编辑的内容（仅 `can_edit` 为 true 的链接）。
 * @param {string} code 短码
 * @param {number} nodeId 节点 id
 * @returns {Promise<object>} `{id, name, kind, text, html, editable, hint, mime_label, size_text, truncated, version}`
 */
export function fileContent(code, nodeId) {
  return get(`/api/share/${encodeURIComponent(code)}/files/${nodeId}/content`)
}

/**
 * 保存内容（整份覆盖；`version` 不一致时后端返回 409）。
 * @param {string} code 短码
 * @param {number} nodeId 节点 id
 * @param {object|string} payload 字符串 = 纯文本；对象 = `{text}` 或 `{html, version}`
 * @returns {Promise<object>} `{ok, kind, size, size_text, version}`
 */
export function saveFileContent(code, nodeId, payload) {
  return put(`/api/share/${encodeURIComponent(code)}/files/${nodeId}/content`, payload)
}
