/** 会话与外壳接口（`/api/bootstrap`、`/api/auth/*`）。 */

import { get, post } from './http'

/**
 * 外壳一次性上下文（匿名也返回 200，`authenticated:false`）。
 * @returns {Promise<object>} bootstrap 数据
 */
export function getBootstrap() {
  return get('/api/bootstrap')
}

/**
 * 登录。
 * @param {{email: string, password: string, remember?: boolean, next?: string}} payload 表单
 * @returns {Promise<object>} `{ok, next, user, admin, remaining, requires_captcha, lock_seconds}`
 */
export function login(payload) {
  return post('/api/auth/login', payload)
}

/**
 * 登出（幂等）。
 * @returns {Promise<{ok: boolean}>} 结果
 */
export function logout() {
  return post('/api/auth/logout', {})
}

export default { getBootstrap, login, logout }
