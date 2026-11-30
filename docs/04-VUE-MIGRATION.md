# 04 · Vue 3 SPA 迁移设计（增量改造）

> ⚠️ **2026-11-08 后续变更**：本文描述的终点（"FastAPI 纯 JSON API + 静态托管 + SPA fallback"）
> 已被**前后端彻底分离**取代 —— 后端不再挂载 `/static`、不再有 `spa_fallback`，
> 设计系统 CSS 与 favicon 搬到 `frontend/public/`，产物落在 `frontend/dist/`，
> 由任意静态服务器直接托管（本仓库不附带容器或 nginx 配置）。文档保留作为迁移过程的记录，
> **现状以 README 为准**。

> 版本：v1.0 · 作者：架构师 高见远
> 基线：`c1da9a3`（SSR + 原生 JS 版本，Vue 改造前）
> 范围：把 17 条页面路由从 **Jinja SSR + 7 个原生 JS 岛屿** 改造为 **Vite + Vue 3 + Vue Router + Pinia SPA**，FastAPI 退化为纯 JSON API + 静态托管；被替代的模板 / 脚本 / 页面路由**全量删除**。
> 不动：`app/services/`、`app/models/`、`app/db/`、`app/security.py` 的业务与安全语义，以及 `app/static/css/{tokens,app,admin}.css` 全部 5,813 行样式。

---

## 1. 改造总览与边界

**一句话**：后端把「渲染好的 HTML」换成「`{code,data,message}` 的 JSON + 一个 `dist/index.html`」，前端把「Jinja 模板 + 岛屿脚本」换成「Vue 单文件组件 + Vue Router 路由 + Pinia 状态」，业务查询、权限判定、审计哈希链、配额记账、演示时钟**一行不改**。

| 关注点 | 改造前 | 改造后 |
|---|---|---|
| 页面渲染 | Jinja SSR（16 个模板、2,198 行） | Vue 3 SFC（15 个视图组件） |
| 首屏 | 服务端直出，FCP 即有内容 | `index.html` 先显示**内联 loading 骨架**（纯内联 CSS，无外链），`main.js` 挂载后由 `App.vue` 替换；挂载完成钩子置 `window.__APP_READY__ = true` 供测试等待 |
| 数据获取 | 模板上下文（`ctx()` 注入） | `fetch('/api/*')` → `{code, data, message}` |
| 页面级聚合 | `web/<page>.py` 里调 `services/*` 拼上下文 | 新增页面级聚合端点（`/api/dashboard`、`/api/spaces/{id}`、`/api/admin/users` …），**仍在 `app/api/` 里调同一批 service** |
| 设计系统 CSS | `/static/css/*.css` 由 `<link>` 引入 | **完全复用，不改一行**：`frontend/index.html` 里继续用绝对路径 `<link href="/static/css/tokens.css">`；Vite 只打包 SPA 自己的 `src/styles/spa.css` |
| 认证 | Cookie `zsid` + 未登录 **302 → `/login?next=`** | Cookie `zsid` + 未登录 **401 JSON**（`code=UNAUTHORIZED`）+ 前端路由守卫跳 `/login?next=` |
| 后台鉴权 | `current_admin()` 非管理员 **302 → `/space`** | 403 JSON（`code=FORBIDDEN`）+ `bootstrap.admin === null` 时前端守卫跳 `/space` |
| 错误页 | `errors/error.html`（403/404/500 三套文案） | 非 `/api` 的未知路径交给 SPA fallback → 前端 `NotFoundView`；`/api/*` 404/403/500 一律 JSON |
| 公开分享页 `/s/{code}` | SSR 四态同模板（免登录） | **改为 Vue 页面**（决策与理由见 §6.3），数据走 `/api/share/{code}` |
| 构建 | 无（`pyproject.toml` 明确"无前端构建"） | `cd frontend && npm run build` → `app/static/dist/`（JS/CSS 带 hash） |
| 开发方式 | `uvicorn` 单进程 | 默认：`npm run watch`（`vite build --watch` 产物直落 dist）+ `uvicorn`，单源 `127.0.0.1:8000`，零代理问题；可选：`npm run dev`（5173 + proxy，见 §6.5） |
| 测试基线 | 133 条，大量断言 HTML 文本 | 拆成「API 契约 / 构建冒烟 / 浏览器排版 / 与前端无关的服务层」四类（见 §9） |

**边界（明确不做）**

- 不改 `services/*` 的签名与返回类型（`DirView`、`QuotaView`、`Dashboard`、`AdminDashboard`、`ReviewRow`、`AuditRow`、`UserRow`、`ShareView` 原样复用，只在 `api/` 层做 `dataclass → dict`）。
- 不引入 UI 组件库（MUI/Element 等）。样式已经由 `app.css` 445 个组件类提供，引入组件库等于重写视觉，会直接摧毁 AC-11/AC-12。
- 不改数据库、不改 seed、不改 `DEMO_NOW`。
- 不新增 npm 依赖（`vue` / `vue-router` / `pinia` / `vite` / `@vitejs/plugin-vue` 已装好；不加 axios、不加 vitest、不加 Playwright）。

---

## 2. API 契约（最关键）

### 2.1 统一响应与错误码

所有 `/api/*` 返回 `{"code": "...", "data": ..., "message": "..."}`；`code === "OK"` 表示成功。**HTTP 状态码与 `code` 一一映射**，前端只按 `code` 分支、按状态码做拦截：

| code | HTTP | 触发场景 | 前端处理 |
|---|---|---|---|
| `OK` | 200 | 成功 | 取 `data` |
| `UNAUTHORIZED` | 401 | 无 Cookie / 会话撤销 / 过期 | 清 auth store → `router.replace('/login?next=' + 当前路径)` |
| `FORBIDDEN` | 403 | 已登录但权限不足；只读审计员写；**跨源写请求被中间件拒绝** | toast `message`，不跳转 |
| `NOT_FOUND` | 404 | 资源不存在或不可见（沿用"不泄露存在性"约定） | toast + 留在当前页 |
| `VALIDATION_ERROR` | 422 | 入参缺失/非法 | 表单字段级提示 |
| `CONFLICT` | 409 | 状态冲突（重复决策、已还原） | toast + 刷新当前视图 |
| `QUOTA_EXCEEDED` | 409 | 配额已满 | toast + 高亮配额条 |
| `FILE_TOO_LARGE` | 413 | 单文件 > `UPLOAD_MAX_MB` | toast 明确上限 |
| `RATE_LIMITED` | 429 | 登录锁定 / 提取码试错过多 | 按钮置灰 `lock_seconds` |
| `SHARE_GONE` | 410 | 分享次数用尽 | 渲染 `invalid` 态 |
| `INTERNAL_ERROR` | 500 | 未预期异常（**不返回 traceback**） | toast 通用文案 |

**唯一的例外**：`POST /api/auth/login` 密码错误时返回 **HTTP 200 + `{ok:false, remaining, requires_captcha}`**，不用 401 —— 否则前端 401 拦截器会把"密码错"误判成"会话失效"，把用户从一个还没登录的页面再踢一次。

### 2.2 统一参数命名

| 参数 | 语义 | 取值 / 默认 |
|---|---|---|
| `q` | 关键词 | `""` |
| `page` | 页码（1 起） | `1` |
| `per_page` | 每页条数 | 后台列表 `20`，审计 `200`（沿用现有 `limit=200`），上限 `200` |
| `sort` | 排序 | `-mtime`（默认，新→旧）/ `mtime` / `name` / `-name` / `-size` / `size` / `ctime`；`-` 前缀 = 降序 |
| `view` | 视图模式 | `list` / `grid` |
| `filter` | 状态筛选（G2） | `all` / `user` / `disabled` / `admin` |
| `tag` | 标签筛选（D3） | 标签名或 `""` |
| `queue` | 队列筛选（G3/G4） | `all` / `ip` / `report` / `machine` / `appeal` |
| `range` | 时间范围（G4） | `24h` / `7d` / `30d` |
| `action` | 动作筛选（G4） | `all` 或 `AUDIT_ACTIONS` 中的键 |
| `system` | 是否含系统事件（G4） | `1`（默认）/ `0` |
| `folder` | 目录 id（D2） | 缺省 = 根 |
| `space` | 空间 id（D2） | 缺省 = 个人空间 |
| `panel` | 详情抽屉节点 id（D2） | 缺省 = 不打开 |
| `note` | 当前笔记 id（D3） | 缺省 = `active_default_id` |
| `item` | 当前审核条目 id（G3） | 缺省 = 队列第一条 |

**分页返回体**统一为 `{"items": [...], "total": n, "page": p, "per_page": m, "pages": ceil(n/m)}`。

### 2.3 逐页接口盘点

图例：**复用** = 现有端点原样可用；**扩展** = 现有端点加字段/加参数（不破坏既有调用方，但改造后调用方只剩 SPA）；**新增** = 必须新写。

#### P0 · 会话与外壳（所有页面共用）

| 方法 | 路径 | 入参 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|---|
| GET | `/api/bootstrap` | — | 见下 | 公开（匿名也 200） | **新增** |
| POST | `/api/auth/login` | `{email, password, remember?, next?}` | `{ok, next, user, admin, remaining, requires_captcha, lock_seconds}` | 公开 | **新增** |
| POST | `/api/auth/logout` | — | `{ok:true}` | 登录（无会话也返回 200，幂等） | **新增** |

`GET /api/bootstrap` 的 `data`（**一次调用喂饱整个外壳**，避免每页 4 个请求）：

```
{
  authenticated: bool,
  user: {id, display_name, email, avatar_color, theme} | null,
  admin: {role, role_label, caps:[string], can_write, can_settings, can_export,
          nav_review_count, pending_mail} | null,
  theme: "light" | "dark",
  brand: {app_name, app_name_login, app_name_admin, app_tagline, icp_text,
          version, demo_badge, demo_anchor, upload_max_mb, demo_password},
  nav: {spaces:[{id, name}], quota:{occupied, used, capacity, percent, level,
        used_text, capacity_text, trash_text, summary}}
}
```

> `theme` 的优先级仍是 `Cookie → user.theme → light`，**直接复用 `deps.resolve_theme(request, user)`**（它不是 SSR 专用，签名只依赖 Request/User，保留即可），不新增规则。
> `nav.quota` 恒为**个人空间**配额（侧栏"存储空间"），空间页的配额在各自端点里单独给。

#### L1/L2 · 登录页 `/login`

只要 `bootstrap` + `login`。页面文案（`app_name_login="纸间"`、`app_tagline`、`demo_password`、`icp_text`）来自 `brand`；`demo_password` 由 `bootstrap.brand` 附带（演示版专用，值取 `db/seed_content.DEMO_PASSWORD`）。

#### D1/M1 · `/space`

| 方法 | 路径 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|
| GET | `/api/dashboard` | 见下 | 登录 | **新增** |

```
{
  greeting, display_name, date_line,
  stats: [{key,label,value,suffix,icon,href} × 4],
  recent_files: [{id,name,is_dir,icon,size_text,time_text,status_label,shared,href}],
  todos: [{id,title,done}], todo_done, todo_total,
  recent_notes: [{id,title,excerpt,tags,time_text}],
  activities: [{actor,text,time_text,icon}],
  quota: {...同上},
  spaces: [{id,name,member_count}],
  file_total
}
```

来源：`services.stats.overview(db, user)` 全字段序列化（`Dashboard`/`StatCard`/`RecentItem`/`NoteItem`/`ActivityItem` 一一对应），**不在前端做任何时间/体积格式化**（见 §10 风险 5）。

#### D2/M2 · `/drive` 与 `/drive/trash`

