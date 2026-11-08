/** 共享空间接口（D4/M4）。 */

import { del, get, post } from './http'

/**
 * 空间列表（4 张卡 + 归属说明）。
 * @returns {Promise<object>} `{cards, quota, ownership_note}`
 */
export function listSpaces() {
  return get('/api/spaces')
}

/**
 * 空间详情。非成员返回 200 + `restricted:true`（不是 403）。
 * @param {number} id 空间 id
 * @returns {Promise<object>} 详情
 */
export function spaceDetail(id) {
  return get(`/api/spaces/${id}`)
}

/**
 * 新建空间（创建者成为 Owner）。
 * @param {{name: string, description?: string}} payload 参数
 * @returns {Promise<{space_id: number, name: string}>} 结果
 */
export function createSpace(payload) {
  return post('/api/spaces', payload)
}

/**
 * 变更成员角色。
 * @param {number} spaceId 空间 id
 * @param {number} userId 用户 id
 * @param {string} role 目标角色
 * @returns {Promise<{ok: boolean, badge: {role: string, label: string}}>} 结果
 */
export function changeRole(spaceId, userId, role) {
  return post(`/api/spaces/${spaceId}/members/${userId}`, { role })
}

/**
 * 移除成员。
 * @param {number} spaceId 空间 id
 * @param {number} userId 用户 id
 * @returns {Promise<{ok: boolean, member_count: number}>} 结果
 */
export function removeMember(spaceId, userId) {
  return del(`/api/spaces/${spaceId}/members/${userId}`)
}

/**
 * 邀请成员（占位：返回可复制链接）。
 * @param {number} spaceId 空间 id
 * @returns {Promise<{invite_url: string, message: string}>} 结果
 */
export function invite(spaceId) {
  return post(`/api/spaces/${spaceId}/invite`, {})
}

/**
 * 创建分享链接。
 * @param {object} payload `{space_id?, node_id?, title, mode, expires_in, need_code, access_code}`
 * @returns {Promise<{share: object}>} 结果
 */
export function createShare(payload) {
  return post('/api/shares', payload)
}

/**
 * 启用 / 停用分享链接。
 * @param {number} shareId 链接 id
 * @param {string} status `active` | `disabled`
 * @returns {Promise<{ok: boolean, status: string, status_text: string}>} 结果
 */
export function setShareStatus(shareId, status) {
  return post(`/api/shares/${shareId}/status`, { status })
}

export default {
  listSpaces,
  spaceDetail,
  createSpace,
  changeRole,
  removeMember,
  invite,
  createShare,
  setShareStatus,
}
