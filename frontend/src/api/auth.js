/** 会话与外壳接口（`/api/bootstrap`、`/api/auth/*`）。 */

import { get, patch, post } from './http'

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
 * 免费注册（演示版：邮箱 + 密码直接开通，不发也不校验验证码）。
 *
 * 成功后后端已写好会话 Cookie，返回体与 `login()` 同构，调用方应
 * `auth.bootstrap(true)` 刷新外壳再跳 `next`。
 * @param {{email: string, password: string, display_name?: string, next?: string}} payload 表单
 * @returns {Promise<object>} `{ok, next, user, admin, remaining, requires_captcha, lock_seconds}`
 */
export function register(payload) {
  return post('/api/auth/register', payload)
}

/**
 * 登出（幂等）。
 * @returns {Promise<{ok: boolean}>} 结果
 */
export function logout() {
  return post('/api/auth/logout', {})
}

/**
 * 个人资料（含可选头像色与"哪些字段可改"）。
 * @returns {Promise<{user: object, avatar_colors: string[]}>} 资料
 */
export function getMe() {
  return get('/api/me')
}

/**
 * 更新个人资料（字段白名单：display_name / avatar_color / theme）。
 * @param {{display_name?: string, avatar_color?: string, theme?: string}} payload 变更
 * @returns {Promise<{user: object}>} 更新后的资料
 */
export function updateMe(payload) {
  return patch('/api/me', payload)
}
