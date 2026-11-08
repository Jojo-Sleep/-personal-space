# 知远空间（Personal Space）

个人空间网站演示版：**云盘 + 备忘录 + 共享协作 + 管理后台**，单进程 FastAPI 应用，
SSR + 原生 JS 岛屿，零外部服务（不需要 Docker / PostgreSQL / Redis / S3 / Celery）。

## 一条命令启动

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

或（不经过 uv 的依赖解析，断网可用）：

```powershell
uv run --no-project --python .venv/Scripts/python.exe -m uvicorn app.main:app --port 8000
```

打开 <http://127.0.0.1:8000/tokens> 可看到设计令牌总览页。

> 注意：本机 `python -m pip` 无网络，**不要使用 pip**。需要装包时用
> `uv pip install --python .venv/Scripts/python.exe <pkg>`。

## Vue 3 SPA（前端改造中）

前端已从「Jinja SSR + 原生 JS 岛屿」迁往 **Vite + Vue 3 + Vue Router + Pinia**，
代码在 `frontend/`，构建产物直接落到 `app/static/dist/`。

```powershell
cd frontend
npm run build          # 一次性构建 → ../app/static/dist（index.html + assets/*.js|css）
npm run watch          # 持续构建（改代码自动落 dist）
npm run dev            # 可选：5173 dev server + 代理到 8000（见下方"三条铁律"）
```

开发期的两种方式：

| 方式 | 命令 | 说明 |
|---|---|---|
| 推荐（快、可热更） | `npm run dev` + 另开终端起 8000 | 5173 提供页面，`/api` `/thumb` `/static` 反向代理到 8000 |
| 生产口径自检 | `npm run build` + `npm run preview` | 用构建产物验证，等价于 B7 之后的线上形态 |

> **B7 之前** `/space`、`/drive` 等路径仍由旧 SSR 路由提供（本轮不删旧代码），
> SPA 入口暂由 5173 承担；等 B7 删除 `web/` 并接上 `dist/index.html` 的 fallback 后，
> 即可只留 8000 单一来源（届时以 `npm run watch` 为主路径）。

**三条铁律（违反必出难查故障）**

1. **`vite.config.js` 的 `base` 与 `createWebHistory` 的 base 故意不一致**：
   `base` 只管资源（build 时 `/static/dist/`），路由 base 永远写死 `'/'`。
   若把 `import.meta.env.BASE_URL` 传给 `createWebHistory`，生产路由会变成
   `/static/dist/space`，**刷新即 404**。
2. **代理 `changeOrigin: false`**：`security.same_origin()` 比的是 `Origin` 的 host 与请求
   `Host`；改成 `true` 会让所有写请求（含登录 POST）403。
3. **`/api/*` 永不返回 3xx**：未登录 401 JSON、无权限 403 JSON、登录密码错 200 + `{ok:false}`。
   若 API 302 到登录页，`fetch` 会拿到 200 的 HTML → `response.json()` 解析失败 →
   表现为「登录后整站白屏」而网络面板全是 200。

**样式与格式化**

- `app/static/css/{tokens,app,admin}.css` **一行不改、不打包**，由 `frontend/index.html` 用绝对路径
  `<link>` 引入；`frontend/src/styles/spa.css` 只放 SPA 独有样式（首屏骨架、过渡、骨架条）。
- 前端**不做时间与体积格式化**：一律渲染后端给的 `*_text` 字段（`smart_time` / `file_time` /
  `used_text` / `expiry_text` …）。演示时钟锚定 `2026-10-18 17:00`，用 `new Date()` 算"3 分钟前"
  会得到真实时间，`328 / 12.4 GB / 下午好` 会全部对不上。
- 不引入 UI 组件库（Element Plus / Naive 等）：设计系统已手写好，再加一套会打架。

## 演示账号

