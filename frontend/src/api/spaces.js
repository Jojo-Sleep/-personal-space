/** 共享空间接口（D4/M4）+ 邀请链接（/join/:code）。 */

import { del, get, patch, post } from './http'

/**
 * 空间列表（只返回「我参与的」空间卡）。
 * @returns {Promise<object>} `{cards, quota, ownership_note}`
 */
export function listSpaces() {
  return get('/api/spaces')
}

/**
 * 空间详情。非成员返回 200 + `restricted:true`（不是 403），且不含人数/所有者。
 * @param {number} id 空间 id
 * @returns {Promise<object>} 详情
 */
export function spaceDetail(id) {
  return get(`/api/spaces/${id}`)
}

/**
 * 新建空间（创建者自动成为所有者）。
 * @param {{name: string, description?: string, quota_gb?: number}} payload 表单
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
 * 退出空间（普通成员）。所有者调用会拿到 409，需先转让或解散。
 * @param {number} spaceId 空间 id
 * @returns {Promise<{ok: boolean, space_id: number, member_count: number}>} 结果
 */
export function leaveSpace(spaceId) {
  return post(`/api/spaces/${spaceId}/leave`, {})
}

/**
 * 转让所有权并退出（仅所有者）。
 * @param {number} spaceId 空间 id
 * @param {number} toUserId 接收者
 * @returns {Promise<{ok: boolean, owner_id: number, owner_name: string, member_count: number}>} 结果
 */
export function transferSpace(spaceId, toUserId) {
  return post(`/api/spaces/${spaceId}/transfer`, { to_user_id: toUserId })
}

/**
 * 解散空间（仅所有者，不可撤销）：连带文件、链接、邀请、成员一起删除。
 * @param {number} spaceId 空间 id
 * @returns {Promise<{ok: boolean, name: string, files: number, freed_bytes: number}>} 结果
 */
export function dissolveSpace(spaceId) {
  return del(`/api/spaces/${spaceId}`)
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
 * 生成邀请链接。
 * @param {number} spaceId 空间 id
 * @param {{role?: string, expires_in_days?: number, max_uses?: number|null}} payload 参数
 * @returns {Promise<{invite: object}>} 邀请
 */
export function createInvite(spaceId, payload = {}) {
  return post(`/api/spaces/${spaceId}/invites`, payload)
}

/**
 * 该空间的邀请链接列表。
 * @param {number} spaceId 空间 id
 * @returns {Promise<{invites: object[]}>} 列表
 */
export function listInvites(spaceId) {
  return get(`/api/spaces/${spaceId}/invites`)
}

/**
 * 启用 / 停用邀请链接。
 * @param {number} inviteId 邀请 id
 * @param {string} status `active` | `disabled`
 * @returns {Promise<{ok: boolean, invite: object}>} 结果
 */
export function setInviteStatus(inviteId, status) {
  return post(`/api/invites/${inviteId}/status`, { status })
}

/**
 * 改邀请码（角色 / 有效期 / 可加入人数）。
 *
 * **只发真的改过的字段**：省略的字段后端一律不动，所以"什么都不改直接保存"
 * 就是一次幂等的 PATCH。`expires_in_days` 的单位是**天**，`0` = 永久；
 * `max_uses` 为 `null` 表示不限次数。改次数不会把已用次数清零。
 * @param {number} inviteId 邀请 id
 * @param {{role?: string, expires_in_days?: number, max_uses?: number|null}} payload 变更字段
 * @returns {Promise<{ok: boolean, invite: object}>} 与 `invitesvc.payload` 同构的全字段
 */
export function updateInvite(inviteId, payload) {
  return patch(`/api/invites/${inviteId}`, payload)
}

/**
 * 删除邀请码（立即失效；已用它加入的成员不受影响）。
 * @param {number} inviteId 邀请 id
 * @returns {Promise<{ok: boolean, id: number}>} 结果
 */
export function deleteInvite(inviteId) {
  return del(`/api/invites/${inviteId}`)
}

/**
 * 删除分享链接（立即失效；已经打开过的人不受影响）。
 * @param {number} shareId 链接 id
 * @returns {Promise<{ok: boolean, id: number}>} 结果
 */
export function deleteShare(shareId) {
  return del(`/api/shares/${shareId}`)
}

/**
 * 邀请落地页数据（免登录）。
 * @param {string} code 邀请码
 * @returns {Promise<object>} `{space, inviter, role, state, can_join, already_member, authenticated}`
 */
export function joinPreview(code) {
  return get(`/api/join/${code}`)
}

/**
 * 接受邀请（需登录，幂等）。
 * @param {string} code 邀请码
 * @returns {Promise<{space_id: number, joined: boolean, role: string, role_label: string}>} 结果
 */
export function joinAccept(code) {
  return post(`/api/join/${code}`, {})
}

/**
 * 创建分享链接（空间或节点，需 RESHARE 权限）。
 * @param {{space_id?: number, node_id?: number, title?: string, mode?: string, expires_in?: number, need_code?: boolean, access_code?: string}} payload 参数
 * @returns {Promise<{share: object}>} 链接（含自动生成的 `access_code`）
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

/**
 * 改分享设置（标题 / 权限 / 有效期 / 提取码）。
 *
 * **只发真的改过的字段**：省略的字段后端一律不动，所以"什么都不改直接保存"
 * 就是一次幂等的 PATCH。`expires_in` 的单位是**天**，`0` = 改为不限期；
 * `regenerate_code` 为 `true` 时后端换一个 4 位新码（旧码立刻失效）。
 * 后端同时接受 `reset_code` 作为等价别名。
 * @param {number} shareId 链接 id
 * @param {{title?: string, mode?: string, expires_in?: number, need_code?: boolean, regenerate_code?: boolean}} payload 变更字段
 * @returns {Promise<{share: object}>} 与 `_link_payload` 同构的全字段（含 `access_code`）
 */
export function updateShare(shareId, payload) {
  return patch(`/api/shares/${shareId}`, payload)
}
