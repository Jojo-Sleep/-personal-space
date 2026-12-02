/** 后台接口（G1–G5）：KPI、用户与配额、审核队列、审计日志。 */

import { get, post } from './http'

/**
 * G1 运营总览 KPI。
 * @param {string} [window] 时间窗口（默认 7d）
 * @returns {Promise<object>} `{kpis, health, queues, risks, captured_at, window}`
 */
export function stats(window = '7d') {
  return get('/api/admin/stats', { window })
}

/**
 * G2 用户与配额列表。
 * @param {{filter?: string, q?: string, page?: number, per_page?: number}} params 参数
 * @returns {Promise<object>} `{rows, summary, chips, filter, q, page, pages, total, quota_rules, pause_text}`
 */
export function users(params = {}) {
  return get('/api/admin/users', params)
}

/**
 * G2 抽屉详情。
 * @param {number} id 用户 id
 * @returns {Promise<object>} 详情
 */
export function userDetail(id) {
  return get(`/api/admin/users/${id}/detail`)
}

/**
 * 新建前台账号（仅管理员）。
 *
 * 关闭演示种子后这是系统里唯一的建号入口。入参校验与唯一性判定都在后端：
 * 用户名重复返回 409（`USERNAME_TAKEN`），字段不合法返回 422
 * （`VALIDATION_ERROR`），前端就地展示 `error.message`。
 *
 * @param {{username: string, password: string, quota_gb?: number}} payload 新账号信息
 * @returns {Promise<object>} `{ok, user}`
 */
export function createUser(payload) {
  return post('/api/admin/users', payload)
}

/**
 * 调整配额 / 启用禁用。
 * @param {number} id 用户 id
 * @param {{quota_gb?: number, status?: string}} payload 变更
 * @returns {Promise<object>} `{ok, user}`
 */
export function updateUser(id, payload) {
  return post(`/api/admin/users/${id}`, payload)
}

/**
 * 存储管理：磁盘真实容量 + 用户/空间配额与占用。
 * @returns {Promise<object>} `{disk, summary, users, spaces}`
 */
export function storageOverview() {
  return get('/api/admin/storage')
}

/**
 * 调整共享空间配额上限。
 * @param {number} id 空间 id
 * @param {number} quotaGb 新配额（GB）
 * @returns {Promise<object>} `{ok, space}`
 */
export function setSpaceQuota(id, quotaGb) {
  return post(`/api/admin/spaces/${id}/quota`, { quota_gb: quotaGb })
}

/**
 * 踢下线（撤销全部会话）。
 * @param {number} id 用户 id
 * @returns {Promise<{ok: boolean, revoked: number}>} 结果
 */
export function kick(id) {
  return post(`/api/admin/users/${id}/kick`, {})
}

/**
 * 重置密码（固定重置为 12345678，返回该密码）。
 * @param {number} id 用户 id
 * @returns {Promise<{ok: boolean, temp_password: string}>} 结果
 */
export function resetPassword(id) {
  return post(`/api/admin/users/${id}/reset-password`, {})
}

/**
 * G3 审核队列 + 右面板。
 * @param {{queue?: string, q?: string, item?: number}} params 参数
 * @returns {Promise<object>} `{rows, chips, counts, bar, current_id, detail, queue_key, q, reasons, can_decide}`
 */
export function reviewQueue(params = {}) {
  return get('/api/review', params)
}

/**
 * 单条详情（含 position/total/reasons）。
 * @param {number} id 条目 id
 * @returns {Promise<object>} 详情
 */
export function reviewItem(id) {
  return get(`/api/review/${id}`)
}

/**
 * 单条决策。
 * @param {number} id 条目 id
 * @param {{action: string, reason_code: string, note?: string}} payload 决策
 * @returns {Promise<object>} `{ok, remaining, next_item_id, action_label}`
 */
export function decide(id, payload) {
  return post(`/api/review/${id}/decide`, payload)
}

/**
 * 批量决策。
 * @param {{ids: number[], action: string, reason_code: string}} payload 决策
 * @returns {Promise<object>} `{ok, processed, remaining}`
 */
export function decideBatch(payload) {
  return post('/api/review/batch', payload)
}

/**
 * 跳过当前条目。
 * @param {number} id 条目 id
 * @returns {Promise<object>} `{ok, next_item_id, position, total}`
 */
export function skip(id) {
  return post(`/api/review/${id}/skip`, {})
}

/**
 * G4 审计日志。
 * @param {{range?: string, queue?: string, action?: string, q?: string, system?: string, page?: number, per_page?: number}} params 参数
 * @returns {Promise<object>} `{rows, total, chain_total, ..., options, can_export, can_verify}`
 */
export function auditLogs(params = {}) {
  return get('/api/audit', params)
}

/**
 * 全链校验。
 * @returns {Promise<{ok: boolean, count: number, broken_seq: number}>} 结果
 */
export function verifyChain() {
  return post('/api/admin/audit/verify', {})
}

/**
 * 导出 CSV 的地址（用 `<a href download>` 触发，BOM 由后端写）。
 *
 * 注意路径在 `/admin/` 而不是 `/api/`：这是后端唯一保留的 CSV 流端点
 * （见后端 `app/web/media.py`），不能走 fetch —— `response.json()` 会直接炸。
 *
 * @param {object} params 与 `auditLogs` 相同的筛选
 * @returns {string} 导出 URL
 */
export function exportCsvUrl(params = {}) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    search.set(key, String(value))
  })
  const text = search.toString()
  return `/admin/audit/export.csv${text ? `?${text}` : ''}`
}
