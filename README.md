# 知远空间（Personal Space）

个人空间网站演示版：**云盘 + 备忘录 + 共享协作 + 管理后台**。

- **前端**：Vite + Vue 3 + Vue Router + Pinia，独立构建、独立托管（源码在 `frontend/`）
- **后端**：FastAPI，**纯 JSON API** —— 不托管静态资源、不渲染任何 HTML
- **零外部服务**：不需要 PostgreSQL / Redis / S3 / Celery，`data/app.db`（SQLite）一把梭

## 前后端怎么分工

| | 前端 | 后端 |
|---|---|---|
| 源码 | `frontend/` | `app/` |
| 负责 | 全部页面、路由、样式 | `/api/*` JSON、缩略图、CSV 导出 |
| 开发端口 | 5173（Vite） | 8000（本地 uvicorn）/ 8010（容器） |
| 产物 | `frontend/dist/` | 无 |
| 静态托管 | 自己（Vite dev/preview / 任意静态服务器） | **不托管** |

浏览器只跟前端说话，前端把 `/api`、`/thumb` 代理给后端 —— 在浏览器眼里两者同源，
登录 Cookie（`zsid`）才能正常往返。后端对**任何非 API 路径**返回 404 JSON：
没有 SPA fallback，也没有 `/static` 挂载。

## 文档索引

| 文档 | 内容 |
|---|---|
| **`docs/06-API.md`** | **接口文档** —— 全部端点的路径、参数、返回字段、错误码、调试命令 |
| **`docs/07-CONFIG.md`** | **配置文档** —— 哪些能改（端口 / 品牌名 / 密钥 / 数据目录 / 演示时钟…）、改了会怎样、在哪个文件 |
| **`docs/08-ACCOUNTS-AND-DB.md`** | **账号与数据库** —— 36 个账号的密码与用途、23 张表的字段说明与建表理由、查库/重置命令 |
| **`docs/09-SHARED-SPACE-PLAN.md`** | **共享空间改造方案** —— 真实文件管理器 / 邀请链接 / 空间可见性 / 存储迁移的设计与验收 |
| **`docs/10-FILE-EXPLORER.md`** | **文件树与在线编辑** —— 树形浏览器、右栏预览、纯文本编辑（含 Office 生成）、删掉的区块与取舍 |
| `docs/01-PRD.md` / `02-ARCHITECTURE.md` | 需求与架构（历史报告，部分口径已被现架构取代） |
| `docs/03-QA-REPORT.md` / `05-QA-SPA-REPORT.md` | 两轮 QA 报告（历史） |
| `docs/04-VUE-MIGRATION.md` | SSR → Vue 3 SPA 的迁移设计（历史） |

## 启动

### 方式一 · 本地开发（推荐，两个终端）

```powershell
# 终端 1 · 后端（默认 8000，与 vite.config.js 的代理目标一致）
uv sync
uv run uvicorn app.main:app --reload

# 终端 2 · 前端
cd frontend; npm install; npm run dev
```

打开 <http://127.0.0.1:5173/>。

> ⚠️ **8000 上没有页面**，这是设计而不是故障：它是 API 服务，`/healthz` 验活、
> `/api/*` 是接口，访问 `/` 会拿到一段 `code: "API_ONLY"` 的 JSON 指路牌（不是 404，也不吐 HTML）。
> 页面永远在前端那个端口上。

### 方式二 · 本地预览生产产物（验证构建）

```powershell
# 终端 1 · 后端
uv run uvicorn app.main:app

# 终端 2 · 前端：构建 + 预览
cd frontend; npm run build; npm run preview
```

打开 <http://127.0.0.1:4173/>。`vite preview` 自带 SPA fallback 与 `/api` 反代
（见 `vite.config.js` 的 `preview.proxy`），形态与线上一致 —— 想确认"分离之后还能不能用"，
就跑这一步，比直接开 `dist/index.html` 靠谱（`file://` 下 Cookie 与路由都不工作）。

### 方式三 · 容器（只装后端 API，一个容器）

```powershell
docker compose -p zhiyuan-api up -d --build   # 构建 + 后台启动
docker compose -p zhiyuan-api ps              # 等 STATUS 变成 healthy（约 20–30 秒）
docker compose -p zhiyuan-api logs -f         # 看首启日志（建表 + seed 摘要）
```

容器 `zhiyuan-api` 发布 **8010**，里面只有一个 `uvicorn` 进程：

| 有 | 没有 |
|---|---|
| `app/`（Python 源码）+ 依赖 | Node / npm / `node_modules` |
| 数据库 + 上传文件（见下方两段挂载） | nginx、HTML、CSS、JS、`dist` |

数据分两处落盘（`docker-compose.yml`）—— 这个分工不是随手定的：

| 容器内 | 宿主机 | 类型 | 为什么 |
|---|---|---|---|
| `/app/data` | 命名卷 `zhiyuan-api-data` | named volume | SQLite 的 WAL 依赖共享内存映射，放 Windows 目录 bind mount 上会出现 `database is locked` |
| `/data-store` | `D:/store/zhiyuan` | bind mount | 只有这里会持续变大，放 D 盘不占 C 盘 |

