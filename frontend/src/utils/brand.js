/**
 * 品牌兜底常量、导航项、占位功能文案。
 *
 * 真实值一律来自 `GET /api/bootstrap` 的 `brand`；本文件只在 bootstrap 尚未返回
 * （首屏闪烁窗口）或接口异常时兜底，**不得**用来覆盖后端下发的值。
 */

/** 品牌兜底（与 app/config.py 保持一致）。 */
export const BRAND_FALLBACK = Object.freeze({
  app_name: '知远空间',
  app_name_login: '纸间',
  app_name_admin: '纸间 · 管理后台',
  app_tagline: '文件、笔记与共享空间，一个账号全部打通。',
  icp_text: '京ICP备00000000号-1',
  version: '1.0.0',
  demo_badge: '演示数据',
  demo_mode: true,
  demo_anchor: '2026-10-18 17:00',
  upload_max_mb: 10,
  demo_password: 'zhiyuan2026',
})

/**
 * 前台侧栏 / 移动 Tab 的导航项（与 macros.html 的 NAV_ITEMS 一一对应）。
 * 移动 Tab 取前 4 项（`slice(0, 4)`）。
 */
export const NAV_ITEMS = Object.freeze([
  { key: 'space', href: '/space', icon: 'home', label: '我的空间', mob: '空间' },
  { key: 'notes', href: '/notes', icon: 'doc', label: '备忘录', mob: '笔记' },
  { key: 'drive', href: '/drive', icon: 'folder', label: '云空间', mob: '云盘' },
  { key: 'spaces', href: '/spaces', icon: 'users', label: '共享空间', mob: '共享' },
  { key: 'trash', href: '/drive/trash', icon: 'trash', label: '回收站', mob: '回收' },
])

/** 后台侧栏：运营 / 配置 两组。 */
export const ADMIN_NAV_GROUPS = Object.freeze([
  {
    key: 'ops',
    label: '运营',
    items: [
      { key: 'dashboard', href: '/admin', icon: 'pie', label: '运营总览', cap: 'admin:view' },
      { key: 'users', href: '/admin/users', icon: 'users', label: '用户与配额', cap: 'users:view' },
      { key: 'review', href: '/admin/review', icon: 'shield', label: '内容审核', cap: 'review:view' },
      { key: 'audit', href: '/admin/audit', icon: 'list', label: '审计日志', cap: 'audit:view' },
    ],
  },
  {
    key: 'config',
    label: '配置',
    items: [
      { key: 'settings', href: '/admin/settings', icon: 'settings', label: '系统设置', cap: 'settings:view' },
    ],
  },
])

/** 占位功能文案模板（`POST /api/placeholder` 埋点返回同款文案）。 */
export const PLACEHOLDER_TEMPLATE = (feature, dependency) =>
  `演示版说明：${feature || '该功能'} 需接入 ${
    dependency || '对应的外部服务'
  }，当前展示为占位逻辑。`

/**
 * 审核理由码兜底（真值由 `GET /api/review` 的 `reasons` 下发）。
 * ⚠️ 前端只在接口尚未返回时用它渲染禁用态的下拉，不作为业务数据源。
 */
export const REASON_OPTIONS_FALLBACK = Object.freeze([
  { value: 'IP.3', label: 'IP.3 · 未经授权使用他人素材' },
  { value: 'IP.1', label: 'IP.1 · 未经授权转载' },
  { value: 'IP.2', label: 'IP.2 · 冒用他人作品' },
  { value: 'ABUSE.1', label: 'ABUSE.1 · 账号滥用' },
  { value: 'ABUSE.2', label: 'ABUSE.2 · 批量垃圾内容' },
  { value: 'COMM.1', label: 'COMM.1 · 涉密内容' },
  { value: 'QUOTA.9', label: 'QUOTA.9 · 配额超限' },
  { value: 'OPS.2', label: 'OPS.2 · 外链流量异常' },
])

/** 备忘录标签兜底（真值来自 `/api/notes` 的 `counts_by_tag`）。 */
export const TAG_CHIPS_FALLBACK = Object.freeze(['全部', '工作', '读书', '生活'])