| 账号 | 邮箱 | 说明 |
|---|---|---|
| `lin` | `lin@zhiyuan.dev` | 前台主用户（林知远），D1–D4 的当事人 |
| `chen` | `chen.shu@team.dev` | 设计共建 编辑 |
| `zhou` | `zhou.ye@team.dev` | 设计共建 编辑（配额 95%） |
| `li` | `li.yang@team.dev` | 设计共建 只读访客 |
| `admin` | `admin@zhiyuan.dev` | 后台超级管理员（齐活林） |
| `ops` | `ops@zhiyuan.dev` | 后台组管理员（运营小陈） |
| `auditor` | `auditor@zhiyuan.dev` | 后台只读审计员（审计老周） |

统一密码：`zhiyuan2026`（演示环境，仅本地使用）。

后台角色能力差异（`services/permission.ADMIN_CAPS`）：

| 能力 | superadmin | group_admin | readonly_auditor |
|---|---|---|---|
| 运营总览 / 用户与配额 / 内容审核 / 审计日志 只读 | ✅ | ✅ | ✅ |
| 配额与状态调整、审核决策 | ✅ | ✅ | ❌ 403 |
| 系统设置 | ✅ | ❌ | ❌ |
| 导出案件文件（CSV） | ✅ | ❌ | ❌ |
| 校验全链 | ✅ | ✅ | ✅ |

## 页面路由（17 条）

| # | 路由 | 页面 | 说明 |
|---|---|---|---|
| 1 | `GET /login` | 登录（纸间） | 失败计数 + 渐进延迟 + 人机验证 |
| 2 | `POST /login` | — | 成功 303 + 签名 Cookie |
| 3 | `POST /logout` | — | 撤销会话（`user_session.revoked`） |
| 4 | `GET /space` | D1 我的空间 | 问候 / 4 张统计卡 / 最近 7 条 / 今日待办 / 最近笔记 / 共享动态 |
| 5 | `GET /drive` | D2 云空间 | 面包屑 / 列表·网格 / 抽屉 / 上传下载 / 回收站 |
| 6 | `GET /notes` | D3 备忘录 | Markdown 渲染 / 1 秒自动保存 / 搜索 / 标签 |
| 7 | `GET /spaces` | D4 共享空间列表 | 4 个空间卡（成员数 / 配额） |
| 8 | `GET /spaces/{id}` | D4 空间详情 | 成员表 + 两张链接卡 + 归属说明 |
| 9 | `GET /s/{code}` | 公开分享页 | 四态：口令 gate / browse / deliver / done |
| 10 | `GET /tokens` | 设计令牌 | 8 色 + 2 加深 / 字体 / 圆角 / 间距 / 断点 / 组件 |
| 11 | `GET /admin` | G1 运营总览 | 4 KPI + 队列健康度 + 7 天柱状 + 3 条风险 + 4 队列 |
| 12 | `GET /admin/users` | G2 用户与配额 | chips + 表格 + 分页 + 配额计算规则 4 条 |
| 13 | `GET /admin/review` | G3 内容审核 | chips + 队列 + 批量条 + 右面板决策 |
| 14 | `GET /admin/review/{id}` | G5 移动审核 | 单列 520 卡片 + 2×2 动作 + 跳过 |
| 15 | `GET /admin/audit` | G4 审计日志 | 三档筛选 + 6 列表格 + 展开哈希 + 完整性卡 |
| 16 | `GET /admin/settings` | 系统设置 / 共享策略 | 仅超管可见系统设置 |
| 17 | `GET /healthz` | 健康检查 | 返回 `{status, db, seed_version}` |

配套 `/api/*`（统一 `{code,data,message}`）：文件增删改、笔记保存、空间成员、审核决策、
审计校验与导出（`POST /api/admin/audit/verify`、`GET /api/admin/audit/export.csv`）。

## 重置演示状态