镜像约 315 MB，非 root（uid 10001），内置 `HEALTHCHECK` 探 `/healthz`。
`.dockerignore` **整个排除 `frontend/`**，前端代码一个字节都进不去。

| 操作 | 命令 | 说明 |
|---|---|---|
| 停掉 / 重启 | `docker compose -p zhiyuan-api stop` / `start` | 数据在卷与 `D:/store` 里，不丢 |
| 重置演示数据 | `docker compose -p zhiyuan-api down -v && docker compose -p zhiyuan-api up -d` | `-v` 删卷，首启重新建表 + seed；`D:/store/zhiyuan` 里的文件需手工清 |
| 改会话密钥（**生产必须**） | 改 `docker-compose.yml` 的 `PS_SECRET_KEY` 后 `up -d` | 改完旧会话全失效 |
| 看数据落在哪 | `docker volume inspect zhiyuan-api-data` + `ls D:/store/zhiyuan` | 前者是库，后者是文件 |
| 换端口 | 改 `ports` 左边，如 `"8000:8000"` | 容器内 uvicorn 始终 8000，**只改左边** |

> **8000 与 8010 是两套数据，别串了**：本地 `uvicorn` 读 `data/app.db`，容器读命名卷。
> 两者可以同时开着（宿主端口不冲突），但 `vite.config.js` 的代理指 **8000**，
> 所以你从 5173 看到的是**本地库**；要验证容器就直连 `localhost:8010`。
>
> 容器只提供 API，**8010 上没有界面**：页面仍需前端 `npm run dev`（5173）或
> `npm run build && npm run preview`（4173）。想让页面连容器而不是本地进程，
> 把 `vite.config.js` 里 3 个 `target` 改成 `http://127.0.0.1:8010`（`server` 与 `preview` 各 3 处）。

> 依赖管理统一走 uv（`uv add` / `uv sync` / `uv pip install`），它走系统代理可正常联网；
> 本机 `python -m pip` 不通，**不要用 pip**。
> 环境变量走 `.env`（已被 gitignore，模板见 `.env.example`），键名加 `PS_` 前缀即可覆盖 `app/config.py` 的默认值。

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

## 页面路由（17 条，全部由 Vue Router 渲染）

| # | 路径 | 页面 | 说明 |
|---|---|---|---|
| 1 | `/login` | 登录（纸间） | 失败计数 + 渐进延迟 + 人机验证（L1 桌面 / L2 移动同组件） |
| 2 | `/` | 分流 | 已登录按角色去 `/admin` 或 `/space`，未登录去 `/login` |
| 3 | `/space` | D1 我的空间 | 问候 / 4 张统计卡 / 最近 7 条 / 今日待办 / 最近笔记 / 共享动态 |
| 4 | `/drive` | D2 云空间 | **文件树**（懒加载展开）+ 右栏预览 / 在线编辑 / 上传 / 新建 Word·Excel·PPT / 回收站入口 |
| 5 | `/drive/trash` | D2 回收站 | 横幅 + 还原 / 彻底删除 / 清空 |
| 6 | `/notes` | D3 备忘录 | Markdown 渲染 / 1s 自动保存 + Ctrl/Cmd+S / 搜索 / 标签 |
| 7 | `/spaces` | D4 共享空间 | **只列我参与的空间**（非成员看不到），可新建空间 |
| 8 | `/spaces/{id}` | D4 空间详情 | 三 tab：**文件**（同一个文件树，与云空间一致）/ 成员与权限 / 共享链接；非成员只显示"粘贴邀请链接" |
| 9 | `/join/{code}` | 邀请落地页 | 免登录可看空间名与角色；加入需登录，登录后自动回到本页 |
| 10 | `/s/{code}` | 公开分享页 | 四态：gate / browse / deliver / done（免登录、noindex） |
| 11 | `/tokens` | 设计令牌 | 色板 / 字体 / 圆角 / 间距 / 断点 / 组件样例（视觉基线） |
| 12 | `/admin` | G1 运营总览 | 4 KPI + 队列健康度 + 7 天柱状 + 风险事件 + 队列待处理 |
| 13 | `/admin/users` | G2 用户与配额 | chips + 6 列表格 + 分页 + 配额计算规则 |
| 14 | `/admin/review` | G3 内容审核 | chips + 队列 + 多选批量条 + 右 420 决策面板 + `A/R/E/↑` 快捷键 |
| 15 | `/admin/review/{id}` | G5 移动审核 | 单列 520 卡片 + 2×2 动作 + 跳过 |
| 16 | `/admin/audit` | G4 审计日志 | 三档筛选 + 6 列表格（可展开哈希）+ 完整性卡 + 校验全链 + CSV 导出 |
| 17 | `/admin/settings` | 系统设置 / 共享策略 | 仅超管可见（非超管渲染"无权限"面板） |

