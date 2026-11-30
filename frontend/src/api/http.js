/**
 * 统一 fetch 封装。
 *
 * 约定（docs/04-VUE-MIGRATION.md §2.1 / §10 风险 4）：
 * - `credentials: 'same-origin'`（会话 Cookie `zsid`）；
 * - 解包 `{code, data, message}`，`code !== 'OK'` 一律抛 `ApiError`；
 * - **401 → 清 auth store 并跳 `/login?next=`**（并发去重在 auth store 里做）；
 * - 响应不是 JSON（典型：302 跟随到 HTML 登录页）→ 抛 `BAD_RESPONSE`，
 *   让"登录后白屏"这类故障立刻现形，而不是静默失败；
 * - 写操作不重试（避免重复决策 / 重复上传）。
 */

/** 接口异常：携带机器码、HTTP 状态与后端附加数据。 */
export class ApiError extends Error {
  /**
   * @param {{code?: string, message?: string, status?: number, data?: unknown}} init 初始化
   */
  constructor({ code = 'INTERNAL_ERROR', message = '', status = 0, data = null } = {}) {
    super(message || code)
    this.name = 'ApiError'
    this.code = code
    this.message = message || code
    this.status = status
    this.data = data
  }
}

/** 401 跳转去重标志：并发 5 个请求同时 401 只跳一次。 */
let redirecting = false

/** 后端返回 code → 面向用户的兜底文案。 */
const CODE_MESSAGES = {
  UNAUTHORIZED: '登录已失效，请重新登录',
  FORBIDDEN: '没有操作权限',
  NOT_FOUND: '内容不存在或已被删除',
  VALIDATION_ERROR: '请检查填写内容',
  CONFLICT: '该操作已被处理，请刷新后重试',
  QUOTA_EXCEEDED: '空间配额已满，请清理后再试',
  FILE_TOO_LARGE: '文件超过单文件上限',
  RATE_LIMITED: '尝试次数过多，请稍后再试',
  SHARE_GONE: '链接已失效',
  INTERNAL_ERROR: '服务出了点问题，请稍后再试',
  BAD_RESPONSE: '服务返回了非 JSON 响应',
}

/**
 * 取 code 对应的兜底文案。
 * @param {string} code 机器码
 * @returns {string} 中文提示
 */
export function messageOf(code) {
  return CODE_MESSAGES[code] || '操作未完成，请稍后再试'
}

/**
 * 通知 auth store：会话失效。
 * 动态 import 避免 `api/http → stores/auth → api/http` 的循环依赖。
 */
async function notifyUnauthorized() {
  if (redirecting) return
  redirecting = true
  try {
    const { useAuthStore } = await import('@/stores/auth')
    await useAuthStore().handle401()
  } finally {
    redirecting = false
  }
}

/**
 * 组装 URL（支持 query 对象）。
 * @param {string} path 接口路径
 * @param {Record<string, unknown>} query 查询参数
 * @returns {string} 完整路径
 */
function withQuery(path, query) {
  if (!query) return path
  const search = new URLSearchParams()
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    search.set(key, String(value))
  })
  const text = search.toString()
  return text ? `${path}?${text}` : path
}

/**
 * 发起请求并解包。
 * @param {string} path 接口路径
 * @param {object} options 选项
 * @param {string} [options.method] HTTP 方法
 * @param {unknown} [options.body] 请求体（对象自动 JSON 序列化）
 * @param {Record<string, unknown>} [options.query] 查询参数
 * @param {AbortSignal} [options.signal] 取消信号
 * @returns {Promise<any>} `data` 字段
 */
