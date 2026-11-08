/** 公开分享页接口（`/s/:code` 四态）。 */

import { get, post, uploadWithProgress } from './http'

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
 * 下载地址（仅 `can_download` 为 true 时可用）。
 * @param {string} code 短码
 * @param {number} nodeId 节点 id
 * @returns {string} 下载 URL
 */
export function downloadUrl(code, nodeId) {
  return `/api/share/${encodeURIComponent(code)}/download/${nodeId}`
}

export default { shareState, verifyCode, deliverUpload, downloadUrl }