| 方法 | 路径 | 入参 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|---|
| GET | `/api/files` | `owner_type, owner_id, folder, view, sort, q, type, **space**, **trash**` | `{items[], breadcrumb[], total, quota, **masks**, **root**, **spaces**, **sort_options**, **view**}` | node:VIEW | **扩展** |
| GET | `/api/files/{id}` | — | 抽屉全字段（已有 `shared_label/image_w/image_h/breadcrumb`），**+`thumb_url`** | node:VIEW | 扩展 |
| POST | `/api/files/upload` | multipart `file, owner_type, owner_id, parent_id` | `{node_id, name, size, size_text, quota}` | node:UPLOAD | 复用 |
| POST | `/api/folders` | `{owner_type, owner_id, parent_id, name}` | `{node_id, name}` | node:UPLOAD | 复用 |
| POST | `/api/files/{id}` | `{action:"rename"\|"move", name?, parent_id?}` | `{ok:true}` | node:EDIT | 复用 |
| DELETE | `/api/files/{id}` | — | `{ok:true, node_id, quota}` | node:DELETE | 复用 |
| POST | `/api/files/{id}/restore` | — | `{ok:true, quota}` | node:DELETE | 复用 |
| DELETE | `/api/files/{id}/purge` | — | `{ok:true, freed_bytes, quota}` | node:DELETE | 复用 |
| POST | `/api/files/trash/empty` | `{owner_type, owner_id}` | `{ok:true, freed_bytes, quota}` | node:DELETE | 复用 |
| GET | `/api/files/{id}/download` | — | 二进制流 | node:DOWNLOAD | 复用 |
| GET | `/thumb/{id}` | — | image/* | `require_readable_node` | 复用（**路径不变**，从 `web/drive.py` 搬到 `app/routes/media.py`） |

`masks` 是本页唯一新增的**语义字段**，把 `web/drive.py` 里的权限位掩码搬到 API：

```
masks: {can_upload, can_edit, can_delete, can_share}   // bool，由 permission.space_mask 计算，个人空间恒为 true（除回收站）
root:  {label, href, space_id, owner_type, owner_id}
```

`trash=1` 时：`items` 来自 `filesvc.dir_view(..., trash=True)`，`masks` 只保留 `can_delete`，并额外给 `trash_banner`（"回收站内文件仍占用配额 {size}，清空后释放"）与 `trash_count`。

#### D3/M3 · `/notes`

| 方法 | 路径 | 入参 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|---|
| GET | `/api/notes` | `tag, q, page` | `{items[], counts_by_tag, tag, q, page, **active_default_id**}` | owner | 扩展 |
| GET | `/api/notes/{id}` | — | `{id,title,content_md,html,tags,word_count,meta_line,updated_at}` | owner | 复用 |
| POST | `/api/notes` | `{title?, notebook_id?}` | `{id,title}` | owner | 复用 |
| PUT | `/api/notes/{id}` | `{title?, content_md?}` | `{saved_at, word_count, excerpt, title, meta_line, **html**}` | owner | **扩展** |
| DELETE | `/api/notes/{id}` | — | `{ok:true}` | owner | 复用 |

- `active_default_id`：把 `web/notes.py` 的"无 `?note=` 时默认打开种子主角笔记 id=1，不存在则回落到最近编辑"这条演示规则显式化。前端逻辑：`note ?? active_default_id ?? items[0]?.id`。
- `PUT` 必须回 `html`：否则自动保存后右侧阅读区不刷新（现在岛屿是靠重新请求详情实现的，SPA 里改成"响应即最新渲染"，省一次往返）。
- 渲染安全性：`services.note.render_markdown` 使用 `MarkdownIt("commonmark", {"html": False})`，前端 `v-html` 安全；**禁止**在 SPA 里引入 `v-html` 之外的用户 HTML 注入（如搜索高亮必须用 `escapeHtml` 后拼接）。

#### D4/M4 · `/spaces` 与 `/spaces/:id`

| 方法 | 路径 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|
| GET | `/api/spaces` | `{cards:[{space:{id,name,description}, owner_name, quota, member_count, can_manage, can_reshare, is_member}], quota, ownership_note}` | 登录 | **新增** |
| GET | `/api/spaces/{id}` | `{space, card, restricted, members[], avatars[], avatar_extra, links[], ownership_note, role_options[], crumbs[]}` | 成员（非成员 → `restricted:true` + 空 members/links，**不 403**） | **新增** |
| POST | `/api/spaces` | `{space_id, name}` | 登录 | 复用 |
| POST | `/api/spaces/{id}/members/{uid}` | `{ok, badge:{role,label}}` | MANAGE_MEMBERS | 复用 |
| DELETE | `/api/spaces/{id}/members/{uid}` | `{ok, member_count}` | MANAGE_MEMBERS | 复用 |
| POST | `/api/spaces/{id}/invite` | `{invite_url, message}` | MANAGE_MEMBERS | 复用 |
| POST | `/api/shares` | `{share:{id,code,url,mode,need_code,expires_at,expiry_text,status,status_text}}` | RESHARE | 复用 |
| POST | `/api/shares/{id}/status` | `{ok, status, status_text}` | RESHARE | 复用 |

**非成员返回 200 + `restricted:true`（不是 404/403）**：SSR 版本就是这么做的（只给空间卡 + 归属说明），改成 API 时保持，否则 SPA 无法区分"空间不存在"与"你还不是成员"（前者 404，后者 200+restricted）。

`members[]` 字段：`{user_id, display_name, email, avatar_color, role, role_label, joined_text, is_owner}`（由 `permission.list_members` 的 `MemberInfo` 序列化）。

#### G1 · `/admin`

| 方法 | 路径 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|
| GET | `/api/admin/stats` | `{kpis[], health:{chart[], processed_today, ...}, queues[], risks[], captured_at, window}` | `admin:view` | 复用 |

`health.chart` 已在 `stats.admin_dashboard` 的 `health` dict 内，**不需要新增字段**（G1 柱状图直接读 `health.chart`）。

#### G2 · `/admin/users`

| 方法 | 路径 | 入参 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|---|
| GET | `/api/admin/users` | `filter, q, page, per_page` | `{rows[], summary, filter, q, page, per_page, pages, total, quota_rules, pause_text}` | `users:view` | **新增** |
| GET | `/api/admin/users/{id}/detail` | — | 抽屉（已有） | `users:view` | 复用 |
| POST | `/api/admin/users/{id}` | `{quota_gb?}` 或 `{status?}` | `{ok, user:{...}}` | `users:write` | 复用 |
| POST | `/api/admin/users/{id}/kick` | — | `{ok, revoked}` | `users:write` | 复用 |
| POST | `/api/admin/users/{id}/reset-password` | — | `{ok, temp_password}` | `users:write` | 复用 |

`rows[]` 字段：`{id, display_name, email, group_label, status_label, quota:{used_text,capacity_text,percent,level,summary}, pct, level, last_login_text, paused, disabled}`（`admin.UserRow` 序列化）。`quota_rules` 来自 `db/seed_content.QUOTA_RULES`（G2 底部规则卡）。

#### G3/G5 · `/admin/review` 与 `/admin/review/:id`

| 方法 | 路径 | 入参 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|---|
| GET | `/api/review` | `queue, q, item` | `{rows[], chips[], counts, bar, current_id, detail, queue_key, q, reasons[], can_decide}` | `review:view` | **新增** |
| GET | `/api/review/{id}` | — | 现有详情字段 + **`position`, `total`, `reasons[]`** | `review:view` | 扩展 |
| POST | `/api/review/{id}/decide` | `{action, reason_code, note?}` | `{ok, remaining, next_item_id, action_label}` | `review:decide` | 复用 |
| POST | `/api/review/batch` | `{ids[], action, reason_code}` | `{ok, processed, remaining}` | `review:decide` | 复用 |
| POST | `/api/review/{id}/skip` | — | `{ok, next_item_id, position, total}` | `review:decide` | 复用 |

`rows[]`：`{id, file_name, queue, queue_label, uploader, owner_label, signals[], wait_text, wait_minutes, urgent, risk_score, risk_text}`（`review.ReviewRow`）。
`chips[]`：`[{key,label,count,active}]`；`reasons[]`：`review.py` 的 `REASON_OPTIONS` 常量搬到 `app/api/admin.py` 后由接口下发（**前端不硬编码 8 条理由码**，否则与后端 `REASON_LABELS` 双份维护）。

#### G4 · `/admin/audit`

| 方法 | 路径 | 入参 | 返回 `data` | 权限 | 状态 |
|---|---|---|---|---|---|
| GET | `/api/audit` | `range, queue, action, q, system, page, per_page` | `{rows[], total, chain_total, tail_seq, tail_hash, tail_hash_short, snapshot_at, retention_note, sample_note, options:{time_ranges, queue_groups, actions}, can_export, can_verify}` | `audit:view` | **新增** |
| POST | `/api/admin/audit/verify` | — | `{ok, count, broken_seq}` | `audit:verify` | 复用 |
| GET | `/api/audit/export.csv` | 同 `/api/audit` 筛选 | CSV 流（`Content-Disposition: attachment`） | `audit:export` | 复用（**删掉 JSON 变体**，见 §7） |

`rows[]`：`audit.AuditRow` 全字段（`seq,time_text,date_text,actor_name,actor_role_label,is_system,action,action_label,target_type,target_label,status_before,status_after,reason_code,reason_label,before_json,after_json,prev_hash,hash_short`）。

#### T1 · `/tokens`

**无接口**。色板 10 条、字号 6 档、圆角 4 档、间距 7 档、断点 3 档是**设计系统文档数据**，从 `web/public.py` 的 `TOKEN_COLORS/TYPE_SCALE/RADII/SPACES/BREAKPOINTS` 常量原样搬到 `frontend/src/views/TokensView.vue` 的 `<script setup>` 里（纯静态，不需要后端参与）。品牌名与 ICP 来自 `bootstrap.brand`。

#### 公开分享页 `/s/:code`

| 方法 | 路径 | 入参 | 返回 `data` | 状态 |
|---|---|---|---|---|
| GET | `/api/share/{code}` | — | `{state, link, share_url, items[], can_download, attempts_left, blocked, upload_max_mb}` | **新增** |
| POST | `/api/share/{code}/verify` | `{access_code}` | `{ok, remaining, blocked}` + `Set-Cookie zs_share_{code}` | **新增** |
| POST | `/api/share/{code}/upload` | multipart `file` | `{ok, filename}` | **新增** |
| GET | `/api/share/{code}/download/{node_id}` | — | 二进制流 | **新增（搬运）** |

`state` ∈ `invalid | gate | browse | deliver | done`：

- `invalid` → **HTTP 200 + `state:"invalid"`**（不是 404）。理由：链接失效是**页面的一种正常状态**，返回 404 会让前端把"链接过期"和"接口挂了"混为一谈，也会让浏览器直接展示错误。安全语义不变：三种失效原因（不存在/停用/过期）对外文案统一为"链接不存在或已失效"。
- `gate` → `{link:{title, mode, need_code}, attempts_left, blocked}`。
- `browse` → `{link:{title,code,access_count,expiry_text}, items:[{id,name,icon,size_text,is_dir}], can_download}`。
- `deliver` → `{link:{title,mode}, upload_max_mb}`；上传成功后前端切 `done`。

> **旧的 `/s/{code}/download/{id}` 与 `/s/{code}/upload` 全路径废弃**，统一收到 `/api/share/` 下。这样 `verify_write_origin` 里对 `/s/*` 的豁免分支可以整段删除（`/s/` 不再承载任何后端路由），见 §6.4。

### 2.4 新增 / 扩展汇总

| 类别 | 数量 | 清单 |
|---|---|---|
| **新增端点** | **12** | `/api/bootstrap`、`/api/auth/login`、`/api/auth/logout`、`/api/dashboard`、`/api/spaces`、`/api/spaces/{id}`、`/api/admin/users`、`/api/review`、`/api/audit`、`/api/share/{code}`、`/api/share/{code}/verify`、`/api/share/{code}/upload` |
| **搬运（路径变更）** | 1 | `/s/{code}/download/{id}` → `/api/share/{code}/download/{id}` |
| **扩展字段** | 5 | `/api/files`（+`trash/space/masks/root/spaces/sort_options`）、`/api/files/{id}`（+`thumb_url`）、`/api/notes`（+`active_default_id`）、`PUT /api/notes/{id}`（+`html`）、`/api/review/{id}`（+`position/total/reasons`） |
| **原样复用** | **20** | 现有 38 个 `/api/*` 中的其余 20 个：搜索/主题/占位/待办 5、文件写操作 8、笔记 3、空间成员与分享写 4（其中 `/api/spaces` 新建、`/api/shares` 已计入写操作） |
| **删除端点** | 1 + 3 | `/api/admin/audit/export.csv`（返回 JSON 的重复实现，只留流式的 `/api/audit/export.csv`）；外加 `/s/*` 下 3 条后端写/读路由（`POST /s/{code}`、`POST /s/{code}/upload`、`GET /s/{code}/download/{id}`），全部收进 `/api/share/*` |

**为什么是 12 条而不是更多**：页面里 80% 的数据本来就有端点（文件、笔记、空间成员、审核决策、审计导出都是现成的），缺口只有三类——① 会话/外壳一次性上下文（3 条）；② 只有 SSR 才有的"页面级聚合"（4 条：dashboard、spaces 列表、spaces 详情、admin users 列表）；③ 队列/日志列表（2 条：review 队列、audit 列表）与分享页（3 条）。

---

## 3. Vue Router 路由表

```mermaid
graph TD
  R["/"] -->|"守卫: 已登录"| SP["/space"]
  R -->|"守卫: 管理员"| AD["/admin"]
  R -->|"未登录"| LG["/login"]
  LOGIN["/login · LoginView · BlankLayout"] -.->|"已登录访问"| SP
  subgraph APP["AppShell · 240 侧栏 + 顶栏 + 移动 Tab"]
    SP2["/space · D1/M1 · SpaceView"]
    DR["/drive · D2/M2 · DriveView"]
    TR["/drive/trash · DriveView·mode=trash"]
    NT["/notes · D3/M3 · NotesView"]
    SPS["/spaces · D4 列表 · SpacesView"]
    SPD["/spaces/:id · D4/M4 · SpaceDetailView"]
  end
  subgraph ADMIN["AdminShell · 220 墨黑侧栏"]
    G1["/admin · G1 · AdminDashboardView"]
    G2["/admin/users · G2 · AdminUsersView"]
    G3["/admin/review · G3 · AdminReviewView"]
    G5["/admin/review/:id · G5 · AdminReviewItemView"]
    G4["/admin/audit · G4 · AdminAuditView"]
    GS["/admin/settings · 系统设置 · AdminSettingsView"]
  end
  subgraph PUBLIC["PublicLayout / BlankLayout · 无侧栏"]
    SH["/s/:code · 公开分享 · ShareView"]
    TK["/tokens · T1 · TokensView"]
    NF["/:pathMatch(.*)* · NotFoundView"]
  end
```

| # | path | name | 组件 | layout | meta | 守卫 |
|---|---|---|---|---|---|---|
| 0 | `/` | `root` | —（redirect） | — | — | ✅ 已登录 → `admin ? /admin : /space`；未登录 → `/login` |
| 1 | `/login` | `login` | `LoginView` | `BlankLayout` | `{ public: true }` | ✅ 已登录 → 跳回 `next` 或首页；带 `?logout=1` 显示"已安全退出" |
| 2 | `/space` | `space` | `SpaceView` | `AppShell` | `{ requiresAuth: true, nav: 'space', title: '我的空间' }` | ✅ |
| 3 | `/drive` | `drive` | `DriveView` | `AppShell` | `{ requiresAuth: true, nav: 'drive' }` | ✅ |
| 4 | `/drive/trash` | `drive-trash` | `DriveView`（`props: {mode:'trash'}`） | `AppShell` | `{ requiresAuth: true, nav: 'trash' }` | ✅ |
| 5 | `/notes` | `notes` | `NotesView` | `AppShell` | `{ requiresAuth: true, nav: 'notes' }` | ✅ |
| 6 | `/spaces` | `spaces` | `SpacesView` | `AppShell` | `{ requiresAuth: true, nav: 'spaces' }` | ✅ |
| 7 | `/spaces/:id(\\d+)` | `space-detail` | `SpaceDetailView` | `AppShell` | `{ requiresAuth: true, nav: 'spaces' }` | ✅ |
| 8 | `/s/:code` | `share` | `ShareView` | `PublicLayout` | `{ public: true, bare: true }` | ❌ 免登录（**独立 layout，无侧栏/无顶栏**） |
| 9 | `/admin` | `admin` | `AdminDashboardView` | `AdminShell` | `{ requiresAuth: true, requiresAdmin: true, cap: 'admin:view', nav: 'dashboard' }` | ✅ |
| 10 | `/admin/users` | `admin-users` | `AdminUsersView` | `AdminShell` | `{ requiresAdmin: true, cap: 'users:view', nav: 'users' }` | ✅ |
| 11 | `/admin/review` | `admin-review` | `AdminReviewView` | `AdminShell` | `{ requiresAdmin: true, cap: 'review:view', nav: 'review' }` | ✅ |
| 12 | `/admin/review/:id(\\d+)` | `admin-review-item` | `AdminReviewItemView` | `AdminShell` | `{ requiresAdmin: true, cap: 'review:view', nav: 'review', mobileFocus: true }` | ✅ |
| 13 | `/admin/audit` | `admin-audit` | `AdminAuditView` | `AdminShell` | `{ requiresAdmin: true, cap: 'audit:view', nav: 'audit' }` | ✅ |
| 14 | `/admin/settings` | `admin-settings` | `AdminSettingsView` | `AdminShell` | `{ requiresAdmin: true, cap: 'settings:view', nav: 'settings' }` | ✅ |
| 15 | `/tokens` | `tokens` | `TokensView` | `BlankLayout` | `{ public: true, title: '设计令牌' }` | ❌ |
| 16 | `/:pathMatch(.*)*` | `not-found` | `NotFoundView` | `BlankLayout` | `{ public: true }` | ❌ |

**关键说明**

- **16 条路径 + 1 条 catch-all**。原 17 条里的 `POST /logout` 不再是路由，变成 `auth.logout()` action（`POST /api/auth/logout` 后 `router.replace('/login?logout=1')`）。`/` 也不再是后端 302，而是前端 redirect —— 因为它现在返回的是 `index.html`（SPA fallback）。
- **`/s/:code` 用 `PublicLayout`（独立、无侧栏、无顶栏）**：分享页是"外部访客的一张卡片"，绝不能出现内部导航、空间切换器、配额条。`PublicLayout` 只有品牌头 + `<router-view>` + ICP 页脚，正好对应 `share-shell` 的 DOM 结构（这三个类名 `.share-shell/.share-top/.share-bottom` 在 `app.css` 里已有样式）。
- **后台页用 `AdminShell`**（`.admin-shell` + `.admin-sidebar` + `.admin-nav-item`），与前台 `AppShell`（`.sidebar/.topbar/.tabbar`）**是两套独立壳**。`admin.css` 全部作用域在 `.admin-shell` 下，所以 `AdminShell` 的根元素必须带 `admin-shell` 类，否则 1,354 行后台样式全部失效。
- `meta.cap` 是**客户端体验优化**，不是安全边界：每个后台视图仍会收到后端 403，UI 只是提前隐藏按钮（PRD 要求的"UI 隐藏 + API 403 双保险"）。
- `history: createWebHistory('/')` —— **固定 `'/'`，不要用 `import.meta.env.BASE_URL`**（见 §10 风险 2）。
- `scrollBehavior` 返回 `{top: 0}`；从 `/drive?panel=x` 关闭抽屉时用 `router.replace` 去掉 `panel` 参数，避免污染历史。

---

## 4. 组件树与文件清单

### 4.1 组件树

```mermaid
graph TD
  APP["App.vue"] --> TOAST["ToastHost"]
  APP --> PH["PlaceholderLayer 演示版说明层"]
  APP --> CFM["ConfirmDialog 全局确认"]
  APP --> RV["router-view"]
  RV --> BL["BlankLayout"]
  RV --> PL["PublicLayout"]
  BL --> LOGIN["LoginView"]
  BL --> TOKENS["TokensView"]
  BL --> NF["NotFoundView"]
  PL --> SHARE["ShareView"]
  RV --> SHELL["AppShell"]
  RV --> ASHELL["AdminShell"]
  SHELL --> SB["侧栏: Avatar/ProgressBar/Chip + 空间切换 DropdownMenu"]
  SHELL --> TB["顶栏: Breadcrumbs/SearchBox/主题切换/Avatar 菜单"]
  SHELL --> TAB["移动 Tab（<640px）"]
  SHELL --> PAGES["SpaceView · DriveView · NotesView · SpacesView · SpaceDetailView"]
  PAGES --> C1["StatCard(inline) / FileRow / DataTable / Drawer / Modal / EmptyState / SkeletonBlock / Pagination"]
  PAGES --> C2["MemberTable / ShareLinkCard / Chip / Badge"]
  ASHELL --> NAV["admin 侧栏（运营/配置 两组 + 待审徽章）"]
  ASHELL --> APAGES["AdminDashboardView · AdminUsersView · AdminReviewView · AdminReviewItemView · AdminAuditView · AdminSettingsView"]
  APAGES --> C3["DataTable / Drawer / Modal / Badge / ProgressBar / Pagination / EmptyState"]
  TOAST --> ICON["Icon.vue（43 个 SVG，唯一图标入口）"]
  PAGES --> ICON
  APAGES --> ICON
```

### 4.2 文件清单（60 个）

> 约定：`src/api/*` 只做 URL + 参数拼装与类型注释，**不含业务判断**；`src/views/*` 负责取数与交互；`src/components/*` 不自己发请求（除 `SearchBox`）。

**工程骨架（4）**

| 文件 | 职责 |
|---|---|
| `frontend/index.html` | Vite 入口。`<head>` 里三个绝对路径 `<link>`（tokens/app/admin）+ 内联主题/视口脚本 + **内联首屏 loading**（`<div id="boot">`，纯内联 CSS 的居中品牌字 + 三点脉冲）；`<div id="app">`；`<noscript>` 提示（分享页/令牌页在无 JS 环境下的兜底文案） |
| `frontend/vite.config.js` | `base`（build 时 `/static/dist/`）、`build.outDir='../app/static/dist'`、`emptyOutDir:true`、`assetsDir:'assets'`、`server.proxy`（见 §6.5） |
| `frontend/package.json` | 补 `scripts: {dev, build, preview}`；依赖不变（5 个已装） |
| `frontend/src/styles/spa.css` | **只放 SPA 独有样式**：`#boot` 骨架、`.router-loading`、`<Transition>` 的 4 个 fade 类、`[v-cloak]`。**不覆盖任何 `app.css` 的类** |

**入口与路由（4）**

| 文件 | 职责 |
|---|---|
| `src/main.js` | 创建 app；`createPinia()`、`router`；`await auth.bootstrap()`；`app.mount('#app')`；移除 `#boot`；置 `window.__APP_READY__ = true`；初始化 theme / `?viewport=390` / 全局错误兜底 |
| `src/App.vue` | 只放三个全局层（ToastHost、PlaceholderLayer、ConfirmDialog）+ `<router-view>`；`<Transition name="fade">` |
| `src/router/index.js` | 16 条路由 + catch-all；`createWebHistory('/')`；`scrollBehavior` |
| `src/router/guards.js` | `beforeEach`：`requiresAuth` → 未登录 `{name:'login', query:{next:to.fullPath}}`；`requiresAdmin` → `!admin` 或 `!caps.includes(cap)` → `/space`；`public && 已登录 && to.name==='login'` → 首页；`afterEach` 写 `document.title` |

**Pinia（4）**

| 文件 | 职责 |
|---|---|
| `src/stores/auth.js` | 当前用户、后台身份、`bootstrap()`、`login()`、`logout()`、`handle401()` |
| `src/stores/theme.js` | `light/dark`、`init()`（读 `document.documentElement.dataset.theme`）、`toggle()`（改 data-theme + POST `/api/prefs/theme` + 写 Cookie） |
| `src/stores/toast.js` | 全局提示队列（`push/dismiss/success/error`），被 `ToastHost` 消费 |
| `src/stores/ui.js` | `drawer{open,nodeId}`、`modal{kind}`、`confirm{pending}`、`searchOpen`、`mobileNav`、`placeholder{feature,dep}` |

**API 层（8）**

| 文件 | 职责 |
|---|---|
| `src/api/http.js` | `fetch` 封装：`credentials:'same-origin'`、JSON 序列化、`{code,data,message}` 解包、非 2xx 抛 `ApiError{status,code,message,data}`、401 → `auth.handle401()`、422 → 字段错误、**只对 GET 重试 0 次**（不重试写操作，避免重复决策/重复上传） |
| `src/api/auth.js` | `getBootstrap()`、`login()`、`logout()` |
| `src/api/misc.js` | `getDashboard()`、`toggleTodo()`、`createTodo()`、`search()`、`setTheme()`、`reportPlaceholder()` |
| `src/api/drive.js` | `listFiles()`、`fileDetail()`、`upload()`（XHR，需 onprogress）、`createFolder()`、`rename/move()`、`softDelete/restore/purge/emptyTrash()`、`downloadUrl()` |
| `src/api/notes.js` | `listNotes()`、`noteDetail()`、`createNote()`、`saveNote()`、`deleteNote()` |
| `src/api/spaces.js` | `listSpaces()`、`spaceDetail()`、`createSpace()`、`changeRole()`、`removeMember()`、`invite()`、`createShare()`、`setShareStatus()` |
| `src/api/admin.js` | `stats()`、`users()`、`userDetail()`、`updateUser()`、`kick()`、`resetPassword()`、`reviewQueue()`、`reviewItem()`、`decide()`、`decideBatch()`、`skip()`、`auditLogs()`、`verifyChain()`、`exportCsvUrl()` |
| `src/api/share.js` | `shareState()`、`verifyCode()`、`deliverUpload()`、`downloadUrl()` |

**工具（2）**

| 文件 | 职责 |
|---|---|
| `src/utils/format.js` | `formatNumber`（千分位）、`escapeHtml`、`clampPercent`。**不含时间/体积格式化**（一律用后端 `*_text`） |
| `src/utils/brand.js` | 兜底品牌常量 + 占位功能文案模板（`演示版说明：{feature} 需接入 {dep}…`）+ `REASON_OPTIONS` 兜底 + 导航项/移动 Tab 定义（`NAV_ITEMS`） |

**布局（4）**

| 文件 | 职责 |
|---|---|
| `src/layouts/AppShell.vue` | 前台壳：`.sidebar`（品牌 + 空间切换 + 5 个 nav + 配额）、`.topbar`（面包屑 + 搜索 + 主题 + 用户菜单）、`.tabbar`（移动前 4 项）、`<main class="page" id="main">` + `.skip-link` |
| `src/layouts/AdminShell.vue` | 后台壳：`.admin-shell` 根 + `.admin-sidebar`（运营/配置两组、待审徽章）+ 主区槽；`admin.css` 依赖此根类 |
| `src/layouts/PublicLayout.vue` | `.share-shell`：品牌头 + `.share-top__badge` + 插槽 + `.share-bottom` ICP 页脚 |
| `src/layouts/BlankLayout.vue` | 只有一个 `<main class="page">` 插槽，供登录/令牌/404 用 |

**复用组件（19）**

`Icon.vue`（43 图标表，`name/size` 两个 prop，`<svg>` + `v-html` 路径）、`Avatar.vue`、`Badge.vue`、`ProgressBar.vue`（`value/level/label`）、`Chip.vue`（`label/count/active/to`）、`EmptyState.vue`（`title/hint/icon/actionLabel/actionTo`）、`Modal.vue`、`Drawer.vue`（右 360 / 移动全屏）、`ToastHost.vue`、`ConfirmDialog.vue`、`DataTable.vue`（`columns/rows` 插槽化 + 粘性表头）、`Pagination.vue`、`SearchBox.vue`（Ctrl K、防抖 300ms、`/api/search`）、`DropdownMenu.vue`（点击外部关闭、Esc 关闭）、`SkeletonBlock.vue`、`PlaceholderLayer.vue`、`FileRow.vue`、`MemberTable.vue`、`ShareLinkCard.vue`。

**视图（15）**

`LoginView`、`SpaceView`(D1/M1)、`DriveView`(D2/M2 + trash 变体)、`NotesView`(D3/M3)、`SpacesView`(D4 列表)、`SpaceDetailView`(D4/M4)、`ShareView`(四态)、`AdminDashboardView`(G1)、`AdminUsersView`(G2)、`AdminReviewView`(G3)、`AdminReviewItemView`(G5)、`AdminAuditView`(G4)、`AdminSettingsView`、`TokensView`(T1)、`NotFoundView`。

> **M1–M4 不是独立组件**。移动端 L2/M1/M2/M3/M4 与 L1/D1/D2/D3/D4 **共用同一个视图**，差异全部由 `app.css` 的 `@media (max-width: 639.98px)` 与 `html[data-vp="390"]` 承担（原 SSR 版本也不需要两套模板）。若工程师复制出 `SpaceViewMobile.vue` 之类的文件，属于**重复实现**，Code Review 直接打回。

### 4.3 样式引用方式（决定成败的一步）

**结论：三份设计系统 CSS 原文件留在 `app/static/css/`，由 `index.html` 用绝对路径 `<link>` 引入，Vite 不参与它们的打包；只有 SPA 自己的 `spa.css` 走 Vite 构建链。**

```html
<!-- frontend/index.html：三行绝对路径，Vite 不改写、不打包 -->
<link rel="stylesheet" href="/static/css/tokens.css">
<link rel="stylesheet" href="/static/css/app.css">
<link rel="stylesheet" href="/static/css/admin.css">
```

```js
// frontend/src/main.js：只有 SPA 独有样式进构建链 → dist/assets/index-<hash>.css
import './styles/spa.css'
```

理由：

1. `tests/test_visual_compliance.py` 直接按**文件路径**读 `app/static/css/app.css` 断言（无 HEX 色值、`.file-row` 用 `minmax(0,1fr)`、`html[data-vp="390"]` 覆盖存在）。CSS 一旦搬进 `frontend/src` 或被 Vite 内联进 JS，这 5 条测试全部失效。
2. 5,813 行 CSS 一旦进 Vite 打包链，`@import` 顺序、`url()` 相对路径（`/static/img/*`）、`admin.css` 的作用域都会成为新的故障面。
3. 绝对路径 `/static/...` 不被 Vite 重写（Vite 只处理 publicDir 内或相对路径资源），构建后 `grep` 验证即可。

⚠️ **不要混用**：`app.css`/`admin.css`/`tokens.css` **绝不**出现在任何 `import` 里；`spa.css` **只**通过 `main.js` import（不要同时在 `index.html` 里 link，否则本地出现两份、生产出现一份，样式顺序不可控）。

**响应式怎么保留**

| 机制 | 原实现 | SPA 实现 |
|---|---|---|
| 三档断点（<640 / 640–1023 / ≥1024） | `app.css` 媒体查询 | **不变**（CSS 原样） |
| `?viewport=390` 强制移动布局 | `ctx()` → `<html data-vp="390">` + `<body class="vp-mobile">` | `index.html` 内联脚本在 Vue 挂载前读取 `location.search`，同步设置 `document.documentElement.dataset.vp='390'` 与 `document.body.classList.add('vp-mobile')`；`main.js` 里再同步一次（应对 SPA 内部跳转） |
| 主题防闪白 | `base.html` 内联脚本读 `zs_theme` Cookie | 同一段脚本搬进 `index.html`（`data-theme` 默认 `light`，脚本读到 Cookie 即改） |
| 移动 Tab（4 项） | `mobile_tab()` 宏 | `AppShell.vue` 内 `<nav class="tabbar">`，`v-for="NAV_ITEMS.slice(0,4)"` |

```html
<!-- index.html 内联（必须在 <link> 之后、模块脚本之前） -->
<script>
  (function () {
    try {
      var m = document.cookie.match(/(?:^|;\s*)zs_theme=([^;]+)/);
      if (m) {
        var v = decodeURIComponent(m[1]);
        if (v === 'dark' || v === 'light') document.documentElement.dataset.theme = v;
      }
    } catch (e) {}
    if (new URLSearchParams(location.search).get('viewport') === '390') {
      document.documentElement.dataset.vp = '390';
      document.documentElement.classList.add('vp-mobile');
    }
  })();
</script>
```

> `data-vp` 挂在 `<html>` 上（不是 `<body>`）：`app.css` 的选择器是 `html[data-vp="390"] .file-row`，挂错层整段移动样式不生效。

---

## 5. 状态管理（Pinia）

### 5.1 `stores/auth.js`

| 项 | 内容 |
|---|---|
| state | `user: object|null`、`admin: object|null`、`brand: object`、`nav: {spaces, quota}`、`theme: string`、`ready: bool`、`booting: bool` |
| getters | `isAuthed`（`!!user`）、`isAdmin`（`!!admin`）、`caps`（`admin?.caps ?? []`）、`canWrite`、`canSettings`、`canExport`、`displayName`、`avatarColor`、`quota` |
| actions | `bootstrap()`：GET `/api/bootstrap`，写全部 state（**幂等**，`ready` 后不重复请求）；`login({email,password,remember,next})`：POST 后写 `user/admin` 并返回 `{ok, next, remaining, requires_captcha, lock_seconds}`；`logout()`：POST `/api/auth/logout` → 清空 state → `router.replace('/login?logout=1')`；`handle401()`：清空 state（**不清 theme**）→ `router.replace({name:'login', query:{next: router.currentRoute.value.fullPath}})`；`refresh()`：重新 `bootstrap()`（改配额/角色后调用） |
| 注意 | `handle401()` 要在 `http.js` 里**去重**（并发 5 个请求同时 401 只跳一次）：用一个 `redirecting` 标志 + `finally` 复位 |

### 5.2 `stores/theme.js`

| 项 | 内容 |
|---|---|
| state | `theme: 'light'`、`syncing: false` |
| getters | `isDark`、`nextLabel`（"切换到深色"/"切换到浅色"） |
| actions | `init()`：读 `document.documentElement.dataset.theme`（由 index.html 内联脚本预先设好）；`toggle()`：切 `data-theme` → `localStorage` 不用（**只信 Cookie**）→ `api.setTheme(theme)`（失败仅 toast，不回滚视觉，因为 Cookie 已写）；`apply()`：统一写 `document.documentElement.dataset.theme` |
| 注意 | 主题三处一致：① `data-theme`（视觉）② `zs_theme` Cookie（`http_only=False`，服务端 `resolve_theme` 读）③ `user.theme`（DB 兜底）。SPA 只负责 ①②，③ 由 `/api/prefs/theme` 顺手写库 |

### 5.3 `stores/toast.js`

| 项 | 内容 |
|---|---|
| state | `items: [{id, message, tone, timeout, actionLabel, onAction}]`（`tone` ∈ `ok` / `warn` / `error`） |
| getters | `visible` |
| actions | `push({message, tone, timeout=2400, actionLabel, onAction})`、`dismiss(id)`、`success(msg)`、`error(err)`（`err.code==='FORBIDDEN'` 时用 `message` 原文，其余用通用文案）、`clear()` |
| 注意 | 同时可见最多 3 条，超出丢弃最旧；`onAction` 用于"已移入回收站 · 撤销"这类需要动作的提示 |

### 5.4 `stores/ui.js`

| 项 | 内容 |
|---|---|
| state | `drawer{open,nodeId}`、`modal{kind,payload}`（`kind` ∈ `new-folder` / `rename` / `share` / `quota` / `null`）、`confirm{pending}`（`{title,desc,okLabel,tone,onOk}`）、`searchOpen`、`mobileNav`、`placeholder{open,feature,dep,message}`、`pageLoading` |
| getters | `hasDrawer`、`hasModal` |
| actions | `openDrawer(nodeId)`、`closeDrawer()`、`openModal(kind, payload)`、`closeModal()`、`ask({title, desc, okLabel, tone, onOk})`（返回 Promise<boolean>）、`openPlaceholder(feature, dep)`（`PlaceholderLayer` 展示 + `reportPlaceholder()` 埋点）、`closePlaceholder()` |
| 注意 | 抽屉/弹层打开时锁 `body` 滚动（`overflow:hidden`），关闭时恢复；Esc 关闭顺序：modal → drawer → search |

**跨 store 约定**：组件内**禁止**直接 `fetch`；所有请求经 `src/api/*`，错误统一由 `http.js` 抛 `ApiError`，视图 `try/catch` 后 `toast.error(e)`。

---

## 6. 服务端集成

### 6.1 `app/main.py` 的最终形态（伪代码级）

```python
DIST_DIR = BASE_DIR / "app" / "static" / "dist"
ASSET_EXT = re.compile(r"\.[a-z0-9]{2,8}$", re.I)

def create_app() -> FastAPI:
    application = FastAPI(..., docs_url=None, redoc_url=None, openapi_url=None)

    # 1) 静态（含 dist）：必须在 catch-all 之前
    application.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")

    # 2) 中间件：verify_write_origin（去掉 /s/* 豁免，见 6.4）

    # 3) 路由注册顺序 = 优先级
    application.include_router(api_router)      # /api/*
    application.include_router(media_router)    # /thumb/{node_id}
    # /healthz、/favicon.ico 照旧

    # 4) SPA fallback：必须最后注册
    @application.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        head = full_path.split("/", 1)[0]
        if head in {"api", "static"} or ASSET_EXT.search(full_path):
            raise StarletteHTTPException(status_code=404)
        index = DIST_DIR / "index.html"
        if not index.exists():
            return JSONResponse(
                status_code=503,
                content={"code": "APP_NOT_BUILT", "data": None,
                         "message": "前端产物缺失，请先执行 cd frontend && npm run build"},
            )
        return FileResponse(index, media_type="text/html",
                            headers={"Cache-Control": "no-cache, must-revalidate"})
```

| 规则 | 说明 |
|---|---|
| 白名单 | `/api/*`、`/static/*`、带扩展名的路径 → **404**（不返回 HTML，避免"接口打错字却拿到一个 200 的 index.html"这种最难查的 bug） |
| 黑名单 | `/thumb/{id}`、`/healthz`、`/favicon.ico`、`/api/share/{code}/download/{id}` 都是**已注册路由**，注册顺序在 catch-all 之前，天然优先，无需在 fallback 里判断 |
| `/s/:code` | **没有后端路由**，落到 fallback → 返回 `index.html` → Vue Router 匹配 `share` → 拉 `/api/share/{code}` ✔ |
| 缓存 | `index.html` 必须 `no-cache`（否则换 hash 后用户拿到旧 HTML 引用旧 JS → 白屏）；`/static/dist/assets/*` 是带 hash 的，可长缓存（`StaticFiles` 默认即可） |
| dist 缺失 | 返回 **503 + 明确中文提示**，而不是 500 或空白页 —— 这是新人第一次跑项目最容易踩的坑 |
| `POST /some-unknown` | 只有 `@app.get` 注册在 catch-all 上，所以非 GET 会得到 **405**；写接口打错字能立刻发现 |

### 6.2 错误处理器收敛

| 现在 | 改造后 |
|---|---|
| `StarletteHTTPException` → 302 放行 / JSON / `render("errors/error.html")` | JSON 分支保留；HTML 分支删除（404 已由 fallback 处理） |
| `AppError` → JSON / `render(error.html)` | 只留 JSON |
| `RequestValidationError` → 422 JSON / `render(error.html)` | 只留 JSON |
| `Exception` → 500 JSON / `render(error.html)` | 只留 JSON |
| `ApiUnauthorized` → 401 | **不变**（新增 `ApiForbidden` → 403） |
| `register_filters()`（9 个 Jinja 过滤器） | **删除**（`db/base.py` 的 `fmt_dt/smart_time/...` 保留，`services` 仍在用） |

### 6.3 关键决策：`/s/{code}` 改为 Vue 页面（不保留 SSR）

**决策：改为 Vue 页面 + JSON 接口。**

理由（按权重）：

1. **与已拍板决策一致**：用户选了"17 个页面全部改为 Vue"，`/s/{code}` 是 17 条中的第 10 条。若保留 SSR，`app/templates/` 就还剩 `share/view.html` + `base.html` + `macros.html` + `errors/error.html` 四个文件，**"`grep TemplateResponse app/` 为 0"的验收命令永远过不了**，"彻底删除"也就变成"删了 90%"。
2. **校验链本来就跟渲染无关**：`share.resolve()`（三种失效原因统一文案）、`verify_code()`（按客户端 IP 限流、`MAX_CODE_ATTEMPTS`、渐进延迟）、`grant_token()/grant_valid()`（签名 Cookie）全在 `services/share.py`，改的只是"把渲染结果换成状态对象"，**安全语义零变化**。风险点不在迁移，而在有没有照着搬——所以 §2.3 把四态的每个字段都写死了。
3. **两套渲染心智的成本 > 收益**：留一个 Jinja 页面意味着 `jinja2` 依赖、模板目录、过滤器、`ctx()` 都不能删，`deps.py` 的 `render/ctx/flash_of/resolve_theme` 全部续命，SPA 与 SSR 两套"页面级聚合"长期并存。

**代价与缓解**

| 代价 | 缓解 |
|---|---|
| 无 JS 环境不可用（原来是纯 HTML 表单） | `index.html` 的 `<noscript>` 给出一句可读说明 + 分享者可复制原始链接；PRD §7.4 只要求"外部访客可访问、提取码可控、不泄露存在性"，未要求无 JS 可用 |
| SEO 弱（爬虫拿到的是空壳） | `PublicLayout` 在 `onMounted` 设置 `document.title` 与 `meta[name=description]`（`link.title`）；演示版无对外索引需求，且 `/s/*` 本来就是临时链接，**不应被索引**（顺带在 `index.html` 给 `/s/` 页面加 `noindex` 更合适，见下） |
| 提取码/上传的出错提示依赖 JS | 表单校验用 HTML 原生属性（`required`、`inputmode=numeric`、`maxlength`）+ 提交后 toast；限流与文案仍由后端决定 |

> 补充：分享页由 `ShareView` 在 `onMounted` 时向 `<head>` 注入 `<meta name="robots" content="noindex,nofollow">`（临时链接不该进搜索引擎）。这是唯一"故意不做 SSR"的地方，写进本设计的取舍记录。

### 6.4 认证与中间件

**① 401 替代 302（必须删干净）**

| 依赖 | 现状 | 处置 |
|---|---|---|
| `deps.require_user` | 未登录 **302 → `/login?next=`** | **删除**。页面路由已不存在，保留它只会让 SPA 的 `fetch` 拿到一个 200 的 HTML 登录页，前端解析 JSON 失败 → "登录后所有页面空白"这种最难定位的故障 |
| `deps.current_admin` | 非管理员 **302 → `/space`** | **删除**，新增 `api.api_admin` → `ApiForbidden` → 403 JSON |
| `api.api_user` | 401 JSON | 保留（唯一入口） |

```python
# app/api/__init__.py 追加
class ApiForbidden(Exception): ...
async def api_admin(user: User = Depends(api_user), db = Depends(get_db)) -> AdminUser:
    """接口层后台身份：无 admin_user 行 → 403（不是 302）。"""
    ...  # 查不到 admin 行 → raise ApiForbidden
# main.py: @app.exception_handler(ApiForbidden) → json_err("FORBIDDEN", "没有后台访问权限", 403)
```

**② `verify_write_origin` 中间件**

| 场景 | `Origin` | `Host` | `same_origin()` | 结果 |
|---|---|---|---|---|
| 生产（单源 8000） | `http://127.0.0.1:8000` | `127.0.0.1:8000` | ✅ 相等 | 放行 |
| 生产（被反代，`Host` 保留原值） | `https://space.example.com` | `space.example.com` | ✅ | 放行 |
| 写请求无 `Origin`/`Referer`（curl、httpx 测试） | 空 | — | ✅ 直接 true | 放行（既有行为，别改） |
| **dev：Vite 5173 + `changeOrigin:true`** | `http://localhost:5173` | `127.0.0.1:8000` | ❌ 不等 | **403 全站写操作失败** |
| **dev：Vite 5173 + `changeOrigin:false`** | `http://localhost:5173` | `localhost:5173` | ✅ | 放行 |
| 跨源攻击 `Origin: http://evil.example` | `evil.example` | `127.0.0.1:8000` | ❌ | 403（**保护不变**） |
| 分享页访客 `POST /api/share/{code}/verify` | 页面自身源（= 本站） | 本站 | ✅ | 放行 |

**结论与动作**：

1. `/s/*` 的豁免分支**删除**（`/s/` 下已无后端写路由）。这让中间件回到"一个规则管到底"，也顺手修掉一个隐患：原来 `/s/*` 完全不做同源校验，任何人可以跨站 POST 你的投递箱；现在它走 `/api/share/*`，Origin 必须等于本站。
2. dev proxy 必须 `changeOrigin: false`（Vite 默认就是 false，**不要手贱改成 true**）。若因特殊原因必须 `true`，就在 `configure(proxy)` 里删掉 `proxyReq.removeHeader('origin')`——但那等于 dev 环境关掉 CSRF 保护，**不推荐**。
3. 默认开发方式推荐 **`npm run watch`（产物直落 dist）+ 单源 8000**，根本不经过代理，`Origin === Host` 天然成立，`/s/`、`/thumb/`、下载、CSS 全部同源，零坑。

### 6.5 `frontend/vite.config.js`（三个关键项要准）

```js
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig(({ command }) => ({
  plugins: [vue()],
  // 构建后资源在 /static/dist/assets/*，开发时仍在根路径
  base: command === 'build' ? '/static/dist/' : '/',
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  build: {
    outDir: '../app/static/dist',   // 相对 frontend/ 解析 → app/static/dist
    emptyOutDir: true,              // 目标在 root 之外，必须显式声明
    assetsDir: 'assets',
    target: 'es2020',
    sourcemap: false,
  },
  server: {
    port: 5173,
    strictPort: true,
    // changeOrigin 必须 false：保住 Host，Origin 中间件才认
    proxy: {
      '/api':    { target: 'http://127.0.0.1:8000', changeOrigin: false },
      '/thumb':  { target: 'http://127.0.0.1:8000', changeOrigin: false },
      '/static': { target: 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
}))
```

- `base` 只影响**资源 URL**；`createWebHistory('/')` 决定**路由 URL**，两者**故意不一致**（资源在 `/static/dist/`，路由在 `/`）。别把 `import.meta.env.BASE_URL` 传给 `createWebHistory`，否则生产路由会变成 `/static/dist/space`，刷新即 404。
- 开发态不代理 `/s`（它现在是前端路由）；分享页的下载链接已改到 `/api/share/.../download/...`，走 `/api` 代理 ✔。

### 6.6 构建与启动脚本

```jsonc
// frontend/package.json
"scripts": {
  "dev":        "vite",                          // 可选：5173 + proxy
  "watch":      "vite build --watch",            // 推荐：产物直落 app/static/dist
  "build":      "vite build",
  "preview":    "vite preview"
}
```

启动顺序（写进 README）：`npm --prefix frontend run build` 一次 → `.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000`。开发热更新用 `npm --prefix frontend run watch`（另开一个终端）。

---

## 7. 删除清单（精确到文件）

### 7.1 模板（16 个，2,198 行 → 全删）

| 文件 | 行数 | 处置 | 依据 |
|---|---|---|---|
| `app/templates/base.html` | 65 | **删除** | 由 `frontend/index.html` + `AppShell.vue` 替代 |
| `app/templates/macros.html` | 213 | **删除** | 图标→`Icon.vue`（43 个）；avatar/badge/progress/chip/flash/empty→同名组件；sidebar/topbar/mobile_tab→`AppShell.vue`；nav_item→`brand.js` 的 `NAV_ITEMS`；stat_card→`SpaceView` 内联 |
| `app/templates/tokens.html` | 212 | **删除** | → `TokensView.vue`（5 组常量原样搬进 `<script setup>`） |
| `app/templates/space/index.html` | 139 | **删除** | → `SpaceView.vue` |
| `app/templates/drive/index.html` | 253 | **删除** | → `DriveView.vue`（含 trash 变体） |
| `app/templates/notes/index.html` | 92 | **删除** | → `NotesView.vue` |
| `app/templates/spaces/detail.html` | 196 | **删除** | → `SpacesView.vue` + `SpaceDetailView.vue` |
| `app/templates/auth/login.html` | 116 | **删除** | → `LoginView.vue` |
| `app/templates/share/view.html` | 126 | **删除** | → `ShareView.vue`（四态 `v-if`，§6.3 决策） |
| `app/templates/admin/base.html` | 121 | **删除** | → `AdminShell.vue` |
| `app/templates/admin/dashboard.html` | 133 | **删除** | → `AdminDashboardView.vue`（`panel=settings` 分支→`AdminSettingsView.vue`） |
| `app/templates/admin/users.html` | 120 | **删除** | → `AdminUsersView.vue` |
| `app/templates/admin/review.html` | 160 | **删除** | → `AdminReviewView.vue` |
| `app/templates/admin/review_item.html` | 72 | **删除** | → `AdminReviewItemView.vue` |
| `app/templates/admin/audit.html` | 151 | **删除** | → `AdminAuditView.vue` |
| `app/templates/errors/error.html` | 29 | **删除** | 403/404/500 的 HTML 错误页不再存在：`/api/*` 走 JSON，页面级 404 走 `NotFoundView`（由 fallback + catch-all 路由承担）。**不保留**——保留它就要保留 `_error_context()`、`ERROR_TITLES`、`render()`，等于把 SSR 的根系留在地里 |
| `app/templates/`（空目录） | — | **删除目录** | 目录本身也要删，否则 `ls app/templates` 还能命中，验收命令失去意义 |

### 7.2 原生 JS 岛屿（7 个，1,857 行 → 全删）

| 文件 | 行数 | 处置 | 替代 |
|---|---|---|---|
| `app/static/js/shell.js` | 459 | 删除 | `stores/theme`、`stores/toast`、`stores/ui`、`components/DropdownMenu`、`SearchBox`、`PlaceholderLayer` |
| `app/static/js/drive.js` | 326 | 删除 | `DriveView` + `api/drive.js` + `FileRow`/`Drawer`/`Modal` |
| `app/static/js/notes.js` | 245 | 删除 | `NotesView` + `api/notes.js`（自动保存 1s 防抖 / Ctrl+S 逻辑搬进组件） |
| `app/static/js/review.js` | 266 | 删除 | `AdminReviewView` + `AdminReviewItemView` |
| `app/static/js/share.js` | 238 | 删除 | `SpacesView` + `SpaceDetailView` + `ShareLinkCard` |
| `app/static/js/admin.js` | 199 | 删除 | `AdminDashboardView` + `AdminUsersView` |
| `app/static/js/audit.js` | 124 | 删除 | `AdminAuditView` |
| `app/static/js/`（空目录） | — | 删除目录 | — |

### 7.3 页面路由（9 个模块，1,479 行）

| 文件 | 行数 | 处置 | 依据 / 去处 |
|---|---|---|---|
| `app/web/__init__.py` | 28 | **删除** | 汇总器无用了 |
| `app/web/auth.py` | 166 | **删除** | 登录逻辑搬到 `api/auth.py`（JSON）；`_safe_next()` 防开放重定向**必须搬走**（不能丢） |
| `app/web/dashboard.py` | 35 | **删除** | → `GET /api/dashboard` |
| `app/web/drive.py` | 219 | **删除** | `/thumb/{node_id}` → 新建 `app/routes/media.py`（路径不变）；页面逻辑 → `/api/files` 扩展 |
| `app/web/notes.py` | 95 | **删除** | 默认笔记规则 → `active_default_id`；`TAG_CHIPS` → 前端 `brand.js` |
| `app/web/spaces.py` | 159 | **删除** | → `GET /api/spaces`、`GET /api/spaces/{id}` |
| `app/web/admin.py` | 146 | **删除** | `admin_ctx()` 的派生字段（caps/`nav_review_count`/`pending_mail`）→ `GET /api/bootstrap`；`ROLE_LABELS` → `permission.ADMIN_ROLE_LABELS` 已有 |
| `app/web/review.py` | 137 | **删除** | `REASON_OPTIONS` → `app/api/admin.py` 并随接口下发 |
| `app/web/audit.py` | 146 | **删除** | `_parse_filters()` → `GET /api/audit`（**同一个函数搬过去**，不要重写筛选收敛逻辑）；`RETENTION_NOTE`/`SAMPLE_NOTE` → 接口字段 |
| `app/web/public.py` | 348 | **删除** | `/tokens` 常量 → `TokensView`；`/`、`/favicon.ico` → `main.py`；`/s/*` 四态 → `api/share.py`；`/s/{code}/download` → `api/share` |
| `app/web/`（空目录） | — | 删除目录 | — |

**必须保住的三条链（删文件不等于删能力）**

| 链路 | 现在在哪 | 改造后在哪 |
|---|---|---|
| `/api/*` 全部端点 | `app/api/` | 原样（+12 新增） |
| `/thumb/{id}` 的 `require_readable_node` 校验（越权 404） | `web/drive.py:file_thumbnail` | `app/routes/media.py:file_thumbnail`（**逐行搬，含 HEAD 支持**） |
| `/s/{code}` 的 `resolve → need_code → grant → mode` 校验链 | `web/public.py` | `api/share.py`，四态字段见 §2.3 |

### 7.4 CSS（5,813 行 → **一行都不删**）

| 文件 | 行数 | 处置 | 说明 |
|---|---|---|---|
| `app/static/css/tokens.css` | 131 | **保留** | 96 个变量，唯一的 HEX 所有者 |
| `app/static/css/app.css` | 4,328 | **保留** | 445 个组件类，Vue 组件继续用同一批类名 |
| `app/static/css/admin.css` | 1,354 | **保留** | 全部作用域在 `.admin-shell` 下，`AdminShell.vue` 根节点带该类即生效 |

`app.css` 里两个"疑似 SSR 专用"的类，**都要留**：

| 类 | 为什么留 |
|---|---|
| `.placeholder-layer` | 演示版"占位功能说明层"仍在用（`PlaceholderLayer.vue` + `POST /api/placeholder` 埋点），只是渲染方从 Jinja 换成 Vue |
| `.skip-link` | 无障碍要求（AC-12）：`AppShell` 的第一个子元素仍是 `<a class="skip-link" href="#main">` |

### 7.5 Python 侧依赖清理

| 位置 | 处置 |
|---|---|
| `app/deps.py` | 删 `templates`、`render()`、`ctx()`、`flash_of()`、`is_force_mobile()`、`FORCE_MOBILE_WIDTH`、`TEMPLATES_DIR`、`require_user()`、`current_admin()`；**保留** `get_db()`、`current_user()`、`resolve_theme()`（签名只依赖 Request/User，`/api/bootstrap` 直接复用）。164 行 → 约 60 行 |
| `app/main.py` | 删 `register_filters()`、`_error_context()`、`ERROR_TITLES`、`REDIRECT_CODES`（除 favicon 外的 302 都没了）、`from app.web import router`；加 `spa_fallback`、`media_router`、`DIST_DIR` |
| `app/api/admin.py` | 删 `GET /api/admin/audit/export.csv`（返回 JSON 的重复实现），只留 `GET /api/audit/export.csv`（流式） |
| `app/errors.py` | `AppError` 等**保留**（services 全在用），仅把 docstring 里"或 HTML"去掉 |
| `pyproject.toml` | `jinja2` 变为未使用。**可以**删依赖声明，但**不要**执行任何 `pip/uv install`（离线，会触发解析失败）；留着声明无害，删了也不影响运行。默认：**保留声明 + 加一行注释**"jinja2 已无引用，保留以避免离线环境重复解析" |

### 7.6 验收命令

```bash
# 1) SSR 残根必须为 0
grep -rn "TemplateResponse\|Jinja2Templates\|register_filters" app/          # 期望：无输出
grep -rn "from app.web\|app\.web\." app/                                     # 期望：无输出
test ! -d app/templates && echo "templates 已删除"                            # 期望：templates 已删除
test ! -d app/static/js && echo "js 岛屿已删除"                                # 期望：js 岛屿已删除

# 2) 旧前端资源引用必须为 0
grep -rn "/static/js/" app/ frontend/ tests/ | grep -v node_modules          # 期望：无输出
grep -rn "macros.html\|extends \"base.html\"" . --include=*.html             # 期望：无输出

# 3) 构建产物就位
npm --prefix frontend run build                                              # 期望：exit 0
test -f app/static/dist/index.html && echo "dist OK"
grep -o "/static/css/[a-z]*\.css" app/static/dist/index.html | sort -u       # 期望：3 行（tokens/app/admin）
ls app/static/dist/assets/*.css                                              # 期望：≥1（spa.css 构建产物）
grep -o "/static/dist/assets/[^\"']*\.js" app/static/dist/index.html         # 期望：命中带 hash 的入口

# 4) 服务端行为
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000 &               # 手动
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/space         # 期望：200（index.html）
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/api/files     # 期望：401
curl -s http://127.0.0.1:8000/api/files | head -c 120                       # 期望：{"code":"UNAUTHORIZED",...
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/static/css/app.css   # 期望：200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/api/nope     # 期望：404

# 5) 测试
.venv/Scripts/python.exe -m pytest -q
```

---

## 8. 分批任务分解（8 批）

> 每批都以"能构建 + 能跑通已做的页面 + 旧页面仍然能跑（直到 B7）"为独立验收边界。
> ⚠️ B1–B6 期间**新旧两套并存**（旧 `app/web/` 不动），B7 一次性删除。这样任何一批出问题都能停在那里，repo 始终可运行。

### 批次总览

| 批次 | 目标 | 关键文件 | 验收方法 |
|---|---|---|---|
| **B1** 骨架贯通 | Vite 工程可构建、路由全通、`dist` 就位、`/api/*` 语义不变；15 个视图先落地为**空壳**（标题 + 骨架块） | `frontend/index.html`、`vite.config.js`、`package.json`、`src/main.js`、`App.vue`、`router/*`、`api/http.js`、`styles/spa.css`、4 个 layout、15 个 view（空壳）、`app/main.py`（加 fallback，不动 web/） | `npm run build` 成功；直接输 16 条路径刷新都是 `index.html`；`/api/nope` 404 JSON；`/static/css/app.css` 200；旧页面（`/space` 等）此时返回 index.html 而非报错（说明 fallback 生效） |
| **B2** 认证 + 外壳 | 登录/登出/守卫/主题/搜索/占位层可用；`Icon` 等 19 个复用组件完成 | `app/api/__init__.py`(+`api_admin`)、`app/api/auth.py`、`app/api/misc.py`(+bootstrap/dashboard 前置)、`stores/*`(4)、`components/*`(19)、`layouts/*`(4)、`views/LoginView.vue` | 错误密码返回 200+`remaining` 递减、5 次后 `requires_captcha:true`；登录后落到 `/space`（空壳）；未登录直连 `/admin` → 跳 `/login?next=/admin`；`GET /api/bootstrap` 匿名 200；改主题刷新不闪白 |
| **B3** D1 + D2 | 首页 4 卡 / 待办 / 最近文件 / 动态；云空间列表、网格、排序、搜索、抽屉、上传、重命名、删除、回收站 | `app/api/misc.py`(`/api/dashboard`)、`app/api/file.py`(扩展)、`app/routes/media.py`、`views/SpaceView.vue`、`views/DriveView.vue`、`components/{FileRow,DataTable,Drawer,Modal,ConfirmDialog,Pagination,SkeletonBlock}.vue` | 浏览器内 devtools 断言 `328`、`12.4 GB`、`下午好`；上传→配额条变化；删除→回收站出现；清空→`freed_bytes` 生效；`/thumb/{id}` 图片正常、他人图片 404 |
| **B4** D3 + D4 + 分享页 | 笔记列表/编辑/自动保存/删除；共享空间列表与详情；成员改角色；分享链接；`/s/:code` 四态 | `app/api/note.py`(扩展)、`app/api/space.py`(扩展)、`app/api/share.py`、`views/{NotesView,SpacesView,SpaceDetailView,ShareView}.vue`、`components/{MemberTable,ShareLinkCard}.vue` | 无痕窗口 `/s/design-a7f3` 只有提取码框 → 输错提示 → 输对见列表**无下载按钮**；`/s/hw-3k9d` 投递箱上传成功；笔记 Ctrl+S 后 `word_count` 变化；viewer 上传按钮置灰 + API 403 |
| **B5** 后台 G1–G5 | 后台壳 + 6 页；只读审计员 UI 禁用 + API 403；导出 CSV 流；全链校验 | `app/api/admin.py`(扩展 3 个 GET)、`views/Admin*.vue`(6) | 超管 6 页通；`readonly_auditor` 登录后写按钮禁用且 `POST /api/review/1/decide` 403；导出得到 CSV 文件；verify 返回 `{ok,count,broken_seq}`；G5 显示"第 1 / 17 条待处理" |
| **B6** T1 + 响应式 | 设计令牌页；`?viewport=390`；移动 Tab / 抽屉全屏；无横向溢出 | `views/TokensView.vue`、`styles/spa.css`、`layouts/AppShell.vue`（tabbar 收尾）、`main.js`（`data-vp` 同步） | `/tokens` 5 段内容齐全；`?viewport=390` 下 `<html data-vp="390">` 且 `body.vp-mobile`；390/360 两档 CDP 测量无 `scrollWidth > clientWidth` |
| **B7** 删除旧代码 | 删 16 模板 + 7 JS + 10 web 模块；清 `deps.py`/`main.py`；`package.json` 脚本；README | 见 §7 全表 | §7.6 的 1)、2) 全部为 0 输出；`pytest` 通过改造后的测试集；`/space` 等仍 200（index.html） |
| **B8** 全站回归 | 重写/迁移测试；CDP 排版；QA 报告更新 | `tests/*`、`docs/03-QA-REPORT.md` | 全绿 + 报告更新 + `route_matrix.py` 输出新矩阵（页面路由全部 200/index.html，API 按身份 200/401/403） |

### 批次依赖

```mermaid
graph LR
  B1["B1 骨架贯通"] --> B2["B2 认证+外壳"]
  B2 --> B3["B3 D1+D2"]
  B3 --> B4["B4 D3+D4+分享"]
  B2 --> B5["B5 后台 G1-G5"]
  B4 --> B6["B6 T1+响应式"]
  B5 --> B6
  B6 --> B7["B7 删除旧代码"]
  B7 --> B8["B8 全站回归"]
```

> B3 与 B5 可以并行（都只依赖 B2），B4 依赖 B3（`FileRow`/`Drawer`/`api/drive` 复用），B6 收尾必须等 B4+B5。

### 每批的"最容易漏"清单

| 批次 | 容易漏的点 |
|---|---|
| B1 | `base` 与 `createWebHistory('/')` 不一致；`outDir` 在 root 外必须 `emptyOutDir:true`；fallback 注册顺序必须在 `api_router` 之后 |
| B2 | 登录失败**不能**用 401；`handle401` 并发去重；`Icon.vue` 必须 43 个图标一个不少（少一个就有一个页面出现空白方块） |
| B3 | `trash=1` 时 `masks` 只剩 `can_delete`；上传用 `XHR`（`fetch` 拿不到 progress）；下载用 `<a href>`（`fetch`+blob 会让 401 变成"下载了一个 JSON 文件"） |
| B4 | 非成员空间返回 200+`restricted`（不是 403）；提取码正确的判定靠 **Cookie**，不是响应体；分享页 `noindex` |
| B5 | `REASON_OPTIONS` 必须由接口下发（8 条，前端不硬编码）；`audit.export.csv` 要 `\ufeff` BOM（否则 Excel 中文乱码）；`position/total` 用"待处理队列"算，不是 `item.id` |
| B6 | `data-vp` 挂 `<html>` 不是 `<body>`；`spa.css` 不得覆盖 `app.css` 已有类 |
| B7 | `app/templates` 与 `app/static/js` 要删**目录**；`deps.py` 里 `require_user/current_admin` 必须删（留着就等着 302 幽灵） |

---

## 9. 测试策略调整

现状：`tests/` 下 14 个 `test_*.py`（外加 `conftest.py`、`route_matrix.py`）、115 个 `def test_` 函数，参数化展开后约 133 条；其中 8 个文件含 HTML 文本断言（`test_acceptance` / `test_api_extra` / `test_drive` / `test_notes` / `test_pages` / `test_smoke` / `test_spaces_share` / `test_cross_cutting`）。

### 9.1 四类处置

| 类型 | 判定 | 文件 | 处置 |
|---|---|---|---|
| **A. API 契约测试**（断言 JSON 字段） | 原本断言"某文案出现在 HTML 里" | `test_acceptance.py`、`test_drive.py`、`test_notes.py`、`test_spaces_share.py`、`test_pages.py`（文案部分）、`test_auth.py`、`test_api_extra.py`、`test_cross_cutting.py` | **改写**：把 `assert "328" in resp.text` 改成 `assert resp.json()["data"]["stats"][0]["value"] == "328"`；断言对象的字段在 §2.3 已逐一给定，可直接对照 |
| **B. 构建冒烟**（产物/路由/静态） | 新增 | 新建 `tests/test_spa_build.py` | **新增 6–8 条**：`dist/index.html` 存在；`dist/assets/*.js` ≥1；index.html 里 3 个设计系统 css link 齐全；`dist/assets/*.css` ≥1（spa.css）；`GET /space` 200 且 `text/html` 且含 `<div id="app">`；`GET /api/files` 401 JSON；`GET /api/nope` 404 JSON；`GET /static/dist/...` 200；16 条路径 × 3 身份的状态矩阵（替代 `route_matrix.py` 的页面部分） |
| **C. 浏览器级**（真实排版 / 交互） | 已有基础设施（CDP + websockets + 本机 Edge/Chrome） | `test_responsive_cdp.py` | **保留并加强**：等待条件从 `document.readyState === 'complete'` 改为 `window.__APP_READY__ === true`（否则 SPA 会量到骨架屏的排版）；等待后追加 `await asyncio.sleep(0.4)` 给数据渲染留时间 |
| **D. 与前端无关**（一行不改） | 服务层/安全/DB | `test_audit_chain.py`（哈希链 4 条）、`test_seed_idempotent.py`（2 条）、`test_admin_perm.py` 的 API 部分（10 条）、`test_cross_cutting.py` 的配额/下载/限流部分 | **保留**。这些断言的是"业务与安全不变量"，与渲染无关，改前端不该动它们 —— 不动就是最好的回归信号 |

### 9.2 逐文件对照

| 文件 | 用例数 | 动作 |
|---|---|---|
| `test_pages.py` | 9 | **拆**：6 条"页面 200"→ 变成 SPA fallback 断言（16 条路径返回 `index.html`）；4 条文案（328 / 12.4GB / ↑1.1% / 配额计算规则 / 四个决策按钮 / 第 1/17 条）→ **改成 API 契约**（`/api/dashboard`、`/api/admin/stats`、`/api/admin/users`、`/api/review`、`/api/review/1`） |
| `test_visual_compliance.py` | 8 | **5 条保留**（全是读 `app/static/css/*.css`：无 HEX、`.file-row` 无固定列宽、`[data-vp=390]` 覆盖、移动断点存在、tokens 是唯一 HEX 所有者）；**1 条改写**："模板不硬编码业务数字" 的扫描目录从 `app/templates` 改为 `frontend/src`（重点扫 `.vue`，`TokensView.vue` 仍为例外文件）；**2 条删除**：`test_force_mobile_sets_data_vp`（服务端不再注入 `data-vp`）→ 移入 CDP 断言；`test_tokens_page_is_the_documented_exception` → 改为扫 `TokensView.vue` |
| `test_responsive_cdp.py` | 2 | **保留**，改等待条件为 `__APP_READY__`；`test_thumb_route_serves_image` 原样保留（`/thumb/{id}` 路径不变） |
| `test_cross_cutting.py` | 13 | **10 条原样**（401 JSON、配额 409、purge 释放、搜索、预览不可下载、下载流、登录 5 次锁定、跨源 403 ×2、同源/无 Origin 放行）；**2 条改写**：`test_theme_preference_persists_to_cookie_and_page`（`data-theme` 断言 → 断言 Cookie + `/api/bootstrap.theme`）；`test_public_share_post_is_exempt_from_origin_check`（**删除**——`/s/*` 豁免已取消，改为断言"`POST /api/share/{code}/verify` 跨源 Origin 必须 403"）；**1 条调整**：`test_download_link_streams_file` 里 `"/s/{code}"` → `"/api/share/{code}"` |
| `test_auth.py` | 8 | 表单 POST `/login` → `POST /api/auth/login` JSON；失败断言 `remaining` 递减、`requires_captcha` 翻转（不再断言"人机验证"文案）；`/logout` → `/api/auth/logout` |
| `test_drive.py` | 8 | 5 条已是 API；3 条 HTML（"设计稿"在列表、"qa-待删除.txt"在回收站出现/消失）→ 改 `resp.json()["data"]["items"]` 名字集合 |
| `test_notes.py` | 5 | 3 条 HTML（新标题出现在页面、自动保存内容出现在页面、`?note=` 链接不出现）→ API；2 条已是 API |
| `test_spaces_share.py` | 8 | 4 条 HTML → API（成员列表 `data.members`、提取码错误 `code`、浏览态 `data.items`） |
| `test_acceptance.py` | 13 | 8 条 HTML → API（`4/4` 待办进度、`32`、`已共享给 设计共建 · 5 人`、`PNG 图片`、`/thumb/{id}` 断言拆成 API+资源两条） |
| `test_api_extra.py` | 19 | 4 条 HTML（"QA 验证空间"、"所有者"、"周野"不出现、"qa-作业.pdf"不出现）→ API；其余保留 |
| `test_smoke.py` | 6 | 2 条 HTML（`/tokens` 含"设计令牌"、`#` 在响应里）→ 改为 **构建冒烟**（`TokensView` 里含 `token_colors` 常量 / index.html 含 `#app`） |
| `test_admin_perm.py` | 10 | 原样（全是 API 403/200） |
| `test_audit_chain.py` | 4 | 原样 |
| `test_seed_idempotent.py` | 2 | 原样 |
| `route_matrix.py` | — | 改脚本：页面路由一律 200（`text/html` 且含 `id="app"`），API 路由按身份 200/401/403 |
| **新增** `test_spa_build.py` | 6–8 | 见上表 B 类 |

### 9.3 前端是否需要 Playwright

**判断：不需要。**

| 维度 | 结论 |
|---|---|
| 现有能力 | `tests/test_responsive_cdp.py` 已经用 **CDP + websockets + 本机 headless Edge/Chrome** 真实排版测量，`tests/conftest.py` 已有临时库/临时存储夹具，加一条 SPA 断言的成本 ≈ 20 行 |
| 成本 | `npm i -D @playwright/test` 可以（npm 有网），但 `npx playwright install` 要下载 ~150MB 浏览器二进制，**离线/受限网络下最先失败的就是它**；而且 CI 与本地会各存一份浏览器，与已有的 system Edge 重复 |
| 覆盖缺口 | SPA 真正需要浏览器验证的只有两件事：① 排版不溢出（CDP 已覆盖）② "数据渲染出来了"（`__APP_READY__` + `#app` 子节点数 + 关键文案 `textContent`）。用 CDP `Runtime.evaluate` 各加一条即可 |
| 交互路径（点击/上传/自动保存） | 用 **API 契约测试 + 少量 DOM 断言**覆盖：写操作的正确性由后端保证，前端只需证明"点了之后发对了请求"。若某条交互确实需要端到端，优先用 CDP 的 `Input.dispatchMouseEvent`（现成）而不是引入新框架 |

**替代方案（写进 B8）**：扩展 `test_responsive_cdp.py` 为一个 `test_spa_renders_data`，对 5 个页面断言
`document.querySelectorAll('#app *').length > 200`、`document.querySelector('[data-page]')` 存在、`window.__APP_READY__ === true`。

---

## 10. 风险与默认方案

| # | 风险 | 默认处理（不再询问） |
|---|---|---|
| 1 | **SPA fallback 吞掉一切**：接口路径写错、静态资源 404 都返回 200 的 `index.html`，前端报"Unexpected token '<'"，极难定位 | fallback 里硬编码白名单：`api/`、`static/` 前缀与**带文件扩展名**的路径一律 `raise StarletteHTTPException(404)`；`dist/index.html` 缺失时返回 **503 + `code:APP_NOT_BUILT`** 而不是 500；`test_spa_build.py` 里固定断言 `/api/nope` 是 404 JSON、`/static/css/app.css` 是 200 |
| 2 | **`base` 与 Router base 冲突**：用了 `createWebHistory(import.meta.env.BASE_URL)`，生产路由变成 `/static/dist/space`，刷新 404 | 硬性规定 `base: command==='build' ? '/static/dist/' : '/'` + `createWebHistory('/')`，两者**故意不一致**并在 `vite.config.js` 写注释说明；B1 验收含"生产构建后直接刷新 `/drive` 仍 200" |
| 3 | **Origin 中间件在 dev 代理下 403 全站写操作** | 默认开发方式改为 `npm run watch`（产物直落 `dist`）+ 单源 8000，零代理；备选 5173 代理时 `changeOrigin` **必须 false**，并在 `vite.config.js` 注释"改成 true 会让所有 POST 403" |
| 4 | **302 幽灵**：`deps.require_user`/`current_admin` 没删干净，某条 API 仍 302 → `fetch` 跟随重定向拿到 HTML 登录页 → 前端解析 JSON 抛错，表现为"登录后白屏" | B7 验收命令 `grep -rn "require_user\|current_admin" app/` 必须为 0；所有 `/api/*` 未登录断言 401 JSON（`test_cross_cutting.py` 保留该用例）；`http.js` 遇到 `content-type` 不是 `application/json` 时抛 `ApiError('BAD_RESPONSE')` 并 toast"服务返回了非 JSON 响应"，让这类故障**立刻现形**而不是静默白屏 |
| 5 | **时间/体积在前端二次格式化**：`DEMO_NOW=2026-10-18T17:00:00+08:00` 是演示锚点，前端用 `new Date()` 算"3 分钟前"会得到真实时间，所有验收数字（328 / 12.4 GB / `↑1.1%` / 下午好）全部对不上 | **铁律：前端不做时间与体积格式化**，一律渲染后端给的 `*_text` 字段（`size_text/time_text/date_line/captured_at/wait_text/expiry_text/used_text`）。`utils/format.js` 只保留 `formatNumber`/`escapeHtml`/`clampPercent`，**不放 `relativeTime`/`formatBytes`**（原 `shell.js` 里的这两个函数随岛屿一起删除，不迁移） |
| 6 | **首屏空白 / dist 未构建 / CSS 丢链**：`index.html` 只有一个空 `<div id="app">`，网络慢时看到纯白；忘记 build 时整站 503；Vite 若改写了绝对 CSS 路径则整站无样式（但依然 200，最难发现） | ① `index.html` 内联 loading（不依赖任何外部文件，含品牌字 + 三点脉冲 + `min-height:100vh`），Vue `mount` 成功后移除；② 未构建时 503 + 中文提示；③ CI/验收里 `grep -o "/static/css/[a-z]*\.css" app/static/dist/index.html \| sort -u` 必须命中 **3 条**（tokens/app/admin），且 `ls app/static/dist/assets/*.css` 非空，同时 `curl -s -o /dev/null -w "%{http_code}" /static/css/app.css` 必须 200 |

### 假设（未与产品确认，按此执行）

1. **不新增 npm 依赖**：`axios`、`vitest`、`playwright`、`@vue/test-utils` 一律不加。理由：现有 5 个依赖已够；离线风险；测试策略用后端契约 + 现有 CDP 覆盖。
2. **分享页改为 Vue，接受"无 JS 不可用"**（§6.3）。若后续产品要求分享页必须 SSR，则保留 `app/templates/share/view.html` + `macros.html` + `joint` 的 `render()`，届时 §7.6 的验收命令需放宽为"除 share 外为 0"。
3. **`/api/bootstrap` 公开可访问**（匿名返回 `authenticated:false`），不返回任何敏感字段（不含会话 id、不含密码哈希、不含其他用户信息）。
4. **`app_name_login="纸间"`** 仅用于登录页品牌位；`app_name_admin` 仅用于后台壳品牌位（`:root` 常量已在 `config.py`）。
5. **审计导出保留两个 URL 中的一个**（`/api/audit/export.csv` 流式），删除返回 JSON 的重复实现；若外部有脚本依赖它，需在 B7 前提出。
6. **TypeScript 不引入**：保持 `.js`/`.vue`（`<script setup>`），与已装依赖一致（无 `vue-tsc`/`typescript`）。类型靠 JSDoc 注释 + §2.3 的字段表保证。

---

## 附：关键调用时序

### A. 首屏（直链刷新 `/drive?folder=12`）

```mermaid
sequenceDiagram
  autonumber
  participant B as 浏览器
  participant F as FastAPI
  participant M as main.js
  participant A as auth store
  participant G as 路由守卫
  participant V as DriveView
  B->>F: GET /drive?folder=12
  F-->>B: dist/index.html（内联 loading + 3 个设计系统 css link）
  B->>B: 内联脚本写 data-theme / data-vp
  B->>F: GET /static/dist/assets/index-<hash>.js
  B->>M: 执行 main.js
  M->>A: bootstrap()
  A->>F: GET /api/bootstrap
  F-->>A: {authenticated, user, admin, brand, nav}
  A->>G: ready = true
  G->>G: requiresAuth 通过，进入 drive
  V->>F: GET /api/files?folder=12&view=list&sort=-mtime
  F-->>V: {items, breadcrumb, total, quota, masks, root}
  V->>B: 渲染 DOM，移除 #boot
  V->>B: window.__APP_READY__ = true
```

### B. 登录

```mermaid
sequenceDiagram
  autonumber
  participant U as 用户
  participant V as LoginView
  participant H as http.js
  participant F as FastAPI
  participant A as auth store
  participant R as Router
  U->>V: 填邮箱/密码 → 提交
  V->>H: post /api/auth/login
  H->>F: POST /api/auth/login（Origin=本站，中间件放行）
  F->>F: same_origin() + auth.authenticate()（失败计数/渐进延迟）
  alt 成功
    F-->>H: 200 {ok:true, next} + Set-Cookie zsid
    H-->>A: setUser / setAdmin
    A->>R: replace(next || (admin ? '/admin' : '/space'))
  else 密码错误
    F-->>H: 200 {ok:false, remaining, requires_captcha}
    H-->>V: 展示错误条（不跳转、不触发 401 拦截）
  else 达到上限
    F-->>H: 429 {code:"RATE_LIMITED"} + lock_seconds
    V->>V: 按钮置灰倒计时
  end
```

### C. 上传（D2）

```mermaid
sequenceDiagram
  autonumber
  participant U as 用户
  participant V as DriveView
  participant X as XHR
  participant F as FastAPI
  participant S as file/permission/quota 服务
  U->>V: 选择文件
  V->>X: POST /api/files/upload (FormData)
  X->>F: multipart（Origin 同源）
  F->>S: _guard_owner(UPLOAD) → _guard_parent → storagesvc.read_upload
  alt 超限
    S-->>F: AppError(FILE_TOO_LARGE, 413)
    F-->>X: 413 JSON
    X-->>V: toast「单文件上限 10MB」
  else 配额满
    S-->>F: AppError(QUOTA_EXCEEDED, 409)
    F-->>X: 409 JSON
    X-->>V: toast + 高亮配额条
  else 成功
    S-->>F: node + quota
    F-->>X: 200 {node_id, name, size, size_text, quota}
    X-->>V: onprogress 结束 → 插入列表首行 + 更新配额条
  end
```

### D. 分享页提取码（`/s/:code`）

```mermaid
sequenceDiagram
  autonumber
  participant G as 外部访客
  participant V as ShareView
  participant F as FastAPI
  participant S as share 服务
  G->>F: GET /s/design-a7f3
  F-->>G: index.html（SPA fallback）
  V->>F: GET /api/share/design-a7f3
  F->>S: resolve(code) → 需要提取码且未授权
  F-->>V: {state:"gate", link, attempts_left, blocked}
  G->>V: 输入 4 位码
  V->>F: POST /api/share/design-a7f3/verify {access_code}
  F->>S: verify_code()（IP 限流 + 失败计数 + 渐进延迟）
  alt 正确
    F-->>V: 200 {ok:true} + Set-Cookie zs_share_<code>（30 分钟）
    V->>F: GET /api/share/design-a7f3（带 Cookie）
    F-->>V: {state:"browse", items[], can_download}
  else 错误
    F-->>V: 200 {ok:false, remaining}
    V->>V: 错误条 + 剩余次数递减；remaining=0 时按钮置灰
  end
  Note over V,F: 投递箱模式：state=deliver → POST /api/share/{code}/upload → 切 done
```

---

## 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v1.0 | 2026-11-08 | 初版：10 章完整迁移设计（12 个新端点 / 60 个前端文件 / 8 个批次） |
