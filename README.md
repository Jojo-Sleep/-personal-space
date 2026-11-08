# 知远空间（Personal Space）

个人空间网站演示版：**云盘 + 备忘录 + 共享协作 + 管理后台**。

- **前端**：Vite + Vue 3 + Vue Router + Pinia（单页应用，源码在 `frontend/`）
- **后端**：FastAPI，纯 JSON API + 静态托管（不再渲染任何 HTML）
- **零外部服务**：不需要 Docker / PostgreSQL / Redis / S3 / Celery，`data/app.db`（SQLite）一把梭

## 一条命令启动（生产口径）

```powershell
cd frontend; npm ci; npm run build; cd ..
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

打开 <http://127.0.0.1:8000/> —— 后端把 `app/static/dist/index.html` 交给浏览器，前端路由接管全部页面。

> 首次跑必须 `npm run build`，否则页面路径会返回 **503 `APP_NOT_BUILT`**（提示"前端产物缺失"），
> 这是故意的：比"白屏 + 控制台一堆 404"好排查得多。

### 开发模式（单一来源 8000，推荐）

```powershell
# 终端 1：持续构建（改前端代码自动落 dist）
cd frontend; npm run watch

# 终端 2：后端
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

刷新 <http://127.0.0.1:8000/> 即可看到最新前端。
**为什么不再需要 5173**：`npm run watch` 的产物直接落在 `app/static/dist/`，`Origin === Host` 天然成立，
同源校验（`security.same_origin`）没有代理转发的不确定性；也不存在"改了前端但后端没重启"的错配。

> 仍保留 `npm run dev`（5173 + 代理到 8000）作为可选便利，但 `server.proxy` 里
> **三个代理必须 `changeOrigin: false`** —— 改成 `true` 会让 `Host` 变成 `127.0.0.1:8000`
> 而 `Origin` 还是 `localhost:5173`，导致**所有写操作 403（连登录都过不去）**。

> 注意：本机 `python -m pip` 无网络，**不要用 pip**。需要装包时用
> `uv pip install --python .venv/Scripts/python.exe <pkg>`。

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

## 页面路由（16 条，全部由 Vue Router 渲染）

| # | 路径 | 页面 | 说明 |
|---|---|---|---|
| 1 | `/login` | 登录（纸间） | 失败计数 + 渐进延迟 + 人机验证（L1 桌面 / L2 移动同组件） |
| 2 | `/` | 分流 | 已登录按角色去 `/admin` 或 `/space`，未登录去 `/login` |
| 3 | `/space` | D1 我的空间 | 问候 / 4 张统计卡 / 最近 7 条 / 今日待办 / 最近笔记 / 共享动态 |
| 4 | `/drive` | D2 云空间 | 面包屑 / 列表·网格 / 排序 / 详情抽屉 / 上传 / 回收站入口 |
| 5 | `/drive/trash` | D2 回收站 | 横幅 + 还原 / 彻底删除 / 清空 |
| 6 | `/notes` | D3 备忘录 | Markdown 渲染 / 1s 自动保存 + Ctrl/Cmd+S / 搜索 / 标签 |
| 7 | `/spaces` | D4 共享空间 | 4 个空间卡（成员数 / 配额 / 所有者） |
| 8 | `/spaces/{id}` | D4 空间详情 | 成员表（改角色 / 移除）+ 链接卡（停用/启用）+ 归属说明 |
| 9 | `/s/{code}` | 公开分享页 | 四态：gate / browse / deliver / done（免登录、noindex） |
| 10 | `/tokens` | 设计令牌 | 色板 / 字体 / 圆角 / 间距 / 断点 / 组件样例（视觉基线） |
| 11 | `/admin` | G1 运营总览 | 4 KPI + 队列健康度 + 7 天柱状 + 风险事件 + 队列待处理 |
| 12 | `/admin/users` | G2 用户与配额 | chips + 6 列表格 + 分页 + 配额计算规则 |
| 13 | `/admin/review` | G3 内容审核 | chips + 队列 + 多选批量条 + 右 420 决策面板 + `A/R/E/↑` 快捷键 |
| 14 | `/admin/review/{id}` | G5 移动审核 | 单列 520 卡片 + 2×2 动作 + 跳过 |
| 15 | `/admin/audit` | G4 审计日志 | 三档筛选 + 6 列表格（可展开哈希）+ 完整性卡 + 校验全链 + CSV 导出 |
| 16 | `/admin/settings` | 系统设置 / 共享策略 | 仅超管可见（非超管渲染"无权限"面板） |

**后端只保留三条非 JSON 路由**（`app/web/media.py`）：