```powershell
Remove-Item -Recurse -Force data
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

删掉 `data/` 后重启会自动重建目录、建表并重新注入种子；
不删库直接重启则**幂等跳过**（`app_meta.seed_version` 一致即不重复插入、不覆盖用户改动）。

种子体量：36 用户 / 4 空间 / 380 文件节点（328 个人 + 40 空间 + 12 回收站）/
96 笔记 / 17 审核 / 1,284 条哈希链审计 / 8 分享链接 / 26 统计快照 / 4 待办 / 44 动态 / 3 待发通知。

## 目录说明

```
app/
  main.py          create_app()：lifespan（建目录/建表/seed）、静态挂载、异常处理器、模板过滤器
  config.py        品牌常量、DB/存储路径、演示时钟（2026-10-18 17:00 +08:00）
  deps.py          依赖注入：get_db / current_user / require_user / current_admin / api_* / ctx() / render()
  security.py      argon2 密码哈希、会话签名、Cookie、同源校验、限流计数
  errors.py        AppError 及 404/403/422/409 子类
  db/              base（声明基类/演示时钟/dump_json）、session（WAL 引擎）、seed、seed_content
  models/          23 张表：user / note / file / space / share / ops / admin
  services/        quota（配额记账）、audit（哈希链 + G4 查询导出）、file / note / space /
                   share / permission / stats（D1 + G1）/ admin（G2）/ review（G3·G5）
  web/             （B7 待删）auth / dashboard / drive / notes / spaces / public / admin / review / audit
  api/             SPA 用 JSON 接口：auth（bootstrap/login/logout）/ misc（dashboard）/ file / note /
                   space / admin / share
  templates/       （B7 待删）base.html、admin/base.html、macros.html、tokens.html、各页面模板
  static/css/      tokens.css（唯一允许 HEX）、app.css、admin.css（全部 .admin-shell 作用域）
  static/js/       （B7 待删）shell.js、drive.js、notes.js、share.js、admin.js、review.js、audit.js
  static/dist/     Vite 构建产物（gitignore），入口 index.html + assets/
frontend/          Vue 3 SPA 源码（vite.config.js / index.html / src/{api,stores,components,layouts,router,styles,utils,views}）
data/              app.db（SQLite WAL）、files/（占位文件）、thumbs/、exports/
```

## 约定（必须遵守）

1. `app/static/css/tokens.css` 是**唯一**允许出现 HEX 色值的文件，其余 CSS 只能用 `var(--color-*)`。
2. `web/` 与 `api/` 不直接写 `session.add()` / `select()`，只调 `services/`。
3. 模板里不写业务数字（328 / 96 / 17 / 1,286 等），全部从上下文取或从 `stat_snapshot` 读。
4. 时间一律走演示时钟：`app_time()` 返回固定锚点，落库为 naive UTC，展示统一 `to_local()`（UTC+8）。
5. 模板过滤器：`|num`（千分位）、`|filesize`（12.4 GB）、`|dt`（2026-10-18 17:00）、
   `|clock`（17:02:11）、`|reltime`（12 分钟前）、`|smart`、`|filetime`、`|pct`。
6. 前端零 CDN；SPA 用 Vue 3 + Vite（不引 UI 组件库），旧原生 ES module 岛屿在 B7 前保留。
7. `?viewport=390` 走强制移动布局（`<html data-vp="390">` + `<body class="vp-mobile">` 双通道）；
   SPA 下由 `frontend/index.html` 内联脚本 + `router.afterEach` 两处同步。
8. `/api/*` **永不返回 3xx**：未登录 401、无权限 403、登录密码错 200 + `{ok:false}`。
   `deps.require_user` / `deps.current_admin` 只在页面路由上 302，内部已按 `request.url.path`
   兜底（`/api/` 前缀一律抛 401/403），即使误挂到 API 也不会退化成 302。

## 审计哈希链

`audit_log` 是 append-only 链：`hash = sha256(prev_hash + 规范化字段串)`，`seq=1` 的 `prev_hash`
为 64 个 `0`。业务写入时 `audit.append()` 与业务行**同事务**提交；`record_activity()`（活动流）
在业务提交后独立事务写入，失败不影响业务。`GET /admin/audit` 的「校验全链」会从 `seq=1`
重算全部哈希，任何删改都会在断裂位置报出 `broken_seq`。

## 设计令牌

色板 6 中性 + 2 信号（含加深变体 `#2E6B46` / `#8F5527`）、字体三段（标题/正文/元数据）、
间距基准 4、圆角 4 档（12/10/10/100）、三档断点（`<640` / `640–1023` / `≥1024`），
深浅两套令牌见 `app/static/css/tokens.css`；后台侧栏另用 `--color-admin-sidebar`（浅色 `#14161A`、深色 `#0B0D10`）。