export async function request(path, { method = 'GET', body, query, signal } = {}) {
  const init = {
    method,
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
    signal,
  }
  if (body !== undefined) {
    if (body instanceof FormData) {
      init.body = body
    } else {
      init.headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(body)
    }
  }

  let response
  try {
    response = await fetch(withQuery(path, query), init)
  } catch (error) {
    if (error && error.name === 'AbortError') throw error
    throw new ApiError({ code: 'NETWORK_ERROR', message: '网络连接失败，请检查网络后重试', status: 0 })
  }

  const text = await response.text()
  let payload = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch (error) {
      payload = null
    }
  }

  // 非 JSON：最常见的原因是某个接口 302 到了 HTML 登录页（见 §10 风险 4）
  if (payload === null || typeof payload !== 'object') {
    if (response.status === 401) {
      await notifyUnauthorized()
      throw new ApiError({ code: 'UNAUTHORIZED', message: messageOf('UNAUTHORIZED'), status: 401 })
    }
    throw new ApiError({
      code: 'BAD_RESPONSE',
      message: messageOf('BAD_RESPONSE'),
      status: response.status,
    })
  }

  const code = typeof payload.code === 'string' ? payload.code : 'INTERNAL_ERROR'
  const message = typeof payload.message === 'string' ? payload.message : ''

  if (response.status === 401 || code === 'UNAUTHORIZED') {
    await notifyUnauthorized()
    throw new ApiError({ code: 'UNAUTHORIZED', message: message || messageOf('UNAUTHORIZED'), status: 401 })
  }

  if (!response.ok || code !== 'OK') {
    throw new ApiError({
      code,
      message: message || messageOf(code),
      status: response.status,
      data: payload.data ?? null,
    })
  }

  return payload.data
}

/** GET 便捷方法。 */
export function get(path, query, options = {}) {
  return request(path, { ...options, method: 'GET', query })
}

/** POST 便捷方法。 */
export function post(path, body, options = {}) {
  return request(path, { ...options, method: 'POST', body })
}

/** PUT 便捷方法。 */
export function put(path, body, options = {}) {
  return request(path, { ...options, method: 'PUT', body })
}

/** PATCH 便捷方法（部分更新，如 `PATCH /api/me`）。 */
export function patch(path, body, options = {}) {
  return request(path, { ...options, method: 'PATCH', body })
}

/** DELETE 便捷方法。 */
export function del(path, body, options = {}) {
  return request(path, { ...options, method: 'DELETE', body })
}

/**
 * 带上传进度的 XHR（`fetch` 拿不到 progress，所以上传单独走 XHR）。
 * @param {string} path 接口路径
 * @param {FormData} formData 表单（含 file）
 * @param {(percent: number) => void} [onProgress] 进度回调（0–100）
 * @returns {Promise<any>} `data` 字段
 */
export function uploadWithProgress(path, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', path, true)
    xhr.withCredentials = true
    xhr.setRequestHeader('Accept', 'application/json')

    xhr.upload.addEventListener('progress', (event) => {
      if (!onProgress || !event.lengthComputable) return
      onProgress(Math.round((event.loaded / event.total) * 100))
    })

    xhr.addEventListener('load', () => {
      let payload = null
      try {
        payload = JSON.parse(xhr.responseText || 'null')
      } catch (error) {
        payload = null
      }
      if (!payload || typeof payload !== 'object') {
        reject(
          new ApiError({
            code: payload === null && xhr.status === 401 ? 'UNAUTHORIZED' : 'BAD_RESPONSE',
            message: messageOf('BAD_RESPONSE'),
            status: xhr.status,
          }),
        )
        return
      }
      const code = typeof payload.code === 'string' ? payload.code : 'INTERNAL_ERROR'
      if (xhr.status === 401 || code === 'UNAUTHORIZED') {
        notifyUnauthorized()
        reject(new ApiError({ code: 'UNAUTHORIZED', message: messageOf('UNAUTHORIZED'), status: 401 }))
        return
      }
      if (xhr.status < 200 || xhr.status >= 300 || code !== 'OK') {
        reject(
          new ApiError({
            code,
            message: payload.message || messageOf(code),
            status: xhr.status,
            data: payload.data ?? null,
          }),
        )
        return
      }
      resolve(payload.data)
    })

    xhr.addEventListener('error', () => {
      reject(new ApiError({ code: 'NETWORK_ERROR', message: '网络连接失败，请稍后重试', status: 0 }))
    })

    xhr.send(formData)
  })
}