| 路由 | 为什么留 |
|---|---|
| `GET /thumb/{node_id}` | SPA 的 `<img>` 直接引用；未登录 **401 JSON**、非成员 **404** |
| `GET /admin/audit/export.csv` | 流式 CSV（带 BOM），前端用 `<a download>` 触发 |
| `GET /favicon.ico` | 浏览器自动请求，302 到静态 SVG |

除此之外的页面路径统一由 `GET /{full_path:path}` 返回 `dist/index.html`；
`/api/*`、`/static/*`、带扩展名的路径**不会**被 fallback 吞掉（缺失即 404 JSON）。

## API 契约

全部返回 `{code, data, message}`：

- 成功 `HTTP 200 + code="OK"`
- 未登录 **401** `UNAUTHORIZED`（前端跳 `/login?next=`）
- 已登录无权限 **403** `FORBIDDEN`（前端 toast，不跳转）
- 入参错误 **422** `VALIDATION_ERROR`
- **`POST /api/auth/login` 密码错 → 200 + `{ok:false, remaining}`**（不是 401，否则会被 401 拦截器当成会话失效）

主要端点：`/api/bootstrap`、`/api/auth/{login,logout}`、`/api/dashboard`、`/api/files*`、`/api/notes*`、
`/api/spaces*`、`/api/review*`、`/api/audit`、`/api/admin/*`、`/api/share/{code}*`。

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
  main.py          create_app()：lifespan、静态挂载、JSON 异常处理、SPA fallback
  config.py        品牌常量、DB/存储路径、演示时钟（2026-10-18 17:00 +08:00）
  deps.py          get_db / current_user / media_user / resolve_theme（无模板上下文）
  security.py      argon2 密码哈希、会话签名、Cookie、同源校验、限流计数
  errors.py        AppError 及 404/403/422/409 子类
  db/              base（声明基类/演示时钟/dump_json）、session（WAL 引擎）、seed、seed_content
  models/          23 张表：user / note / file / space / share / ops / admin
  services/        quota / audit（哈希链）/ file / note / space / share / permission / stats / admin / review
  api/             SPA 用 JSON 接口：auth / misc / file / note / space / admin / share
  web/             media.py：缩略图 / 审计 CSV / favicon（仅此三条）
  static/css/      tokens.css（唯一允许 HEX）、app.css、admin.css（全部 .admin-shell 作用域）
  static/dist/     Vite 构建产物（gitignore）
frontend/          Vue 3 SPA：src/{api,stores,components,layouts,router,styles,utils,views}
data/              app.db（SQLite WAL）、files/、thumbs/、exports/
```

## 约定（必须遵守）

1. `app/static/css/tokens.css` 是**唯一**允许出现 HEX 色值的样式文件；`TokensView.vue` 是唯一允许出现 HEX 的页面。
2. `api/` 与 `web/` 不直接写 `session.add()` / `select()`，只调 `services/`。
3. 页面上不写业务数字：全部来自接口（`*_text` / `meta_line` / `stat_snapshot`）。
4. 时间一律走演示时钟：`app_time()` 返回固定锚点，落库为 naive UTC，展示统一 `to_local()`（UTC+8）；
   **前端不做任何时间/体积格式化**，只渲染后端给的字符串（否则 `328 / 12.4 GB / 下午好` 会全部对不上）。
5. 前端零 CDN、不引 UI 组件库：设计系统手写在三份 CSS 里，组件直接复用其类名。
6. `?viewport=390` 强制移动布局（`<html data-vp="390">` + `<body class="vp-mobile">` 双通道），
   SPA 下由 `frontend/index.html` 内联脚本 + `router.afterEach` 两处同步。
7. `/api/*` **永不返回 3xx**：未登录 401、无权限 403、登录密码错 200；媒体资源未登录也是 401。
8. SPA 的 URL 状态（`?note=`、`?tag=`、`?folder=`、`?panel=`、`?queue=`、`?item=`）一律 `router.replace`。

## 审计哈希链

`audit_log` 是 append-only 链：`hash = sha256(prev_hash + 规范化字段串)`，`seq=1` 的 `prev_hash`
为 64 个 `0`。业务写入时 `audit.append()` 与业务行**同事务**提交；`record_activity()`（活动流）
在业务提交后独立事务写入，失败不影响业务。`/admin/audit` 的「校验全链」会从 `seq=1`
重算全部哈希，任何删改都会在断裂位置报出 `broken_seq`。

## 设计令牌

色板 6 中性 + 2 信号（含加深变体 `#2E6B46` / `#8F5527`）、字体三段（标题/正文/元数据）、
间距基准 4、圆角 4 档（12/10/10/100）、三档断点（`<640` / `640–1023` / `≥1024`），
深浅两套令牌见 `app/static/css/tokens.css`；后台侧栏另用 `--color-admin-sidebar`（浅色 `#14161A`、深色 `#0B0D10`）。
