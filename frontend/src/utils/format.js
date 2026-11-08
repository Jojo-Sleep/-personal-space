/**
 * 通用小工具（**不含时间/体积格式化**）。
 *
 * 铁律（docs/04-VUE-MIGRATION.md §10 风险 5）：时间与体积一律渲染后端给的
 * `*_text` 字段。演示时钟是固定锚点，前端用 `new Date()` 算"3 分钟前"会对不上，
 * 导致 328 / 12.4 GB / 下午好 全部漂移。
 */

/**
 * 千分位数字。
 * @param {number|string|null|undefined} value 原始数字
 * @returns {string} 例如 1284 → "1,284"
 */
export function formatNumber(value) {
  const num = Number(value ?? 0)
  if (!Number.isFinite(num)) return '0'
  return num.toLocaleString('en-US')
}

/**
 * 转义 HTML（搜索高亮等场景必须先用它，再拼字符串）。
 * @param {string|null|undefined} value 原始文本
 * @returns {string} 转义后的文本
 */
export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/**
 * 把百分比夹到 0–100 的整数。
 * @param {number|string|null|undefined} value 原始百分比
 * @returns {number} 0–100 之间的整数
 */
export function clampPercent(value) {
  const num = Number(value ?? 0)
  if (!Number.isFinite(num)) return 0
  return Math.max(0, Math.min(100, Math.round(num)))
}

/**
 * 把对象拼成查询串（跳过空值）。
 * @param {Record<string, unknown>} params 查询参数
 * @returns {string} 例如 "?view=list&sort=-mtime"，无参数时返回空串
 */
export function buildQuery(params = {}) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    search.set(key, String(value))
  })
  const text = search.toString()
  return text ? `?${text}` : ''
}