**后端只保留两条非 JSON 路由**（`app/web/media.py`）：

| 路由 | 为什么留 |
|---|---|
| `GET /thumb/{node_id}` | 页面里的 `<img>` 直接引用；未登录 **401 JSON**、非成员 **404** |
| `GET /admin/audit/export.csv` | 流式 CSV（带 BOM），前端用 `<a download>` 触发 |

除此之外，后端只认 `/api/*` 与 `/healthz`；其余路径（包括所有页面路径、`/static/*`、
`/favicon.ico`）一律 **404 JSON** —— 页面和图标都由前端产物自己提供。

## API 契约

全部返回 `{code, data, message}`：

- 成功 `HTTP 200 + code="OK"`
- 未登录 **401** `UNAUTHORIZED`（前端跳 `/login?next=`）
- 已登录无权限 **403** `FORBIDDEN`（前端 toast，不跳转）
- 入参错误 **422** `VALIDATION_ERROR`
- **`POST /api/auth/login` 密码错 → 200 + `{ok:false, remaining}`**（不是 401，否则会被 401 拦截器当成会话失效）

主要端点：`/api/bootstrap`、`/api/auth/{login,logout}`、`/api/me`、`/api/dashboard`、`/api/files*`、
`/api/notes*`、`/api/spaces*`（含 `/invites`）、`/api/join/{code}`、`/api/review*`、`/api/audit`、
`/api/admin/*`、`/api/share/{code}*`。

## 重置演示状态

```powershell
Remove-Item -Recurse -Force data
uv run uvicorn app.main:app
```

删掉 `data/` 后重启会自动重建目录、建表并重新注入种子；
不删库直接重启则**幂等跳过**（`app_meta.seed_version` 一致即不重复插入、不覆盖用户改动）。

容器里对应的是 `docker compose -p zhiyuan-api down -v && up -d`（删卷重建），
外加手工清 `D:/store/zhiyuan`（`down -v` 不会动 bind mount）。

种子体量：36 用户 / 4 空间 / 380 文件节点（328 个人 + 40 空间 + 12 回收站）/
96 笔记 / 17 审核 / 1,284 条哈希链审计 / 8 分享链接 / 26 统计快照 / 4 待办 / 44 动态 / 3 待发通知。
`space_invite`（邀请链接）初始为空 —— 由用户在"成员与权限"里现生成，所以不计入种子。

> 首启（真正注入种子那一次）会跑 `_assert_integrity()` 核对上面这组数字（含
> `live_bytes=13314004992`、`trash_bytes=1932735283`、节点 `368+12`），任一不符直接抛错、拒绝带病启动。
> 之后 `seed_version` 一致就整体跳过，**不再重算**——所以业务操作改出来的数据不会卡住重启。

## 目录说明

```
app/
  main.py          create_app()：lifespan、JSON 异常处理、路由挂载（无静态托管）
  config.py        品牌常量、DB/存储路径、演示时钟（2026-10-18 17:00 +08:00）
  deps.py          get_db / current_user / media_user / resolve_theme（无模板上下文）
  security.py      argon2 密码哈希、会话签名、Cookie、同源校验、限流计数
  errors.py        AppError 及 404/403/422/409 子类
  db/              base（声明基类/演示时钟/dump_json）、session（WAL 引擎）、seed、seed_content
  models/          24 张表：user / note / file / space（含 space_invite）/ share / ops / admin
  services/        quota / audit（哈希链）/ file / office（docx·xlsx·pptx 生成与抽取）/ note / space / share / permission / invite / stats / admin / review
  api/             JSON 接口：auth / misc / file / note / space（含邀请与 /join）/ admin / share
  web/             media.py：缩略图 + 审计 CSV（仅此两条非 JSON 端点）
frontend/          Vue 3 SPA（独立构建、独立部署）
  index.html       挂载点 + 首屏骨架；引 /css/*.css 与 /src/main.js
  vite.config.js   base '/'、outDir 'dist'、dev/preview 都反代 /api 与 /thumb（→ 8000）
  public/css/      tokens.css（唯一允许 HEX）、app.css、admin.css（全部 .admin-shell 作用域）
  public/          favicon.svg（原样拷进 dist）
  src/             api / stores / components / layouts / router / styles / utils / views
data/              本地开发的库与文件（app.db / files / thumbs / exports）；容器用的是命名卷 + D:/store
Dockerfile         单镜像：只有 Python 运行时 + app/，无 Node、无前端产物
docker-compose.yml 单服务 api（宿主 8010 → 容器 8000）+ 命名卷 zhiyuan-api-data + bind D:/store/zhiyuan
```

## 约定（必须遵守）

1. `frontend/public/css/tokens.css` 是**唯一**允许出现 HEX 色值的样式文件；`TokensView.vue` 是唯一允许出现 HEX 的页面。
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
深浅两套令牌见 `frontend/public/css/tokens.css`；后台侧栏另用 `--color-admin-sidebar`（浅色 `#14161A`、深色 `#0B0D10`）。
