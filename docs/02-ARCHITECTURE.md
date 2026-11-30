# 知远空间 · 系统架构设计与任务分解

| 项目 | 内容 |
|---|---|
| 产品 | 知远空间（Personal Space），项目代号 `personal_space` |
| 文档版本 | v1.0 |
| 上游输入 | `docs/01-PRD.md`（权威，821 行）、《个人空间网站_需求与技术选型调研报告.md》《个人空间网站_PythonWeb开发流程方案.md》（仅借用数据模型与设计点） |
| 下游读者 | 工程师（照此实现）、QA（照此验收） |
| 交付形态 | 单进程 FastAPI 单体应用，SSR + 原生 JS 岛屿，零外部服务，一条命令启动 |
| 文档边界 | 本文不含业务实现代码，只给结构、字段、签名、流程、约定与批次 |

---

## 1. 实现方案总览

### 1.1 架构形态

**一个 FastAPI 进程同时承担三件事：SSR 页面渲染、JSON 接口、静态资源托管。**

- **渲染层**：Jinja2 3.1.6 服务端渲染 16 个设计画面，路由层（`app/web/`）只做「取上下文 → 渲染模板」，不含业务规则；模板里禁止出现任何字面量数字。
- **接口层**：`app/api/` 提供 `/api/*` JSON 接口，只被「岛屿脚本」调用（文件管理器、笔记编辑器、审核队列、后台图表、应用外壳、分享页）。返回结构统一为 `{code, data, message}`。
- **领域层**：`app/services/` 十个服务承担全部业务规则（认证、存储、文件、笔记、配额、分享、权限、审核、审计、统计）。页面路由与 JSON 接口共用同一批服务函数，**这是保证「按钮隐藏」与「API 403」行为一致的关键**。
- **数据层**：SQLAlchemy 2.1 async + aiosqlite，单文件 `data/app.db`（WAL 模式），`create_all` 建表，无 Alembic。
- **前端**：手写三层 CSS（`tokens.css` 令牌 → `app.css` 前台组件 → `admin.css` 后台隔离）+ 原生 ES module（无打包、无 CDN、离线可用）。交互增强用「岛屿」：渐进增强，JS 失效时页面仍是完整可读的 SSR 页面。

一句话：**服务端是唯一真相源，JavaScript 只负责"少刷一次页"。**

### 1.2 架构分层与依赖方向

```
app/web/*  app/api/*        ← 表现层（只做参数校验 + 调服务 + 渲染/序列化）
      │
app/services/*             ← 领域层（唯一允许写业务规则的地方；权限判定在此收口）
      │
app/models/*  app/db/*     ← 数据层（ORM 实体 / 引擎与会话 / 建表 / 种子）
      │
app/config.py  app/security.py  app/deps.py   ← 横切（配置、哈希与签名、依赖注入）
```

反向依赖一律禁止：`services` 不得 import `web`/`api`，`models` 不得 import `services`。

### 1.3 「上游组件 → 演示版替身 → 保留接口」对照表

> 铁律：**每个替身都必须有一个真实的抽象接口，不允许出现"仅占位不工作"的空壳模块。**

| 上游组件（长期方案） | 演示版替身 | 保留的接口（签名级） | 取舍与理由 |
|---|---|---|---|
| PostgreSQL 16（JSONB / 递归 CTE / 行级权限） | SQLite 3（WAL）单文件 `data/app.db` | `app/db/session.py:get_session() -> AsyncIterator[AsyncSession]`；`app/db/base.py:Base`；JSON 字段统一存 `TEXT`（`json.dumps(ensure_ascii=False)`），读写由 `services/*` 里的 `dump_json/load_json` 承担 | 单进程演示，无需并发写。目录树仍用 `parent_id` 邻接表，面包屑用 **Python 侧循环上溯**（≤5 层）代替递归 CTE，避免 SQL 方言差异 |
| Redis（会话、限流、配额增量、队列缓存） | 进程内 `TTLCache`：`app/services/stats.py` 里的 `cache_get/cache_incr/cache_delete`（dict + 到期时间戳，容量上限 2048 键，LRU 淘汰） | `cache_get(key, default=None)` / `cache_incr(key, ttl) -> int` / `cache_delete(key)` | 登录失败计数、提取码尝试计数、KPI 聚合缓存三处使用。**会话不存内存**（否则重启即掉线、无法"踢下线"），见下行的 `user_session` 表 |
| Celery + Redis broker（缩略图、配额对账、邮件） | FastAPI `BackgroundTasks`（同进程、响应后执行）+ 请求时计算 | `storage.make_thumbnail(node_id)`、`quota.reconcile(owner_type, owner_id)`、`audit.enqueue_outbox(channel, to, subject, body)` | 单进程场景下 BackgroundTasks 已足够；对账改为「每次写操作后增量更新 + `/admin/users` 打开时对一次账」。**不留 Celery 兼容层**，因为它会诱导工程师引入进程 |
| S3 / MinIO 对象存储 | 本地目录 `data/files/{owner_type}/{owner_id}/{uuid}{ext}` | `class StorageService(Protocol)`：`save(stream, key) -> int`、`open(key) -> AsyncIterator[bytes]`、`delete(key)`、`exists(key) -> bool`、`sha256(key) -> str`；`LocalDiskStorage(STORAGE_DIR)` 为实现 | 服务层只依赖 Protocol，替换 S3 只需新增一个实现类；`file_node` 只存 `storage_key`，从不存绝对路径 |
| S3 预签名 URL 直传 / 直下载 | 应用中转：上传 `UploadFile` → 流式落盘；下载 `StreamingResponse` + `Content-Disposition` + `Accept-Ranges: bytes` | `file.stream_upload(...)` / `file.open_download(node_id) -> (filename, mime, size, iterator)` | 演示版文件都是元数据（仅 8 个真实占位文件），中转无性能问题；预签名语义用"一次性下载"等价 |
| PostgreSQL 全文检索（`tsvector` + 中文分词器） | **LIKE 子串匹配 + Python 侧打分排序**（标题命中权重 3.0、正文权重 1.0、标签 2.0；命中位置越靠前加分越多） | `services/file.py:search_nodes(owner_type, owner_id, q, limit=5)`、`services/note.py:search_notes(user_id, q, tag=None, limit=5)`、`services/note.py:tag_hits(user_id, q)`；三者在 `api/misc.py:GET /api/search` 内合并为 `{files, notes, tags}` | 数据量 328 文件 / 96 笔记，全表扫描 <10ms。**不用 FTS5**：其默认分词器不支持中文（`unicode61` 逐字切分召回噪音大），且离线环境无法装 jieba。保留 `search_*` 函数签名，未来换 FTS5 只改实现，不动调用方 |
| WORM 审计存储（S3 Object Lock / 数据库 `REVOKE UPDATE,DELETE`） | append-only 代码约定：`audit_log` 只有 INSERT 路径，模型层不提供 update/delete；`prev_hash → hash` SHA-256 链，`audit.verify_chain() -> tuple[bool, int\|None, int]` 全链校验 | `audit.append(actor, action, target, before, after, reason_code) -> AuditLog`、`audit.verify_chain() -> VerifyResult`、`audit.export_csv(filters) -> Iterator[str]` | 哈希链真实写入（PRD 明确"仅不做 WORM 存储"）；G4 的"校验全链"按钮返回真实结果 |
| OnlyOffice / Yjs 协同编辑 | 单机 Markdown 编辑：`markdown-it-py` 渲染正文（标题 H1、段落、`- [x]` 待办、\`\`\` fenced code） | `services/note.py:render_markdown(md) -> str` | PRD §3.2 明确不做 |
| WebSocket 站内通知 | 无；通知类动作写入 `outbox` 表，后台页脚显示"待发 3 条" | `audit.enqueue_outbox(...)` | 避免引入第二个进程/长连接 |
| 邮件 / 短信通道 | `outbox` 表（`status='queued'`） | 同上 | 后台页脚可见条数，满足"不发信但可审计" |
| Docker / docker-compose | `uv run` / `.venv` 直跑 | `pyproject.toml`（仅声明依赖与工具配置，不参与构建流程） | 见 §2 |

### 1.4 关键设计决策（工程师必读）

| 决策 | 结论 | 理由 |
|---|---|---|
| 会话 | **签名 Cookie 携带 `sid`，`sid` 落 `user_session` 表**（`itsdangerous.URLSafeTimedSerializer` 签名，`HttpOnly` + `SameSite=Lax`） | 纯签名 Cookie 无法"踢下线"、无法支持"记住这台设备 30 天"，而 G2 的 `···` 菜单要求"踢下线" |
| 演示时间 | **`DEMO_NOW = 2026-10-18 17:00+08:00` 固定锚点**，所有种子时间相对它生成；`app_time()` 在 `DEMO_MODE=True` 时返回它 | PRD 中"12 分钟前 / 今天 15:40 / 数据截至 17:00"必须逐字还原，真实时间会漂移导致截图对不上 |
| ID | 全部 `INTEGER` 自增（SQLite rowid）；仅 `user_session.id` 用 `secrets.token_urlsafe(24)` | 简化外键与调试；会话 ID 需要不可猜 |
| 密码哈希 | `argon2-cffi` `PasswordHasher`（argon2id，默认参数） | 已安装、已验证；PRD 要求强哈希 |
| 事务 | 一请求一 session；写操作包在 `async with session.begin():` | 避免半写状态 |
| 原子写库 + 埋点 | 每个写操作 service 在**事务内**写业务行，在 **commit 之后**写 `activity_log`（同一 session，另开事务提交一次） | 业务失败不应产生活动记录；活动记录失败不应回滚业务 |

---

## 2. 环境与运行

### 2.1 本机实测环境（照此写代码，不要照 PRD 的 3.13）

| 项 | 值 |
|---|---|
| Python | **3.12.13**，解释器 `.venv\Scripts\python.exe`（PRD 写的 3.13 与实际不符，代码只允许 3.12 可用语法） |
| 包管理 | `uv` 0.12.1；**`python -m pip` 无网络，禁止在任何文档/脚本/命令里用 pip** |
| 安装单个包 | `uv pip install --python .venv/Scripts/python.exe <pkg>` |
| 运行 | `uv run --no-project --python .venv/Scripts/python.exe -m uvicorn app.main:app --port 8000` |
| 或直接跑 | `.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000` |
| 端口 | `8000`（`127.0.0.1:8000`） |
| 数据目录 | `data/`（`app.db`、`app.db-wal`、`app.db-shm`、`files/`、`thumbs/`、`exports/`） |

> ⚠️ `uv run` 默认会尝试解析 `pyproject.toml` 的依赖（可能触发联网）。两条规避方案，README 里只写这两条：
> 1. `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000`（最稳，不经过 uv）
> 2. `uv run --no-project --python .venv/Scripts/python.exe -m uvicorn app.main:app --port 8000`
>
> 若一定要 `uv run uvicorn ...`，必须在 `pyproject.toml` 里加 `[tool.uv] offline = true`。

### 2.2 `pyproject.toml` 要点

```toml
[project]
name = "personal-space"
version = "1.0.0"
requires-python = ">=3.12"
dependencies = [
  "fastapi>=0.162,<0.163", "uvicorn>=0.54", "jinja2>=3.1,<3.2",
  "sqlalchemy>=2.1,<2.2", "aiosqlite>=0.22", "pydantic-settings>=2.16",
  "python-multipart", "argon2-cffi", "itsdangerous", "markdown-it-py",
]

[tool.uv]
offline = true          # 关键：断网环境下 uv 不得发起解析请求

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

### 2.3 启动行为（`app/main.py` 的 `lifespan`）

1. 确保 `data/`、`data/files/`、`data/thumbs/`、`data/exports/` 存在（`Path.mkdir(parents=True, exist_ok=True)`）。
2. `async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)`。
3. `await seed.ensure_seed(session)` —— 幂等：读取 `app_meta['seed_version']`，等于当前版本则跳过；否则**先校验表是否为空**，逐表 `if count == 0` 才插入，最后写 `seed_version`。**任何情况下不覆盖用户改动**（不 `DELETE`、不 `UPDATE` 已有行）。
4. `app.mount("/static", StaticFiles(directory="app/static"), name="static")`。
5. 注册异常处理器与路由。

### 2.4 重置演示状态

```powershell
Remove-Item -Recurse -Force data          # 删库 + 删文件
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000   # 重启自动重建 + 重新 seed
```

### 2.5 `.gitignore` 要点

```
.venv/
data/
__pycache__/
*.py[cod]
.pytest_cache/
*.db
*.db-wal
*.db-shm
docs/design-pages/    # 设计稿截图体积大，不入库（如需入库存 docs/design-pages/）
```

---

## 3. 目录结构与文件清单

**文件总数：73 个（我方产出）+ 2 个 `tests/` 占位（QA 负责）= 75 个**，落在 55–75 区间上限。模板用 `macros.html` 收敛通用片段（不建 `partials/` 目录），避免碎片化。

```
personal-space/
├── pyproject.toml                      依赖声明 + [tool.uv] offline + pytest 配置
├── README.md                           一条命令启动、演示账号、重置方法、目录说明
├── .gitignore                          忽略 .venv/ data/ 缓存与数据库文件
├── app/
│   ├── __init__.py                     包声明 + __version__
│   ├── main.py                         create_app()：lifespan(建表+seed+目录)、静态挂载、异常处理器、路由注册
│   ├── config.py                       pydantic-settings：APP_NAME/APP_NAME_LOGIN/APP_NAME_ADMIN/SECRET_KEY/DB_URL/STORAGE_DIR/UPLOAD_MAX_MB/DEMO_NOW/TZ_OFFSET/THEME_COOKIE/ICP_TEXT
│   ├── deps.py                         Jinja2Templates 实例 + 全部过滤器（bytes/count/pct/rel/dt/wait）+ 依赖注入 get_db/current_user/current_admin/require_* + ctx()（统一注入品牌常量、demo_badge、主题、flash、viewport）
│   ├── security.py                     argon2 哈希与校验、sid 签名/验签、Cookie 读写、Origin 同源校验、login 失败计数与渐进延迟、提取码限流
│   ├── db/
│   │   ├── __init__.py                 导出 engine/Base/get_session
│   │   ├── base.py                     DeclarativeBase、TimestampMixin、dump_json/load_json、app_time() 演示时钟
│   │   ├── session.py                  create_async_engine(aiosqlite, WAL, foreign_keys=ON)、async_sessionmaker(expire_on_commit=False)、get_session()
│   │   ├── seed.py                     ensure_seed()：幂等编排、逐表插入、容量/计数校准断言、哈希链串接
│   │   └── seed_content.py             逐字还原的长文案：D3 笔记正文、G4 八条审计、17 条审核条目、风险事件、队列文案
│   ├── models/
│   │   ├── __init__.py                 汇总导入全部模型（create_all 依赖）
│   │   ├── user.py                     User、UserSession、LoginLog
│   │   ├── note.py                     Notebook、Note、Tag、NoteTag
│   │   ├── file.py                     FileNode、QuotaUsage
│   │   ├── space.py                    Space、SpaceMember、Permission
│   │   ├── share.py                    ShareLink
│   │   ├── ops.py                      Todo、ActivityLog、StatSnapshot、Outbox、AppMeta
│   │   └── admin.py                    AdminUser、AuditLog、ReviewItem、RiskEvent、UserRiskStat
│   ├── services/
│   │   ├── __init__.py                 导出服务入口（便于 web/api 统一 import）
│   │   ├── auth.py                     login/logout/remember_device/失败计数/session 生命周期/踢下线
│   │   ├── storage.py                  StorageService Protocol + LocalDiskStorage + 缩略图生成（Pillow）+ 占位文件写出
│   │   ├── file.py                     目录树 CRUD、面包屑、列表/排序/过滤、上传、下载流、软删/还原/彻底删除、分享中判定
│   │   ├── note.py                     笔记 CRUD、自动保存、标签过滤、Markdown 渲染、搜索命中片段高亮
│   │   ├── quota.py                    增量记账、回收站占用、水位/颜色档位、对账、空间配额
│   │   ├── share.py                    链接创建/停用/校验链（状态→有效期→提取码→次数）、短码生成、投递箱上传
│   │   ├── permission.py               role→actions 位掩码、空间 ACL 收窄、require_space_action、require_node_action、后台角色判定
│   │   ├── review.py                   队列查询/计数/chips、单条决策、批量决策、跳过、SLA 与等待时长、上传者 90 天历史
│   │   ├── audit.py                    append(哈希链)、verify_chain、record_activity、enqueue_outbox、export_csv
│   │   ├── space_ops.py                空间生命周期：退出、转让所有权（含转出方退出）、解散（连文件/链接/邀请/配额账本）
│   │   └── stats.py                    KPI 快照读取、D1 概览聚合、7 天柱状、队列健康度、TTLCache（cache_get/set/incr）
│   ├── api/
│   │   ├── __init__.py                 APIRouter 汇总 + json_ok/json_err + 统一异常映射为 {code,data,message}
│   │   ├── misc.py                     /api/search、/api/prefs/theme、/api/placeholder、/api/todos、/healthz
│   │   ├── file.py                     文件/文件夹 CRUD、上传、下载、回收站
│   │   ├── note.py                     笔记列表/详情/新建/自动保存/删除
│   │   ├── space.py                    成员角色变更、移除成员、邀请、新建空间、共享链接增改、退出/转让/解散
│   │   └── admin.py                    后台：KPI 刷新、用户配额/状态、踢下线、审核决策/批量/跳过、审计校验/导出
│   ├── web/
│   │   ├── __init__.py                 页面路由汇总 + 统一 render 辅助（注入 shell 上下文）
│   │   ├── auth.py                     GET/POST /login、POST /logout、演示 Passkey/SSO 表单入口
│   │   ├── dashboard.py                GET /space（D1/M1）
│   │   ├── drive.py                    GET /drive、GET /drive/trash（D2/M2 及回收站变体）
│   │   ├── notes.py                    GET /notes（D3/M3）
│   │   ├── spaces.py                   GET /spaces、GET /spaces/{id}（D4/M4 + 列表变体）
│   │   ├── public.py                   GET/POST /s/{code}（公开分享页，17 号路由）+ GET /tokens（T1，纯静态）
│   │   ├── admin.py                    GET /admin、GET /admin/users、GET /admin/settings
│   │   ├── review.py                   GET /admin/review（G3）、GET /admin/review/{item_id}（G5）
│   │   └── audit.py                    GET /admin/audit（G4）
│   ├── templates/
│   │   ├── base.html                   <html data-theme> + head + flash + 占位说明层 + 页脚 ICP + 主题切换脚本引用
│   │   ├── macros.html                 全部复用宏：icon/avatar/badge/chip/card/table/progress/empty/flash/sidebar/topbar/mobile_tab/sort_link
│   │   ├── auth/login.html             L1（桌面 1/3+2/3）与 L2（移动拇指区）同模板，媒体查询切换
│   │   ├── space/index.html            D1/M1：欢迎行 + 4 统计卡 + 最近文件 7 + 待办 4 + 笔记 3 + 动态 3
│   │   ├── drive/index.html            D2/M2：面包屑 + 工具行 + 列表/网格 + 回收站变体 + 详情抽屉
│   │   ├── notes/index.html            D3/M3：左列表 + 右编辑器（含移动全屏编辑层）
│   │   ├── spaces/detail.html          D4/M4：空间卡 + 成员表 + 链接卡 + 归属说明卡（`space=None` 时为 /spaces 列表变体）
│   │   ├── share/view.html             /s/{code}：gate（提取码）/ browse（预览、下载）/ deliver（投递箱）/ done 四态同模板
│   │   ├── admin/base.html             后台外壳：墨黑侧栏 + 顶栏 + 分组导航（角色可见性控制）
│   │   ├── admin/dashboard.html        G1：4 KPI + 队列健康度 + 7 天柱状 + 风险事件 + 队列待处理
│   │   ├── admin/users.html            G2：chips + 6 列表格 + 分页 + 配额规则卡
│   │   ├── admin/review.html           G3：chips + 队列表 + 多选批量条 + 右 420 上下文面板
│   │   ├── admin/review_item.html      G5：移动单条卡片 + 屏底 2×2 动作 + 跳过
│   │   ├── admin/audit.html            G4：筛选 + 8 列事件流 + 行展开 before/after + 完整性卡
│   │   ├── tokens.html                 T1：色板/字体/圆角/间距/断点/组件样例，兼视觉回归基线
│   │   └── errors/error.html           403/404/500 统一错误页（code/title/desc/back_url）
│   └── static/
│       ├── css/tokens.css              全部设计令牌（:root + [data-theme=dark]），唯一允许出现 HEX 的文件
│       ├── css/app.css                 前台组件类 + 三档断点 + 强制移动覆盖块 .vp-mobile
│       ├── css/admin.css               后台样式，全部规则作用域限定在 .admin-shell 下
│       ├── js/shell.js                 主题切换、全局搜索（Ctrl K）、下拉菜单、占位说明层、flash 自动消失
│       ├── js/drive.js                 文件管理器岛屿：列表/网格切换、上传进度、详情抽屉、重命名/移动/删除/撤销、回收站
│       ├── js/notes.js                 笔记编辑器岛屿：1s 防抖自动保存、Ctrl+S、待办切换、搜索高亮、新建/删除
│       ├── js/review.js                审核队列岛屿：选中切换、理由码校验、决策提交、批量、快捷键 A/R/E/↑、面板切换
│       ├── js/admin.js                 后台岛屿：KPI 刷新、用户 chips/搜索、审计筛选与展开、校验全链、导出
│       └── js/share.js                 分享页岛屿：提取码提交、媒体揭示/隐藏、投递箱上传、复制链接
└── tests/                              （QA 负责创建，本次不产出）
    ├── conftest.py                     约定：pytest-asyncio auto、临时 DB_URL、app fixture、httpx.ASGITransport client
    └── test_smoke.py                   最小冒烟：登录 → /space 200 → 关键数字断言
```

**文件职责三条硬规则**
1. `tokens.css` 之外**任何 CSS 文件不得出现 HEX 色值**，只能 `var(--color-*)`。
2. `web/` 与 `api/` **不得出现 `session.add()` / `select()`**，只能调 `services`。
3. 模板**不得出现业务数字**（如 `17`、`1,286`、`328`），全部走上下文变量；唯一例外：KPI 卡的涨跌文案（如 `↑4.2% 较上周`）可来自 `stat_snapshot.delta_text`。

---

## 4. 数据模型

### 4.1 表清单总览（23 张表）

| # | 表名 | 域 | 职责 | 演示体量 |
|---|---|---|---|---|
| 1 | `user` | 账号 | 前台账号主体（含配额上限、状态、所属组） | 36 行（12 显式 + 24 分页补充） |
| 2 | `user_session` | 账号 | 会话（支持记住 30 天、踢下线） | 0–5 行 |
| 3 | `login_log` | 账号 | 每次登录尝试（成功/失败），供失败计数与 G2「最后登录」 | 40 行 |
| 4 | `notebook` | 内容 | 笔记分类（工作/读书/生活） | 4 行 |
| 5 | `note` | 内容 | 笔记主体（Markdown 源） | 96 行 |
| 6 | `tag` | 内容 | 标签 | 6 行 |
| 7 | `note_tag` | 内容 | 笔记-标签多对多 | ~150 行 |
| 8 | `todo` | 内容 | 首页今日待办 | 4 行 |
| 9 | `file_node` | 文件 | 文件/文件夹统一节点（三种空间的地基） | 340 行（328 未删 + 12 回收站） |
| 10 | `quota_usage` | 文件 | 配额账本（个人 + 空间） | 40 行 |
| 11 | `space` | 空间 | 共享空间 | 4 行 |
| 12 | `space_member` | 空间 | 成员与角色 | 16 行（含影子成员） |
| 13 | `permission` | 空间 | 空间级/节点级 ACL（收窄用） | 4–8 行 |
| 14 | `share_link` | 分享 | 对外分享链接 | 8 行 |
| 15 | `activity_log` | 运营 | 活动流（D1 共享动态 + 审计辅助） | 44 行 |
| 16 | `stat_snapshot` | 运营 | 统计口径快照（KPI/counts/7 天柱状） | ~24 行 |
| 17 | `risk_event` | 运营 | 风险事件（G1） | 3 行 |
| 18 | `review_item` | 后台 | 审核条目 | 17 行 |
| 19 | `user_risk_stat` | 后台 | 上传者 90 天历史统计 | 12 行 |
| 20 | `audit_log` | 后台 | append-only 审计（哈希链） | 1284 行 |
| 21 | `admin_user` | 后台 | 后台身份（独立建模，不复用前台角色） | 3 行 |
| 22 | `outbox` | 运营 | 通知/邮件发件箱（不发信，只落表） | 3 行 |
| 23 | `app_meta` | 系统 | 键值元信息（`seed_version`、`demo_anchor`） | 2 行 |

### 4.2 字段定义

> 约定：所有时间列为 `DATETIME`，**存 UTC**（`datetime.now(timezone.utc)`）；展示固定 `UTC+8`（见 §11.1）。所有布尔列 `BOOLEAN NOT NULL DEFAULT 0/1`。

#### 4.2.1 账号与认证

**`user`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK 自增 | |
| `username` | VARCHAR(32) | NOT NULL, UNIQUE | 不可改，登录可用 |
| `email` | VARCHAR(160) | NOT NULL, UNIQUE | 登录主标识 |
| `password_hash` | VARCHAR(255) | NOT NULL | argon2id |
| `display_name` | VARCHAR(64) | NOT NULL | 林知远 / 陈舒 … |
| `avatar_color` | VARCHAR(7) | NOT NULL DEFAULT `#14161A` | 头像色块（首字母） |
| `quota_bytes` | BIGINT | NOT NULL DEFAULT 21474836480 | 默认 20 GiB |
| `group_name` | VARCHAR(64) | NULL | G2「所属组」：设计共建 / 低额配额 / 只读访客 / — |
| `status` | VARCHAR(16) | NOT NULL DEFAULT 'active', idx | `active` / `disabled` |
| `theme` | VARCHAR(8) | NOT NULL DEFAULT 'light' | `light` / `dark`（Cookie 为主，此处为服务端兜底） |
| `last_login_at` | DATETIME | NULL | 冗余，来源 `login_log` |
| `created_at` / `updated_at` | DATETIME | NOT NULL | |

**`user_session`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | VARCHAR(48) | PK | `secrets.token_urlsafe(24)` |
| `user_id` | INTEGER | FK→user.id, NOT NULL, idx | |
| `remember` | BOOLEAN | NOT NULL DEFAULT 0 | 记住 30 天 |
| `expires_at` | DATETIME | NOT NULL | 7 天 / 30 天 |
| `revoked_at` | DATETIME | NULL | 踢下线时写入 |
| `ip` / `user_agent` | VARCHAR(45) / VARCHAR(255) | NULL | 新设备判定用 |
| `created_at` | DATETIME | NOT NULL | |

**`login_log`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `user_id` | INTEGER | FK→user.id, NULL | 邮箱不存在时为空 |
| `email_input` | VARCHAR(160) | NOT NULL, idx(`email_input`,`created_at`) | 失败计数按输入邮箱聚合 |
| `success` | BOOLEAN | NOT NULL | |
| `ip` / `user_agent` | VARCHAR | NULL | |
| `created_at` | DATETIME | NOT NULL, idx | |

#### 4.2.2 笔记与待办

**`notebook`**：`id` PK / `user_id` FK idx / `name` VARCHAR(32) / `sort_order` INT / `created_at`
**`note`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `user_id` | INTEGER | FK, NOT NULL, idx(`user_id`,`deleted_at`,`updated_at`) | 个人私有，无私空间 |
| `notebook_id` | INTEGER | FK→notebook.id, NULL | |
| `title` | VARCHAR(200) | NOT NULL DEFAULT '无标题笔记' | |
| `content_md` | TEXT | NOT NULL DEFAULT '' | Markdown 源；HTML 由 `render_markdown` 生成，**不落库** |
| `excerpt` | VARCHAR(300) | NOT NULL DEFAULT '' | 列表两行摘要（保存时截取） |
| `word_count` | INTEGER | NOT NULL DEFAULT 0 | 中文按字符数计 |
| `deleted_at` | DATETIME | NULL | 软删即回收站 |
| `created_at` / `updated_at` | DATETIME | NOT NULL | |

**`tag`**：`id` PK / `user_id` FK, UNIQUE(`user_id`,`name`) / `name` VARCHAR(32)
**`note_tag`**：`note_id` FK PK / `tag_id` FK PK（复合主键）
**`todo`**：`id` PK / `user_id` FK idx / `title` VARCHAR(200) / `done` BOOLEAN idx / `sort_order` INT / `due_date` DATE NULL / `completed_at` NULL / `created_at`

#### 4.2.3 文件与配额

**`file_node`**（核心表）

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `owner_type` | VARCHAR(8) | NOT NULL, idx(`owner_type`,`owner_id`,`parent_id`,`deleted_at`) | `user` / `space` |
| `owner_id` | INTEGER | NOT NULL | user.id 或 space.id（应用层保证，不加跨表 FK） |
| `parent_id` | INTEGER | FK→file_node.id, NULL | NULL = 根目录 |
| `is_dir` | BOOLEAN | NOT NULL DEFAULT 0 | |
| `name` | VARCHAR(255) | NOT NULL | 同父下唯一由 service 校验 |
| `mime` | VARCHAR(128) | NOT NULL DEFAULT 'application/octet-stream' | |
| `size` | BIGINT | NOT NULL DEFAULT 0 | 仅文件有效；**文件夹为子树合计大小**（冗余，供列表显示） |
| `sha256` | CHAR(64) | NULL, idx(`owner_type`,`owner_id`,`sha256`) | 秒传索引预留，本期只写不算 |
| `storage_key` | VARCHAR(255) | NULL | `u{uid}/{uuid}.{ext}`；演示元数据文件为 NULL |
| `thumb_key` | VARCHAR(255) | NULL | 缩略图相对路径 |
| `image_w` / `image_h` | INTEGER | NULL | 抽屉里 `2400×1600` |
| `is_shared` | BOOLEAN | NOT NULL DEFAULT 0 | 列表「共享中 / 仅自己」 |
| `shared_label` | VARCHAR(64) | NULL | `设计共建 · 5 人` |
| `deleted_at` | DATETIME | NULL, idx | 软删 = 回收站 |
| `deleted_from` | VARCHAR(255) | NULL | 回收站「原位置」 |
| `created_by` | INTEGER | FK→user.id | 谁上传（决定配额归属） |
| `created_at` / `updated_at` | DATETIME | NOT NULL | |

**`quota_usage`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `owner_type` | VARCHAR(8) | NOT NULL, UNIQUE(`owner_type`,`owner_id`) | |
| `owner_id` | INTEGER | NOT NULL | |
| `used_bytes` | BIGINT | NOT NULL DEFAULT 0 | **含回收站**（PRD 规则 3） |
| `trash_bytes` | BIGINT | NOT NULL DEFAULT 0 | 回收站占用（横幅 `仍占用配额 1.8 GB`） |
| `file_count` | INTEGER | NOT NULL DEFAULT 0 | 未删除文件数 |
| `folder_count` | INTEGER | NOT NULL DEFAULT 0 | |
| `capacity_bytes` | BIGINT | NOT NULL | 个人取 `user.quota_bytes`，空间取 `space.quota_bytes` |
| `reconciled_at` | DATETIME | NOT NULL | 对账时间 |

#### 4.2.4 空间与权限

**`space`**：`id` PK / `name` VARCHAR(64) / `description` TEXT / `owner_id` FK→user.id / `quota_bytes` BIGINT / `used_bytes` BIGINT / `member_count` INT / `status` VARCHAR(16) `active`/`archived` / `created_at`
**`space_member`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `space_id` | INTEGER | FK, NOT NULL, UNIQUE(`space_id`,`user_id`) | |
| `user_id` | INTEGER | FK, NOT NULL | |
| `role` | VARCHAR(16) | NOT NULL | `owner` / `admin` / `editor` / `viewer` |
| `is_shadow` | BOOLEAN | NOT NULL DEFAULT 0 | 影子成员（撑 `7 名成员` 中不可点击的 3 人） |
| `invited_by` | INTEGER | NULL | |
| `joined_at` | DATETIME | NOT NULL | 表格「加入时间」 |

**`permission`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `space_id` | INTEGER | FK, NOT NULL, idx | |
| `node_id` | INTEGER | FK→file_node.id, NULL | NULL = 空间级 |
| `subject_type` | VARCHAR(8) | NOT NULL | `role` / `user` |
| `subject_key` | VARCHAR(32) | NOT NULL | 角色名或 user.id 字符串 |
| `actions` | INTEGER | NOT NULL | 位掩码，**只能收窄**（见 §5） |
| `created_at` | DATETIME | NOT NULL | |

#### 4.2.5 分享

**`share_link`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `code` | VARCHAR(32) | NOT NULL, UNIQUE | `design-a7f3`、`hw-3k9d` |
| `title` | VARCHAR(120) | NOT NULL | `设计共建 · 只读分享`、`作业投递箱` |
| `space_id` | INTEGER | FK, NULL, idx | 空间分享 |
| `node_id` | INTEGER | FK→file_node.id, NULL | 单文件/文件夹分享 |
| `created_by` | INTEGER | FK→user.id | |
| `mode` | VARCHAR(12) | NOT NULL | `preview`（仅预览）/ `download`（可下载）/ `upload`（投递箱） |
| `need_code` | BOOLEAN | NOT NULL DEFAULT 0 | |
| `access_code` | VARCHAR(12) | NULL | **演示版明文存储**（设置层需回显「提取码」），生产须改为 argon2 哈希——已在 §12 登记 |
| `expires_at` | DATETIME | NULL | NULL = 不限期 |
| `max_downloads` | INTEGER | NULL | 次数校验 |
| `download_count` | INTEGER | NOT NULL DEFAULT 0 | |
| `access_count` | INTEGER | NOT NULL DEFAULT 0 | |
| `status` | VARCHAR(12) | NOT NULL DEFAULT 'active', idx | `active` / `disabled` / `expired`（过期由请求时计算，不回写除状态外字段） |
| `last_access_at` | DATETIME | NULL | |
| `created_at` | DATETIME | NOT NULL | |

#### 4.2.6 运营与统计

**`activity_log`**：`id` PK / `space_id` NULL idx / `actor_id` NULL / `actor_name` VARCHAR(64) 快照 / `action` VARCHAR(48)（`FILE_UPLOAD`/`FILE_DELETE`/`NOTE_UPDATE`/`MEMBER_ROLE_CHANGED`/`SHARE_CREATED`/`PLACEHOLDER_CLICKED`/`TODO_TOGGLED`…）/ `target_type` VARCHAR(24) / `target_id` INTEGER NULL / `title` VARCHAR(200) / `detail` TEXT(JSON) / `created_at` idx
**`stat_snapshot`**：`key` VARCHAR(48) PK / `value_num` BIGINT NULL / `value_text` VARCHAR(64) NULL / `delta_text` VARCHAR(32) NULL / `unit` VARCHAR(16) NULL / `captured_at` DATETIME
> 键清单（seed 固定）：`active_users`(1286) `active_users_delta`(↑4.2% 较上周) `files_total`(84532) `files_total_delta`(↑1.1%) `storage_used_text`(1.42 TB) `storage_pct`(71) `storage_delta`(↑8.6% 需扩容评估) `pending_reports`(17) `pending_delta`(↓32% 今日已处理 214) `processed_today`(214) `sla_rate`(96.2) `avg_first_review_min`(24) `sla_risk_count`(3) `queue_depth_ip`(8) `queue_depth_report`(5) `queue_depth_machine`(3) `queue_depth_appeal`(1) `queue_sla_ip`(1h12m) `queue_sla_report`(2h40m) `queue_sla_machine`(3h05m) `queue_sla_appeal`(5h30m) `chart_7d`(`214,186,203,241,198,176,214`) `snapshot_at`(2026-10-18 17:00)
**`risk_event`**：`id` / `level`(`high`/`medium`/`low`) / `title` VARCHAR(120) / `detail` VARCHAR(300) / `suggestion` VARCHAR(300) / `related_url` VARCHAR(200) NULL / `occurred_at` DATETIME
**`outbox`**：`id` / `channel`(`email`/`sms`) / `to_addr` / `subject` VARCHAR(200) / `body` TEXT / `status`(`queued`/`sent_placeholder`) / `created_at` / `sent_at` NULL，idx(`status`)
**`app_meta`**：`key` VARCHAR(48) PK / `value` TEXT / `updated_at`

#### 4.2.7 后台与合规

**`admin_user`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `user_id` | INTEGER | FK→user.id, UNIQUE | 复用前台账号做认证 |
| `role` | VARCHAR(20) | NOT NULL | `superadmin` / `group_admin` / `readonly_auditor` |
| `group_name` | VARCHAR(64) | NULL | 组管理员的数据范围 |
| `last_login_at` | DATETIME | NULL | |
| `created_at` | DATETIME | NOT NULL | |

**`audit_log`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `seq` | INTEGER | NOT NULL, UNIQUE | 链序号 1..N |
| `actor_id` | INTEGER | NULL | 系统动作为 NULL |
| `actor_name` / `actor_role` | VARCHAR(64) / VARCHAR(24) | NOT NULL | 快照，防改名影响历史 |
| `action` | VARCHAR(48) | NOT NULL, idx | `CONTENT_FLAGGED` / `DECISION_APPLIED` / `LINK_THROTTLED` / `UPLOAD_SUSPENDED` / `LOGIN_NEW_DEVICE` / `USER_DISABLED` / `SPACE_OWNER_CHANGED` / `QUOTA_CHANGED` / `AUDIT_EXPORTED` …（12 种） |
| `target_type` / `target_id` / `target_label` | VARCHAR(24) / INTEGER NULL / VARCHAR(200) | | 「对象」列 |
| `status_before` / `status_after` | VARCHAR(32) | NULL | 「待审 → 已删除」 |
| `reason_code` | VARCHAR(16) | NULL, idx | `IP.3` `OPS.2` `QUOTA.9` `AUTH.4` `ABUSE.1` `OWN.1` `PLAN.2` |
| `before_json` / `after_json` | TEXT | NULL | JSON 文本，行展开显示 |
| `prev_hash` | CHAR(64) | NOT NULL | 首行为 64 个 `0` |
| `hash` | CHAR(64) | NOT NULL | `sha256(prev_hash + 规范化字段串)` |
| `created_at` | DATETIME | NOT NULL, idx | |

**`review_item`**

| 字段 | 类型 | 约束 / 索引 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | |
| `queue` | VARCHAR(12) | NOT NULL, idx(`queue`,`status`) | `ip`（涉嫌侵权）/ `report`（用户举报）/ `machine`（机器标记）/ `appeal`（申诉复核） |
| `file_name` | VARCHAR(200) | NOT NULL | |
| `mime` / `size_bytes` | VARCHAR(128) / BIGINT | | `PDF 文档 18.4 MB` |
| `owner_label` | VARCHAR(64) | NOT NULL | `设计共建` / `个人空间` / `作业投递箱` |
| `uploader_id` | INTEGER | FK, NULL | 匿名投递为空 |
| `uploader_label` | VARCHAR(64) | NOT NULL | `王砚` / `匿名` |
| `signals` | TEXT | NOT NULL | JSON 数组：`["被举报 2 次","侵权相似度 87% · 对比外部素材库","来源 · 版权方投诉工单 #4417"]` |
| `risk_score` | FLOAT | NULL | `0.72` |
| `source` | VARCHAR(120) | NULL | 工单号 / 举报来源 |
| `content_excerpt` | TEXT | NOT NULL | 内容快照 200 字 |
| `wait_started_at` | DATETIME | NOT NULL, idx(`status`,`wait_started_at`) | 等待时长由请求时计算 |
| `status` | VARCHAR(16) | NOT NULL DEFAULT 'pending' | `pending` / `approved` / `restricted` / `removed` / `escalated` |
| `reason_code` / `note` | VARCHAR(16) / VARCHAR(500) | NULL | |
| `decided_by` / `decided_at` | INTEGER / DATETIME | NULL | |
| `hide_media` | BOOLEAN | NOT NULL DEFAULT 1 | 默认模糊 |
| `created_at` | DATETIME | NOT NULL | |

**`user_risk_stat`**：`user_id` INTEGER PK FK / `warnings` INT / `removed` INT / `appeal_revoke_rate` FLOAT / `history_note` VARCHAR(120)（`此前无同类违规 · 系统建议：转人工复核`）/ `updated_at`

### 4.3 枚举值汇总（应用层强制，用 `str` + Python 常量，不建 CHECK）

| 枚举 | 取值 |
|---|---|
| `owner_type` | `user` / `space` |
| `space_member.role` | `owner` / `admin` / `editor` / `viewer` |
| `admin_user.role` | `superadmin` / `group_admin` / `readonly_auditor` |
| `share_link.mode` | `preview` / `download` / `upload` |
| `share_link.status` | `active` / `disabled` / `expired` |
| `review_item.queue` | `ip` / `report` / `machine` / `appeal` |
| `review_item.status` | `pending` / `approved` / `restricted` / `removed` / `escalated` |
| `user.status` | `active` / `disabled` |
| `risk_event.level` | `high` / `medium` / `low` |
| 审核动作 → 状态 | `approve`→`approved`；`restrict`→`restricted`；`delete`→`removed`；`escalate`→`escalated` |
| 理由码 | `IP.1 IP.2 IP.3`（侵权）/ `ABUSE.1 ABUSE.2`（滥用）/ `QUOTA.9`（配额）/ `AUTH.4`（认证）/ `OPS.2`（运营）/ `OWN.1`（所有权）/ `PLAN.2`（套餐）/ `COMM.1`（涉密内容） |

### 4.4 关系图

```mermaid
erDiagram
    USER ||--o{ USER_SESSION : "拥有"
    USER ||--o{ LOGIN_LOG : "登录尝试"
    USER ||--o{ NOTEBOOK : "笔记本"
    USER ||--o{ NOTE : "撰写"
    USER ||--o{ TODO : "待办"
    USER ||--o{ FILE_NODE : "上传人"
    USER ||--o| ADMIN_USER : "后台身份"
    USER ||--o{ SPACE_MEMBER : "加入"
    USER ||--o{ SPACE : "拥有"
    USER ||--o| USER_RISK_STAT : "90天历史"
    NOTEBOOK ||--o{ NOTE : "归类"
    NOTE ||--o{ NOTE_TAG : "关联"
    TAG ||--o{ NOTE_TAG : "被引用"
    FILE_NODE ||--o{ FILE_NODE : "parent_id"
    FILE_NODE ||--o{ SHARE_LINK : "分享对象"
    SPACE ||--o{ SPACE_MEMBER : "成员"
    SPACE ||--o{ FILE_NODE : "owner_type=space"
    SPACE ||--o{ PERMISSION : "授权"
    SPACE ||--o{ SHARE_LINK : "空间分享"
    SPACE ||--o{ ACTIVITY_LOG : "空间动态"
    ADMIN_USER ||--o{ AUDIT_LOG : "执行"
    ADMIN_USER ||--o{ REVIEW_ITEM : "决策"
    USER_RISK_STAT ||--o{ REVIEW_ITEM : "上传者历史"
    REVIEW_ITEM ||--o{ AUDIT_LOG : "决策留痕"

    USER {
        int id PK
        string username UK
        string email UK
        string password_hash
        string display_name
        bigint quota_bytes
        string status
    }
    FILE_NODE {
        int id PK
        string owner_type
        int owner_id
        int parent_id FK
        bool is_dir
        string name
        bigint size
        bool is_shared
        datetime deleted_at
    }
    SPACE {
        int id PK
        string name
        int owner_id FK
        bigint quota_bytes
        bigint used_bytes
    }
    SPACE_MEMBER {
        int id PK
        int space_id FK
        int user_id FK
        string role
    }
    PERMISSION {
        int id PK
        int space_id FK
        int node_id FK
        string subject_type
        string subject_key
        int actions
    }
    SHARE_LINK {
        int id PK
        string code UK
        string mode
        bool need_code
        datetime expires_at
        string status
    }
    REVIEW_ITEM {
        int id PK
        string queue
        string file_name
        int uploader_id FK
        float risk_score
        string status
        string reason_code
    }
    AUDIT_LOG {
        int id PK
        int seq UK
        string action
        string reason_code
        string prev_hash
        string hash
    }
    STAT_SNAPSHOT {
        string key PK
        bigint value_num
        string value_text
    }
```

---

### 4.5 服务层接口与类图（工程师按签名实现，返回类型用 dataclass/TypedDict）

> 命名约定：所有服务函数**第一个参数是 `db: AsyncSession`**（除纯函数），写操作自行开事务；权限判定不接受"布尔参数"，只接受位掩码 action。

```mermaid
classDiagram
    direction LR

    class AuthService {
        +login(db, email, password, request, remember, mode) LoginResult
        +logout(db, sid) None
        +resolve_session(db, sid) UserSession
        +failure_count(db, email) int
        +kick_user(db, user_id) int
        +hash_password(raw) str
        +verify_password(raw, hash) bool
    }
    class StorageService {
        <<protocol>>
        +save(stream, key) int
        +open(key) AsyncIterator
        +delete(key) None
        +exists(key) bool
        +sha256(key) str
    }
    class LocalDiskStorage {
        +__init__(root)
        +make_thumbnail(src_key, dst_key, max_h) tuple
    }
    class FileService {
        +list_dir(db, owner_type, owner_id, parent_id, sort, q, type_) DirView
        +breadcrumb(db, node) list
        +upload(db, owner_type, owner_id, parent_id, filename, stream, created_by) FileNode
        +create_folder(db, owner_type, owner_id, parent_id, name) FileNode
        +rename(db, node, name) None
        +move(db, node, parent_id) None
        +soft_delete(db, node) None
        +restore(db, node) None
        +purge(db, node) int
        +open_download(db, node_id) DownloadStream
        +search_nodes(db, owner_type, owner_id, q, limit) list
    }
    class NoteService {
        +list_notes(db, user_id, tag, q, page) NoteList
        +get_note(db, user_id, note_id) Note
        +create_note(db, user_id, title) Note
        +save_note(db, user_id, note_id, title, content_md) SaveResult
        +delete_note(db, user_id, note_id) None
        +render_markdown(md) str
        +search_notes(db, user_id, q, tag, limit) list
        +counts_by_tag(db, user_id) dict
    }
    class QuotaService {
        +account(db, owner_type, owner_id) QuotaView
        +add(db, owner_type, owner_id, delta_bytes, file_delta) QuotaView
        +ensure_capacity(db, owner_type, owner_id, size) None
        +reconcile(db, owner_type, owner_id) QuotaView
        +level(pct) str
    }
    class ShareService {
        +create(db, created_by, space_id, node_id, title, mode, expires_in, need_code, access_code) ShareLink
        +resolve(db, code) ShareLink
        +verify_code(db, link, submitted, client_key) bool
        +touch(db, link) None
        +set_status(db, link, status) None
        +deliver_upload(db, link, filename, stream) FileNode
        +short_url(code) str
    }
    class PermissionService {
        +ROLE_MASK dict
        +effective_mask(db, node, user) int
        +require_node(db, node_id, user, action) FileNode
        +space_role(db, space_id, user_id) str
        +admin_caps(admin) set
        +assert_admin(admin, cap) None
    }
    class ReviewService {
        +queue(db, queue, q_text) ReviewQueue
        +get_item(db, item_id) ReviewDetail
        +decide(db, item_id, action, reason_code, note, admin) DecideResult
        +decide_batch(db, ids, action, reason_code, admin) BatchResult
        +skip(db, item_id) SkipResult
        +wait_minutes(item) int
        +uploader_history(db, user_id) RiskStat
    }
    class AuditService {
        +append(db, actor, action, target, before, after, reason_code) AuditLog
        +compute_hash(prev_hash, payload) str
        +verify_chain(db) VerifyResult
        +record_activity(db, actor, action, target, title, detail) None
        +enqueue_outbox(db, channel, to_addr, subject, body) None
        +list_logs(db, filters) AuditPage
        +export_csv(db, filters) AsyncIterator
    }
    class StatsService {
        +overview(db, user) DashboardContext
        +admin_dashboard(db) AdminDashboard
        +snapshot(db, key) StatSnapshot
        +cache_get(key, default) Any
        +cache_incr(key, ttl) int
        +demo_badge() str
    }
    class FileNode {
        +id int
        +owner_type str
        +owner_id int
        +parent_id int
        +is_dir bool
        +name str
        +size int
        +is_shared bool
        +deleted_at datetime
    }
    class ReviewItem {
        +id int
        +queue str
        +file_name str
        +signals list
        +status str
        +reason_code str
    }
    class AuditLog {
        +id int
        +seq int
        +action str
        +prev_hash str
        +hash str
    }

    FileService --> StorageService : 落盘/删除
    FileService --> QuotaService : 增量记账
    FileService --> PermissionService : 每次访问判权
    FileService --> AuditService : record_activity
    NoteService --> AuditService : record_activity
    ShareService --> FileService : 子树读取
    ShareService --> AuditService : 访问留痕
    ReviewService --> AuditService : append 哈希链
    ReviewService --> PermissionService : 后台能力判定
    StatsService --> FileNode : 聚合
    StatsService --> ReviewItem : 队列指标
    AuditService --> AuditLog : 只 INSERT
```

**关键签名补充说明（易错点）**

| 服务 | 签名细节 | 说明 |
|---|---|---|
| `auth.login` | `-> LoginResult{ok: bool, remaining: int, user: User\|None, sid: str\|None, delayed_ms: int}` | 失败不抛异常，靠 `ok/remaining` 渲染错误条；`remaining = max(0, 5 - fails)` |
| `file.list_dir` | `sort` 支持 `-mtime` / `name` / `-size` / `ctime`；`include_deleted=True` 时只返回 `deleted_at IS NOT NULL` | 回收站复用同一函数 |
| `file.upload` | 超限抛 `AppError("FILE_TOO_LARGE", 413)`；配额不足抛 `AppError("QUOTA_EXCEEDED", 409)` | 抛错而非返回 None，由 `main.py` 处理器统一转 JSON/提示条 |
| `quota.add` | `delta_bytes` 可为负（还原/彻底删除）；**彻底删除才减 `used_bytes`**，软删只把金额从 `used` 移入 `trash_bytes` 而不减总额 | 对应 PRD 规则 3「回收站仍占配额」 |
| `share.resolve` | 返回 `None` 表示不存在/已停用/已过期（**三种原因对外文案统一**为"链接不存在或已失效"，不泄露差异） | 过期判定用 `app_time()` |
| `permission.effective_mask` | 非成员返回 `0`，调用方据此返回 **404**（不是 403） | 避免探测空间是否存在 |
| `review.decide` | `reason_code` 为空抛 `AppError("VALIDATION_ERROR", 422)`；`item.status != 'pending'` 抛 `CONFLICT` | 幂等：重复提交返回 409 而不是二次写审计 |
| `audit.append` | 必须在事务内调用（与业务行同事务），保证"业务成功则必然有审计、审计失败则业务回滚" | 与 `record_activity`（业务后独立事务）语义不同，勿混用 |
| `stats.admin_dashboard` | 单次调用返回 G1 全量上下文，禁止在模板里再查库 | 模板零查询是硬约束 |

---

## 5. 权限模型

### 5.1 空间 RBAC：角色 → 动作位掩码

```python
# app/services/permission.py
VIEW = 1; DOWNLOAD = 2; UPLOAD = 4; EDIT = 8
DELETE = 16; MANAGE_MEMBERS = 32; MANAGE_SPACE = 64; RESHARE = 128
ALL = 255
ROLE_MASK = {"owner": 255, "admin": 191, "editor": 159, "viewer": 3}
```

| 动作位 | owner | admin | editor | viewer |
|---|---|---|---|---|
| VIEW (1) 查看/列目录 | ✓ | ✓ | ✓ | ✓ |
| DOWNLOAD (2) 下载 | ✓ | ✓ | ✓ | ✓ |
| UPLOAD (4) 上传/新建文件夹 | ✓ | ✓ | ✓ | ✗ |
| EDIT (8) 重命名/移动 | ✓ | ✓ | ✓ | ✗ |
| DELETE (16) 删除进回收站 | ✓ | ✓ | ✓ | ✗ |
| MANAGE_MEMBERS (32) 加/改角色/移除 | ✓ | ✓ | ✗ | ✗ |
| MANAGE_SPACE (64) 转让/解散/改配额 | ✓ | ✗ | ✗ | ✗ |
| RESHARE (128) 建分享链接 | ✓ | ✓ | ✓ | ✗ |
| **掩码值** | **255** | **191** | **159** | **3** |

**判定规则（默认拒绝）**

```
effective(node, user) =
  1. node.owner_type == 'user' → ALL if node.owner_id == user.id else 404（不泄露存在性）
  2. node.owner_type == 'space'  → 必须存在 space_member 行，否则 404
  3. mask = ROLE_MASK[member.role]
  4. 叠加 ACL 收窄：取作用于该 node 或空间级、subject 命中的 permission 行（user 优先于 role），
     mask = mask & perm.actions          # 只能收窄，不能放大
  5. required_action in mask ? 放行 : 403
```

> 设计取舍：`permission` 只做"收窄"，不做"授予"。理由：演示版不存在"给 viewer 单独开一个文件的上传权"场景，收窄模型少一半逻辑且不会出现提权漏洞。若未来要授予，`permission.actions` 语义需改成 `(allow, deny)` 两列。

**依赖注入写法（唯一入口，禁止在路由里手写 if）**

```python
# app/deps.py
async def current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User: ...
async def current_admin(user: User = Depends(current_user)) -> AdminUser: ...

def require_space_action(action: int, space_param: str = "space_id") -> Callable: ...
def require_node_action(action: int, node_param: str = "node_id") -> Callable: ...
def require_admin(cap: str) -> Callable: ...          # cap 见 5.2 矩阵
```

用法：

```python
@router.post("/api/spaces/{space_id}/members/{user_id}")
async def change_role(..., _: None = Depends(require_space_action(MANAGE_MEMBERS))):
```

### 5.2 后台三角色判定矩阵

| 能力（cap） | superadmin | group_admin | readonly_auditor | 越权响应 |
|---|---|---|---|---|
| `admin:view`（进 `/admin` 与侧栏） | ✓ | ✓ | ✓ | 302 `/space` |
| `users:view` | ✓ 全部 | ✓ 本组 | ✓ 只读 | — |
| `users:write`（配额/禁用/重置密码/踢下线） | ✓ | ✓ 本组 | ✗ | **403** |
| `review:view` | ✓ | ✓ 本组 | ✓ | — |
| `review:decide`（单个/批量/跳过） | ✓ | ✓ 本组 | ✗ | **403** |
| `audit:view` | ✓ | ✓ 本组 | ✓ | — |
| `audit:export` | ✓ | ✗ | ✗ | **403**（UI 禁用 + tooltip `仅超级管理员可导出`） |
| `audit:verify`（只读操作） | ✓ | ✓ | ✓ | — |
| `settings:view`（共享策略/系统设置） | ✓ | ✗（侧栏隐藏） | ✗ | **403** |

实现约定：

- `require_admin(cap)` 返回的依赖**先查 `admin_user` 行**，再查能力表；`group_admin` 额外用 `group_name` 过滤目标 `user.group_name`，跨组访问返回 **404**（不泄露他人存在）。
- `readonly_auditor` 的写能力在**同一处**统一拒绝，模板里同时用 `can_write`（由 `permission.admin_caps(admin)` 提供）控制按钮渲染——这正是 PRD「UI 隐藏 + API 403」双保险要求的落地方式。
- `/s/{code}` 公开页不经过 `current_user`，只经过 `share.validate(code, submitted_code)`；任何写操作一律 404（投递箱上传例外，见 §7.4）。

---

## 6. 路由与 API 清单

### 6.1 页面路由（17 条）

| # | 方法 | 路径 | 模板 | 权限 | 说明 |
|---|---|---|---|---|---|
| 1 | GET | `/` | — | 公开 | 已登录→302 `/space` 或 `/admin`；未登录→`/login` |
| 2 | GET / POST | `/login` | `auth/login.html` | 公开 | GET 已登录 302 `/space`；POST 表单登录（失败渲染错误条） |
| 3 | POST | `/logout` | — | 登录 | 撤销 session，清 Cookie，302 `/login` |
| 4 | GET | `/space` | `space/index.html` | 登录 | **D1/M1** 首页 |
| 5 | GET | `/drive` | `drive/index.html` | 登录 | **D2/M2**；`?folder=&view=list\|grid&sort=mtime&panel=&q=` |
| 6 | GET | `/drive/trash` | `drive/index.html` | 登录 | 同一模板的回收站变体（`mode="trash"`） |
| 7 | GET | `/notes` | `notes/index.html` | 登录 | **D3/M3**；`?note=&tag=&q=` |
| 8 | GET | `/spaces` | `spaces/detail.html` | 登录 | 空间列表轻量变体（`space=None`） |
| 9 | GET | `/spaces/{space_id}` | `spaces/detail.html` | 成员（否则 404） | **D4/M4** |
| 10 | GET / POST | `/s/{code}` | `share/view.html` | 免登录 | **第 17 个路由**；POST 提交提取码；四态：gate/browse/deliver/done |
| 11 | GET | `/admin` | `admin/dashboard.html` | `admin:view` | **G1** |
| 12 | GET | `/admin/users` | `admin/users.html` | `admin:view` | **G2**；`?filter=all\|user\|disabled\|admin&q=&page=` |
| 13 | GET | `/admin/review` | `admin/review.html` | `review:view` | **G3**；`?queue=all\|ip\|report\|machine\|appeal&item=` |
| 14 | GET | `/admin/review/{item_id}` | `admin/review_item.html` | `review:view` | **G5**（移动优先，桌面单列居中） |
| 15 | GET | `/admin/audit` | `admin/audit.html` | `audit:view` | **G4**；`?range=&queue=&action=&q=&page=&sys=` |
| 16 | GET | `/admin/settings` | `admin/dashboard.html`（`panel="settings"`） | `settings:view` | 共享策略/系统设置占位页（组管理员/审计员 403，侧栏隐藏） |
| 17 | GET | `/tokens` | `tokens.html` | 公开 | **T1** 设计令牌总览 |

> 辅助端点（不计入 17）：`GET /healthz`（返回 `{"ok":true,"seed":"v1"}`）、`GET /favicon.ico`（302 到 `/static/img`）。

### 6.2 JSON 接口（`/api/*`，供岛屿脚本调用）

统一返回：成功 `{"code":"OK","data":{...},"message":""}`；失败 `{"code":"FORBIDDEN","data":null,"message":"只读角色不可执行审核操作"}` + 对应 HTTP 状态码。401 → 前端跳 `/login`。

| 方法 | 路径 | 入参 | 返回（`data`） | 权限 |
|---|---|---|---|---|
| POST | `/api/todos/{id}` | `{done}` | `{id, done, progress:{done,total}}` | owner |
| POST | `/api/todos` | `{title}` | `{id, title}` | owner |
| GET | `/api/files` | `?owner_type&owner_id&folder&view&sort&q&type` | `{items:[...], breadcrumb:[...], total, quota:{used,cap,pct}}` | node:VIEW |
| GET | `/api/files/{id}` | — | 抽屉全字段（含 `shared_label`、`image_w/h`、`breadcrumb`） | node:VIEW |
| POST | `/api/files/upload` | multipart：`file`, `owner_type`, `owner_id`, `parent_id` | `{node_id, name, size, quota}` | node:UPLOAD |
| POST | `/api/folders` | `{owner_type, owner_id, parent_id, name}` | `{node_id}` | node:UPLOAD |
| POST | `/api/files/{id}` | `{action:"rename"\|"move", name?, parent_id?}` | `{ok:true}` | node:EDIT |
| DELETE | `/api/files/{id}` | — | `{ok:true, undo_token, quota}` | node:DELETE |
| POST | `/api/files/{id}/restore` | — | `{ok:true, quota}` | node:DELETE |
| DELETE | `/api/files/{id}/purge` | — | `{ok:true, quota}` | node:DELETE |
| POST | `/api/files/trash/empty` | — | `{ok:true, freed_bytes, quota}` | node:DELETE |
| GET | `/api/files/{id}/download` | — | 二进制流（`Content-Disposition: attachment`，`Accept-Ranges`） | node:DOWNLOAD |
| GET | `/api/notes` | `?tag&q&page` | `{items:[{id,title,excerpt,updated_at,tags,words}], counts_by_tag}` | owner |
| GET | `/api/notes/{id}` | — | `{id,title,content_md,html,tags,updated_at,word_count}` | owner |
| POST | `/api/notes` | `{notebook_id?, title?}` | `{id,title}` | owner |
| PUT | `/api/notes/{id}` | `{title?, content_md?}` | `{saved_at, word_count, excerpt}` | owner |
| DELETE | `/api/notes/{id}` | — | `{ok:true}` | owner |
| POST | `/api/spaces/{space_id}/members/{user_id}` | `{role}` | `{ok:true, badge:{role,label}}` | space:MANAGE_MEMBERS |
| DELETE | `/api/spaces/{space_id}/members/{user_id}` | — | `{ok:true, member_count}` | space:MANAGE_MEMBERS |
| POST | `/api/spaces/{space_id}/invite` | `{}`（占位） | `{invite_url}` | space:MANAGE_MEMBERS |
| POST | `/api/spaces` | `{name, description?}` | `{space_id}` | 登录 |
| POST | `/api/shares` | `{space_id?, node_id?, title, mode, expires_in:7\|30\|0, need_code, access_code?}` | `{share:{code,url,expires_at,mode,need_code,status}}` | space/node:RESHARE |
| POST | `/api/shares/{id}/status` | `{status:"disabled"\|"active"}` | `{ok:true, status}` | space/node:RESHARE |
| POST | `/api/review/{item_id}/decide` | `{action:"approve"\|"restrict"\|"delete"\|"escalate", reason_code, note?}` | `{ok:true, remaining, next_item_id}` | `review:decide` |
| POST | `/api/review/batch` | `{ids:[], action, reason_code}` | `{ok:true, processed, remaining}` | `review:decide` |
| POST | `/api/review/{item_id}/skip` | — | `{ok:true, next_item_id, position, total}` | `review:decide` |
| GET | `/api/admin/stats` | `?window=7d` | `{kpis, health, chart, queues, risks, captured_at}` | `admin:view` |
| POST | `/api/admin/users/{id}` | `{quota_gb? \| status?}` | `{ok:true, user:{quota_gb,status,pct}}` | `users:write` |
| POST | `/api/admin/users/{id}/kick` | — | `{ok:true, revoked}` | `users:write` |
| POST | `/api/admin/users/{id}/reset-password` | — | `{ok:true, temp_password}` | `users:write` |
| GET | `/api/audit` | `?range=24h\|7d\|30d&queue&action&q&sys&page` | `{items:[...], total, page}` | `audit:view` |
| GET | `/api/audit/verify` | — | `{ok:true, count:1284, broken_seq:null}` | `audit:verify` |
| GET | `/api/audit/export.csv` | 同 `/api/audit` 筛选 | CSV 流（`audit_YYYYMMDD_HHMM.csv`）；**同时写一条 `AUDIT_EXPORTED`** | `audit:export` |
| GET | `/api/search` | `?q` | `{files:[], notes:[], tags:[]}`（各 ≤5） | 登录 |
| POST | `/api/prefs/theme` | `{theme:"light"\|"dark"}` | `{ok:true}`（写 Cookie + `user.theme`） | 登录 |
| POST | `/api/placeholder` | `{feature}` | `{ok:true, message}`（写一条 `PLACEHOLDER_CLICKED` 活动） | 登录 |
| GET | `/healthz` | — | `{ok:true, seed:"v1"}` | 公开 |

**公开分享页专用端点（免登录，不经过会话，不计入 17 条页面路由）**

| 方法 | 路径 | 入参 | 返回 | 校验链 |
|---|---|---|---|---|
| POST | `/s/{code}` | 表单 `access_code` | 302 回 `/s/{code}`（带签名 `granted` token，30 分钟） | 提取码；同 IP+code 每分钟 ≤5 次，超限渲染 `RATE_LIMITED` 提示 |
| GET | `/s/{code}/download/{node_id}` | `?granted=` | 二进制流 | 链接 `mode='download'` + 有效期 + `max_downloads`；`mode='preview'` 一律 **404** |
| POST | `/s/{code}/upload` | multipart `file` | 302 回 `/s/{code}` 显示 done 态 | 仅 `mode='upload'`；≤10 MB；按 IP 每分钟 ≤10 次；写 `activity_log`（`SHARE_DELIVERED`） |

### 6.3 P0/P1 覆盖自检

| PRD 需求 | 落点 |
|---|---|
| P0-01/02 登录失败计数、会话、登出 | `POST /login` + `services/auth.py` + `/api/*` 401 处理 |
| P0-03 应用外壳 | `macros.html` 的 `sidebar/topbar/mobile_tab` + `js/shell.js` |
| P0-04~07 首页四块 | `web/dashboard.py` + `services/stats.overview()` + `/api/todos/{id}` |
| P0-08~11 云空间 | `/drive`、`/api/files*`、`services/file.py`、`storage.py` |
| P0-12/13 备忘录 | `/notes`、`/api/notes*`、`services/note.py` |
| P0-14/15 共享空间 | `/spaces/{id}`、`/api/spaces/*`、`/api/shares` |
| P0-16~20 后台 | `/admin`、`/admin/users`、`/admin/review`、`/admin/audit` + `services/{stats,review,audit}.py` |
| P0-21 首启建表 + 幂等 seed | `main.lifespan` + `db/seed.py` |
| P0-22 三档断点 | `app.css` 媒体查询 + `.vp-mobile` |
| P1-01/02/03 Passkey/SSO/记住设备 | `POST /login` `mode=passkey` 分支 + `remember` 字段 |
| P1-04 主题 | `/api/prefs/theme` + `data-theme` |
| P1-05 全局搜索 | `GET /api/search` + `services/search`（在 `api/misc.py` 中合并 files/notes/tags） |
| P1-06/07 网格/排序/回收站 | `/drive?view=grid&sort=`、`/drive/trash` |
| P1-08 配额条 | `quota.bar(owner)` 上下文 |
| P1-09/10/11 快捷键/批量/连续处理 | `js/review.js` + `/api/review/batch`、`/skip` |
| P1-12 导出 CSV + 自记日志 | `/api/audit/export.csv` |
| P1-13 权限隔离 | `require_admin(cap)` + `can_write` |
| P1-14 `?viewport=390` | `deps.ctx()` 写 `force_mobile` → `<html data-vp="390">` |

---

## 7. 关键流程时序图

### 7.1 登录失败计数与渐进延迟

```mermaid
sequenceDiagram
    autonumber
    actor U as 访客
    participant W as web/auth.py
    participant S as services/auth.py
    participant SEC as security.py
    participant DB as SQLite(user/login_log)
    participant C as TTLCache

    U->>W: POST /login (email, password, remember)
    W->>S: authenticate(email, password, request)
    S->>SEC: failures(email, ip)  (近 15 分钟窗口)
    SEC->>DB: SELECT count(*) FROM login_log WHERE email_input=? AND success=0 AND created_at>now-15m
    DB-->>SEC: fails=2
    SEC->>C: delay_ms = min(200*fails, 1500)
    SEC-->>S: fails=2, delay=400ms
    alt fails >= 5
        S-->>W: raise RateLimited(remaining=0)
        W-->>U: 200 登录页 + 置灰按钮 3s + "请完成人机验证后重试"
    else 正常校验
        S->>SEC: verify_password(password, user.password_hash)  (argon2id)
        alt 校验失败
            SEC->>DB: INSERT login_log(success=0, email_input, ip)
            S->>C: 计数 +1（仅缓存，权威仍是 DB）
            S-->>W: InvalidCredentials(remaining = 5 - (fails+1))
            W-->>U: 200 登录页 + 赭石错误条 "邮箱或密码不正确，还可尝试 4 次"
        else 校验成功
            SEC->>DB: INSERT login_log(success=1) 并 UPDATE user.last_login_at
            S->>DB: INSERT user_session(id, remember, expires_at=+7d/+30d)
            S-->>W: sid（签名后的 Cookie 值）
            W-->>U: 302 /space（或 admin 角色 → /admin）+ Set-Cookie: zsid=... HttpOnly SameSite=Lax
            S->>SEC: enqueue_outbox("email", user.email, "新设备登录通知")  (写 outbox)
        end
    end
```

### 7.2 文件上传 → 落盘 → 配额增量 → 活动记录

```mermaid
sequenceDiagram
    autonumber
    actor U as 用户
    participant API as api/file.py
    participant PM as services/permission.py
    participant FS as services/file.py
    participant ST as services/storage.py
    participant Q as services/quota.py
    participant BG as BackgroundTasks
    participant A as services/audit.py
    participant DB as SQLite

    U->>API: POST /api/files/upload (file, owner_type, owner_id, parent_id)
    API->>PM: require_node_action(UPLOAD) → 校验成员/角色/ACL
    alt 无权限
        PM-->>U: 403 {code:"FORBIDDEN"}
    end
    API->>FS: validate_upload(stream)  (≤ UPLOAD_MAX_MB=10)
    alt 超限
        FS-->>U: 413 {code:"FILE_TOO_LARGE", message:"演示版单文件上限 10MB"}
    end
    FS->>Q: ensure_capacity(owner, size)
    alt 配额不足
        Q-->>U: 409 {code:"QUOTA_EXCEEDED", message:"已满 · 已暂停上传"}
    end
    FS->>ST: save(stream, key="u{uid}/{uuid}.png") → bytes_written
    ST->>FS: storage_key, sha256
    FS->>DB: BEGIN 事务 → INSERT file_node → UPDATE quota_usage(used_bytes+=size, file_count+=1) → COMMIT
    FS->>BG: make_thumbnail(node_id)（Pillow 生成 160px 缩略图 → data/thumbs）
    FS->>A: record_activity(actor, "FILE_UPLOAD", node, detail={size, folder})
    A->>DB: INSERT activity_log(...)（独立事务提交）
    FS-->>API: node + quota_snapshot
    API-->>U: 200 {code:"OK", data:{node_id, name, size, quota:{used,cap,pct}}}
    Note over BG,U: 岛屿 JS 用 200ms 节流展示进度条，完成后把新行插到列表顶部并刷新配额条
```

### 7.3 审核决策 → 状态流转 → 审计哈希链写入

```mermaid
sequenceDiagram
    autonumber
    actor R as 审核员
    participant W as api/admin.py
    participant PM as permission.require_admin("review:decide")
    participant RV as services/review.py
    participant AU as services/audit.py
    participant DB as SQLite(audit_log)

    R->>W: POST /api/review/42/decide {action:"delete", reason_code:"IP.3", note:"..."}
    W->>PM: 校验角色（readonly_auditor → 403）
    PM-->>W: AdminUser(superadmin)
    W->>RV: decide(item_id=42, action, reason_code, note, actor)
    alt 未选理由码
        RV-->>W: ValidationError("请选择理由码后再提交")
        W-->>R: 422 {code:"VALIDATION_ERROR"}
    end
    RV->>DB: BEGIN
    RV->>DB: SELECT review_item WHERE id=42（status 必须为 pending）
    RV->>DB: UPDATE review_item SET status='removed', reason_code, note, decided_by, decided_at
    RV->>AU: append(actor, "DECISION_APPLIED", target=item, before={status:"待审"}, after={status:"已删除"}, reason_code)
    AU->>DB: SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1  → prev_hash
    AU->>AU: hash = sha256(prev_hash + canonical(actor|action|target|before|after|reason|created_at))
    AU->>DB: INSERT audit_log(seq+1, prev_hash, hash, before_json, after_json, ...)
    RV->>DB: COMMIT
    RV->>AU: record_activity(actor, "DECISION_APPLIED", target, detail)
    RV-->>W: remaining=16, next_item_id=43
    W-->>R: 200 {code:"OK", data:{remaining:16, next_item_id:43}}
    Note over R,DB: 前端：条目淡出、chips 与头部计数 -1、面板切下一条、顶部提示"已处理：删除并通知 · IP.3"
```

### 7.4 公开分享页 `/s/{code}` 校验链（免登录）

```mermaid
sequenceDiagram
    autonumber
    actor V as 外部访客
    participant P as web/public.py
    participant SH as services/share.py
    participant F as services/file.py
    participant C as TTLCache(提取码尝试)
    participant DB as SQLite

    V->>P: GET /s/design-a7f3
    P->>SH: resolve(code)
    SH->>DB: SELECT share_link WHERE code=?
    alt 不存在 / status=disabled / expires_at < now
        SH-->>P: None
        P-->>V: 404 errors/error.html（文案"链接不存在或已失效"）
    end
    alt need_code 且未通过
        P-->>V: 200 share/view.html 状态=gate（仅一个提取码输入框）
        V->>P: POST /s/design-a7f3 {access_code}
        P->>C: attempts(ip+code) ≥ 5 → 429 限流
        P->>SH: verify_code(code, input)（常量时间比较）
        alt 错误
            SH-->>P: False → 200 gate + "提取码不正确，还可尝试 N 次"
        else 正确
            SH->>DB: UPDATE share_link SET access_count+=1, last_access_at
            P-->>V: 302 /s/design-a7f3?granted=<签名 token，30 分钟>
        end
    end
    P->>F: list_subtree(share.space_id or node_id, mode)
    F->>DB: SELECT file_node WHERE owner_type/owner_id/parent_id 且 deleted_at IS NULL
    F-->>P: items + breadcrumb
    alt mode == "upload"（投递箱）
        P-->>V: 200 状态=deliver（只有上传框，无列表）
        V->>P: POST /s/hw-3k9d/upload (multipart)
        P->>SH: deliver_upload(...)（≤10MB，落盘，owner_type='space'）
        P-->>V: 200 状态=done（"已收到，仅上传者与你可见"）
    else mode == "preview"
        P-->>V: 200 状态=browse（预览；下载按钮不存在，服务端下载接口 404）
    else mode == "download"
        P-->>V: 200 状态=browse（含下载按钮，走 /s/{code}/download/{node_id}）
    end
```

---

## 8. 设计系统落地

### 8.1 令牌命名规范（`app/static/css/tokens.css` 是唯一允许写 HEX 的文件）

```css
:root{
  /* ---- 原始色板（8 色，PRD §6.0） ---- */
  --color-paper:#FFFFFF; --color-canvas:#F7F8FA; --color-hairline:#E8EAEE;
  --color-lead:#9AA1AC;  --color-graphite:#5C6370; --color-ink:#14161A;
  --color-moss:#3D8A5A;  --color-ochre:#B4703C;
  /* 加深变体：正文尺寸下的可读文字色（PRD N7） */
  --color-moss-strong:#2E6B46; --color-ochre-strong:#8F5527;
  --color-moss-soft:#EAF3EE;   --color-ochre-soft:#F8EEE6;

  /* ---- 语义别名（组件只准用这一层） ---- */
  --color-bg:var(--color-canvas);
  --color-surface:var(--color-paper);
  --color-surface-2:var(--color-canvas);
  --color-text:var(--color-ink);
  --color-text-muted:var(--color-graphite);   /* 可读元数据 */
  --color-text-faint:var(--color-lead);       /* 仅分隔线/占位符/禁用/装饰 */
  --color-border:var(--color-hairline);
  --color-focus:var(--color-ink);
  --color-success:var(--color-moss-strong);
  --color-warn:var(--color-ochre-strong);
  --color-success-bg:var(--color-moss-soft);
  --color-warn-bg:var(--color-ochre-soft);

  /* ---- 间距（基准 4） ---- */
  --space-1:4px; --space-2:8px; --space-3:12px; --space-4:16px;
  --space-6:24px; --space-8:32px; --space-12:48px;

  /* ---- 圆角 ---- */
  --radius-card:12px; --radius-control:10px; --radius-pill:100px; --radius-code:8px;

  /* ---- 字体 ---- */
  --font-display:"Inter Tight","Inter",system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  --font-body:"Inter",system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  --font-mono:"JetBrains Mono","Cascadia Mono",Consolas,"Courier New",monospace;
  --tracking-display:-0.02em;
  --text-h1:28px; --text-h2:22px; --text-h3:18px; --text-body:15px; --text-sm:13px; --text-xs:11px;
  --leading-body:1.55;

  /* ---- 布局尺寸 ---- */
  --sidebar-w:240px; --sidebar-w-rail:64px; --topbar-h:64px;
  --drawer-w:360px; --admin-sidebar-w:220px; --admin-panel-w:420px; --tabbar-h:56px;
  --z-drawer:40; --z-modal:50; --z-toast:60;
}
/* 深色：只覆盖语义层，原始色板保持不动 */
:root[data-theme="dark"]{
  --color-bg:#0E1013; --color-surface:#14161A; --color-surface-2:#1B1E24;
  --color-text:#F5F6F8; --color-text-muted:#A8AEB9; --color-text-faint:#6E7580;
  --color-border:#262A31; --color-focus:#F5F6F8;
  --color-success:#5BAE7B; --color-warn:#D08A54;
  --color-success-bg:#16241C; --color-warn-bg:#2A1F17;
}
```

**命名规则**：`--color-*`（颜色）/ `--space-*`（间距）/ `--radius-*`（圆角）/ `--font-*` `--text-*` `--leading-*` `--tracking-*`（字体）/ `--z-*`（层级）/ 其余为布局尺寸。**组件样式一律引用语义别名，不得直接引用原始色板**。

### 8.2 深浅色切换机制（无闪烁）

1. 主题存 **Cookie `zs_theme`**（`SameSite=Lax`，1 年，非 HttpOnly）。
2. SSR 读取 Cookie → 直接渲染 `<html lang="zh-CN" data-theme="{{ theme }}">`，**首屏无闪烁，无需内联脚本**。
3. 切换按钮 → `js/shell.js` 立即改 `document.documentElement.dataset.theme` + 写 Cookie + `POST /api/prefs/theme`（同步 `user.theme` 兜底）。
4. 无 Cookie 时服务端回落到 `user.theme`（默认 `light`）；不跟 `prefers-color-scheme`，避免演示机系统主题干扰。

### 8.3 组件类命名（`app.css`）

| 类别 | 类名 |
|---|---|
| 布局 | `.app-shell` `.sidebar` `.sidebar--rail` `.topbar` `.main` `.rail` `.tabbar` `.admin-shell` `.admin-sidebar` `.admin-main` `.panel--context` `.grid-2` `.grid-3` |
| 卡片 | `.card` `.card__head` `.card__title` `.card__body` `.card__foot` `.kpi` `.kpi--warn` |
| 按钮 | `.btn` `.btn--primary`（墨黑实心）`.btn--ghost`（描边）`.btn--danger` `.btn--quiet` `.btn--sm` `.btn--block` `.btn[disabled]` `.btn--loading` |
| 表单 | `.field` `.field__label` `.field__hint` `.field__error` `.input` `.input--error` `.select` `.checkbox` `.switch-eye` |
| 标签/徽章 | `.chip` `.chip--active` `.badge` `.badge--ink` `.badge--moss` `.badge--ochre` `.badge--muted` `.dot` `.dot--moss` |
| 数据展示 | `.table` `.table--compact` `.progress` `.progress__fill` `.progress--warn` `.progress--full` `.mono` `.muted` `.faint` `.num` `.barchart` `.barchart__bar` |
| 浮层 | `.drawer` `.drawer__overlay` `.drawer__body` `.modal` `.modal__card` `.popover` `.sheet`（移动底部滑入） |
| 提示 | `.flash-bar` `.flash-bar--warn` `.flash-bar--ok` `.toast` `.inline-alert` `.banner` |
| 空态/占位 | `.empty` `.empty__icon` `.empty__text` `.empty__action` `.placeholder-note` `.blurred`（`filter:blur(12px)`） |
| 工具类 | `.sr-only` `.truncate` `.truncate-2` `.scroll-x` `.scroll-y` `.hairline-t` `.focus-ring` `.no-select` `.is-hidden` |

焦点环统一：`*:focus-visible{outline:2px solid var(--color-focus); outline-offset:2px}`。

### 8.4 三档断点

| 档位 | 媒体查询 | 布局 |
|---|---|---|
| 移动 | `@media (max-width:639.98px)` | 单列，侧栏隐藏，`.tabbar` 固定屏底 56px，抽屉改为全屏 `.sheet` |
| 平板 | `@media (min-width:640px) and (max-width:1023.98px)` | 双列，前台侧栏收敛为 `.sidebar--rail`（64px 图标条，无文字），抽屉 320px |
| 桌面 | `@media (min-width:1024px)` | 前台 `240 + 自适应 + 360 抽屉`；后台 `220 + 主区 + 420 面板` |

**`?viewport=390` 强制移动**：`deps.ctx()` 检测查询参数 → `force_mobile=True` → 模板渲染 `<html data-vp="390">`；`app.css` 末尾用 `.vp-mobile` 覆盖块（**只覆盖约 15 条关键声明**：列数、侧栏显隐、tabbar 显隐、抽屉全屏、字号）。约定：新增移动样式必须同时写进媒体查询与 `.vp-mobile` 覆盖块两处，否则该页在 `?viewport=390` 下会失真。

### 8.5 后台视觉隔离

- `admin/base.html` 的 `<body class="admin-shell">`，`admin.css` **所有选择器必须以 `.admin-shell` 开头**（用 `.admin-shell .card{...}`），确保不污染前台。
- 侧栏令牌：`--admin-sidebar-bg:var(--color-ink)`（深色主题下 `#0B0D10`），白字，与前台浅色侧栏形成反差。
- 后台主区背景用 `--color-surface`，卡片仍为 `.card`，但圆角降到 `--radius-control`，形成"更工具化"的观感。
- 前台 `app.css` 不得出现 `.admin-*` 选择器。

### 8.6 字体假设（重要）

设计稿使用 Inter / Inter Tight / JetBrains Mono，但**离线环境不允许下载字体文件**。处理：字体栈第一位仍是设计稿字体名（本机若已安装则自动生效），后面跟系统中文字体回退；**不引入任何 `.woff2` 文件**。视觉验收以"字重/字号/字距/行高与设计稿一致"为准，不以字形一致为准（见 §12 R3）。

---

## 9. 任务分解（10 个批次，按依赖排序，每批可独立验收）

> 批次 = 一次可独立启动、可独立演示的增量。**B02 必须先于 B04–B07**，因为所有页面数字都来自种子。

| 批次 | 名称 | 依赖 | 优先级 | 目标 |
|---|---|---|---|---|
| B01 | 骨架 + 设计系统 + 错误页 | — | P0 | 一条命令起服务，任意路由不 500，令牌与组件类可用 |
| B02 | 数据层 + 模型 + 幂等种子 | B01 | P0 | 23 张表建好，seed 两次运行行数不变，容量校准通过 |
| B03 | 认证 + 应用外壳 | B02 | P0 | 能登录/登出，9 条页面路由都要求登录，移动底部 Tab 可切 |
| B04 | D1 个人空间首页 | B03 | P0 | 首屏数字与设计稿一致，待办可勾选持久化 |
| B05 | D2 云空间 + 上传下载 + 回收站 | B03 | P0 | 面包屑三级、8 项、抽屉、上传、回收站闭环 |
| B06 | D3 备忘录 + 自动保存 | B03 | P0 | 编辑器渲染 H1/待办/代码块，1s 自动保存，搜索高亮 |
| B07 | D4 共享空间 + `/s/{code}` 公开页 | B05 | P0 | 成员角色变更、两张链接卡、分享页四态可用 |
| B08 | 后台 G1 + G2 | B04 | P0 | 4 KPI + 队列健康度 + 用户配额表 + 权限隔离 |
| B09 | 后台 G3 + G5 | B08 | P0 | 决策全链路（理由码强制、批量、跳过、快捷键） |
| B10 | 后台 G4 + 导出 + 全站收尾 | B09 | P0/P1 | 审计筛选/展开/哈希链校验/CSV 导出、`/tokens`、跨页一致性走查 |

---

### B01 · 骨架 + 设计系统 + 错误页

**目标**：`uvicorn app.main:app` 能起，`/tokens` 与错误页可访问，CSS 令牌与组件类到位，后续批次有地方落。

**涉及文件**：`pyproject.toml`、`README.md`、`.gitignore`、`app/__init__.py`、`app/main.py`、`app/config.py`、`app/deps.py`、`app/security.py`（先只放哈希与签名工具）、`app/db/{__init__,base,session}.py`（先不建表实体）、`app/templates/{base.html,macros.html,tokens.html,errors/error.html}`、`app/static/css/{tokens.css,app.css,admin.css}`、`app/static/js/shell.js`、`app/web/{__init__,public}.py`（`public.py` 先只挂 `/tokens`）

**验收**
1. `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000` 启动无异常。
2. 浏览器 `http://127.0.0.1:8000/tokens` 200，能看到 8 色块 + 字体三段 + 圆角 4 档 + 间距标尺 + 组件样例；点主题切换整页联动。
3. `http://127.0.0.1:8000/nope` 返回 404 页面（不是 traceback）；`/healthz` 返回 `{"ok":true}`。
4. `Grep ":#" app/static/css/app.css` **无命中**（HEX 只在 tokens.css）。

### B02 · 数据层 + 模型 + 幂等种子

**目标**：23 张表建成，36 用户 / 4 空间 / 340 文件节点 / 96 笔记 / 17 审核条目 / 1284 审计（哈希链闭合）就绪；重复启动不重复插入。

**涉及文件**：`app/db/{base,session,seed,seed_content}.py`、`app/models/{__init__,user,note,file,space,share,ops,admin}.py`、`app/services/{quota,audit}.py`（仅记账与链写入函数）

**验收**
1. 删 `data/` 后启动 → `data/app.db` 生成；查表行数：`user=36`、`space=4`、`file_node=340`（328 未删 + 12 回收站）、`note=96`、`review_item=17`、`audit_log=1284`、`share_link=8`、`stat_snapshot>=24`。
2. **再次启动**后同样命令行数不变（幂等）。
3. 容量校准：`SELECT SUM(size) FROM file_node WHERE owner_type='user' AND owner_id=(lin) AND deleted_at IS NULL` = `13314004992`（12.4 GiB）；回收站合计 = `1932735283`（≈1.8 GiB）。
4. 目录树：`2026-Q4` 直属子节点 = 2 文件夹 + 6 文件（`共 8 项`）；`首页改版` 子节点 = 32；`组件库` = 56。
5. 哈希链：`SELECT count(*) FROM audit_log a JOIN audit_log b ON b.seq=a.seq+1 WHERE a.hash<>b.prev_hash` = 0，且 `seq=1` 的 `prev_hash` 全 0。

### B03 · 认证 + 应用外壳

**目标**：登录/登出可用，失败计数与剩余次数正确，外壳（侧栏 240 / 顶栏 / 移动 Tab）在所有页面复用。

**涉及文件**：`app/services/auth.py`、`app/web/{auth}.py`、`app/templates/auth/login.html`、`app/templates/macros.html`（补 sidebar/topbar/mobile_tab/flash 宏）、`app/static/js/shell.js`（主题、搜索、下拉）、`app/api/misc.py`（`/api/search`、`/api/prefs/theme`、`/api/placeholder`）

**验收**
1. 正确密码登录 → 302 `/space`；错误密码 → 错误条 `邮箱或密码不正确，还可尝试 4 次`；再错 → `3 次`。
2. 连错 5 次 → 出现人机验证文案，按钮置灰 3 秒。
3. 未登录访问 `/space` `/drive` `/notes` `/admin` → 302 `/login`。
4. `?viewport=390` 下 390×844 登录页主按钮在屏底且可点。
5. 侧栏 5 项 + 配额卡 + 移动 4 Tab 渲染；1440 宽三栏、390 宽单列无横向滚动。

### B04 · D1 个人空间首页

**目标**：首屏一次扫视可见全部 D1 元素，待办勾选写库。

**涉及文件**：`app/services/{stats,file,note}.py`（只读查询）、`app/web/dashboard.py`、`app/templates/space/index.html`、`app/api/misc.py`（`POST /api/todos/{id}`、`POST /api/todos`）

**验收**
1. `/space` 首屏含：`下午好，林知远`、`2026-10-18 · 周日 · 今天有 3 项待办`、4 统计卡 `328 / 96 / 4 / 12.4 GB`、最近文件 7 行（含 `共享中`/`仅自己` 标签）、待办 4 条（首条已完成带删除线）、笔记 3 条、动态 3 条（`陈舒 上传 3 个文件到 设计共建 · 12 分钟前`）。
2. 勾选第 4 条待办 → 标题 `3/4`→`4/4`，刷新后仍为 4/4。
3. `curl -X POST http://127.0.0.1:8000/api/todos/4 -d '{"done":true}' -H "Content-Type: application/json"` 返回 `{"code":"OK",...}`。
4. `?viewport=390` 下 `/space` 为单列 + 底部 Tab，无横向滚动；1440 宽为 `240 + 主区 + 右栏` 三栏。
5. D1 的 328/96/4/12.4 GB **全部来自真实查询**（不读 `stat_snapshot`），因此不需要"演示数据口径"标注；口径标注只出现在 G1 KPI 脚注与 G2 表头（见 R5）。

### B05 · D2 云空间 + 上传下载 + 回收站

**目标**：目录导航、列表/网格、排序、详情抽屉、上传（≤10MB）、软删/撤销/还原/彻底删除全链路。

**涉及文件**：`app/services/{storage,file,quota,permission}.py`、`app/web/drive.py`、`app/templates/drive/index.html`、`app/api/file.py`、`app/static/js/drive.js`

**验收**
1. `/drive?folder=` → 根目录；进入 `设计稿`→`2026-Q4`，面包屑 `云空间 / 设计稿 / 2026-Q4` 每级可点；列表 `共 8 项`，2 文件夹（`32 项`/`56 项`）+ 6 文件，名称/大小/时间/状态逐字一致。
2. 点行 → 右侧 360 抽屉：缩略图、`PNG 图片 · 2400×1600`、`已共享给 设计共建 · 5 人`、4 行元信息、3 个操作；`?panel={id}` 可深链；Esc 关闭。
3. 上传 2MB PNG → 行内进度条 0→100%，列表顶部出现新行，侧栏配额数字增加。
4. 上传 12MB 文件 → 提示 `演示版单文件上限 10MB`，不落盘。
5. 删除文件 → 行淡出 + `已移入回收站 · 撤销`（5s 内可撤销）；`/drive/trash` 横幅 `回收站内文件仍占用配额 1.8 GB，清空后释放`；还原成功。
6. 以李潇（viewer）登录访问设计共建目录 → 上传/新建按钮置灰 + tooltip；`curl -X POST /api/folders` 返回 403。

### B06 · D3 备忘录 + 自动保存

**目标**：左列表（搜索 + chips + 选中态）+ 右编辑器（Markdown 渲染 + 自动保存）。

**涉及文件**：`app/services/note.py`、`app/web/notes.py`、`app/templates/notes/index.html`、`app/api/note.py`、`app/static/js/notes.js`

**验收**
1. `/notes` 默认打开 `周会纪要 · 10月16日`；元信息行 `2026-10-16 19:20 · 更新于 2 天前 · 328 字 · #工作`；H1 + 2 段 + `待办` 小标题 + 3 checkbox（首条勾选带删除线）+ CSS 代码块（`--surface: #14161A;`）。
2. 改标题停 1s → 底部 `已保存 · 刚刚`；刷新内容仍在。
3. 搜索 `周会` → 命中且关键词高亮；chips 切换 `读书` → 列表变 28 条。
4. 点 checkbox → 删除线同步且写库（刷新保持）。
5. `新建笔记` → 出现 `无标题笔记` 并聚焦标题；删除笔记 → 列表消失。

### B07 · D4 共享空间 + `/s/{code}` 公开页

**目标**：成员与权限、两类共享链接、文件归属说明；公开分享页四态（gate/preview/download/upload）。

**涉及文件**：`app/services/{share,permission}.py`（补全 ACL 收窄）、`app/web/{spaces,public}.py`、`app/templates/spaces/detail.html`、`app/templates/share/view.html`、`app/api/space.py`、`app/static/js/share.js`

**验收**
1. `/spaces/1` 成员表 4 行角色徽章一致；Owner 徽章墨黑且下拉禁用；改陈舒为「只读」→ 徽章更新 + 顶部提示 `陈舒 已改为 只读`。
2. 两张链接卡：`space.zhiyuan.dev/s/design-a7f3`（`7 天后过期 · 需提取码`、`仅预览不可下载`、`生效中`）、`space.zhiyuan.dev/s/hw-3k9d`（`不限期`、`对方仅可上传，看不到其他文件`）。
3. 右下角含 `共享空间的文件归属` 说明卡（文案与 PRD 逐字一致）。
4. 无痕窗口打开 `/s/design-a7f3` → 只有提取码框；输错 → `提取码不正确`；输对 → 文件列表，**无下载按钮**；访问 `/api/files/1/download?code=...` 返回 404。
5. `/s/hw-3k9d` → 只有上传框；上传后显示 `已收到`，刷新看不到任何他人文件。
6. 复制按钮 → `已复制` 1.5s 后复原。

### B08 · 后台 G1 + G2

**目标**：运营总览与用户配额两页，含权限隔离与墨黑侧栏。

**涉及文件**：`app/services/stats.py`（KPI/健康度/柱状/队列）、`app/web/admin.py`、`app/templates/admin/{base,dashboard,users}.html`、`app/api/admin.py`（stats/users 部分）、`app/static/js/admin.js`（KPI 刷新 + chips）

**验收**
1. `/admin`：4 KPI `1,286` / `84,532` / `1.42 TB · 占配额 71%`（赭石左描边）/ `17`；健康度 `17` `24 分钟` `3 条`；7 根柱今日墨黑高亮；风险事件 3 条含高/中/低徽章；队列 4 行含 `1h12m` 等，<2h 赭石。
2. `/admin/users?filter=disabled` → 只有禁用用户；`苏叙` 整行 `opacity:.55`；`周野` 95% 赭石；`王骁` 100% `已满 · 已暂停上传`。
3. 配额规则卡 4 条文案完整。
4. 以 `ops@zhiyuan.dev`（组管理员）登录 → 侧栏无「系统设置」；直接 `GET /admin/settings` → 403。
5. `curl -X POST /api/admin/users/5 -d '{"quota_gb":50}'`（以 auditor 会话）→ 403。

### B09 · 后台 G3 + G5

**目标**：一个屏幕内完成判断与决策；移动端连续处理。

**涉及文件**：`app/services/review.py`、`app/web/review.py`、`app/templates/admin/{review,review_item}.html`、`app/static/js/review.js`、`app/api/admin.py`（review 部分）

**验收**
1. `/admin/review` 队列 6 行，chips 计数 `全部 17 / 涉嫌侵权 8 / 用户举报 5 / 机器标记 3 / 申诉复核 1`；头部 `待处理 17 条 · 平均首审 24 分钟 · SLA 96.2%`。
2. 右 420 面板媒体默认模糊 + `内容可能令人不适 · 点击查看`；点击揭示，可再隐藏。
3. 未选理由码点 `删除并通知` → 下拉赭石描边 + `请选择理由码后再提交`，条目不变。
4. 选 `IP.3` 提交 → 条目消失、头部 17→16、面板切下一条、顶部提示 `已处理：删除并通知 · IP.3`；`audit_log` 新增 1 行且 `prev_hash` 接上一条 `hash`。
5. 勾选 3 行 → 底部 `已选 3 条`，未选理由码时批量按钮禁用；批量通过后 3 条消失。
6. `A/R/E/↑` 生效（焦点在输入框时不触发）；`R` 有二次确认。
7. `/admin/review/1`（390 宽）：四动作 + `跳过并看下一条` 可用，处理到最后一条显示 `本批 17 条已全部处理`。
8. 以 `auditor` 登录：四按钮替换为 `只读角色不可执行审核操作`，`curl -X POST /api/review/1/decide` → 403。

### B10 · 后台 G4 + 导出 + 全站收尾

**目标**：审计日志可筛选/展开/校验/导出；`/tokens` 完成；全站 16 页无死链无 500。

**涉及文件**：`app/services/audit.py`（verify/export）、`app/web/audit.py`、`app/templates/admin/audit.html`、`app/api/admin.py`（audit 部分）、`app/static/js/admin.js`（筛选/展开/校验/导出）、`app/templates/tokens.html`（视觉终稿）、`README.md`

**验收**
1. `/admin/audit` 8 行示例的时间/动作/状态变更/理由码逐字一致（`17:04:12` `CONTENT_FLAGGED` `正常→待审` `IP.3` …）。
2. 展开行显示 before/after JSON + `prev_hash/hash` 前 16 位 + `校验通过` 徽章。
3. `校验全链` → `1,284 条记录 · 哈希链完整`。
4. 筛选 `range=24h&action=DECISION_APPLIED` → 表格局部刷新且 URL 同步。
5. 超管点 `导出案件文件` → 下载 CSV（含 before/after 列）；`audit_log` 新增 `AUDIT_EXPORTED` 1 行。
6. 以 `auditor` 登录 → 导出按钮禁用 + tooltip `仅超级管理员可导出`；直接请求 `/api/audit/export.csv` → 403。
7. 全站走查：16 个页面可从 UI 到达（无孤岛页）；`grep -r "TODO\|FIXME" app/` 为空；任意页面无 500。

---

## 10. 依赖包（全部已安装，禁止新增联网依赖）

| 包 | 版本（实测） | 用途 | 状态 |
|---|---|---|---|
| fastapi | 0.162.2 | Web 框架、依赖注入、`BackgroundTasks` | 已安装 |
| starlette | 1.10.0 | 底层（StaticFiles、StreamingResponse、TestClient） | 已安装 |
| uvicorn | 0.54.0 | ASGI 服务器（含 watchfiles 热重载） | 已安装 |
| jinja2 | 3.1.6 | SSR 模板 | 已安装 |
| sqlalchemy | 2.1.8 | ORM（**2.1 与 2.0 有差异，见 §11.8**） | 已安装 |
| aiosqlite | 0.22.1 | 异步 SQLite 驱动 | 已安装 |
| pydantic-settings | 2.16.2 | 配置 | 已安装 |
| python-multipart | 0.0.33 | 文件上传表单 | 已安装 |
| argon2-cffi | 25.1.0 | 密码哈希（argon2id） | 已安装 |
| itsdangerous | 2.2.0 | Cookie 签名（sid / 分享授权 token） | 已安装 |
| pillow | 13.0.0 | 生成 160px 缩略图 + 种子占位 PNG | 已安装 |
| markdown-it-py | 4.2.0 | 笔记 Markdown → HTML（代码块/待办） | 已安装 |
| pytest | 9.2.0 | 测试（QA 用） | 已安装 |
| pytest-asyncio | 1.4.1 | 异步测试（`asyncio_mode=auto`） | 已安装 |
| httpx | 0.28.1 | `ASGITransport` 测试客户端 | 已安装 |
| pyjwt / pyotp | 2.15.1 / 2.10.0 | 预留（本期不使用，勿引入新用法） | 已安装 |

**明令禁止**：`celery`、`redis`、`boto3`、`minio`、`psycopg`/`asyncpg`、`alembic`、`apscheduler`、`jieba`、任何前端 npm 包、任何 CDN 资源。缩略图只用 Pillow；搜索只用 LIKE；调度只用请求时计算。

---

## 11. 共享知识（跨文件约定，工程师必须遵守）

### 11.1 时间

- **存 UTC**（`datetime.now(timezone.utc)`），**展示固定 UTC+8**（`TZ_OFFSET = timezone(timedelta(hours=8))`）。
- **演示时钟**：`config.DEMO_MODE = True` 时 `base.app_time()` 返回 `DEMO_NOW = 2026-10-18 17:00+08:00`。**所有"现在"必须调 `app_time()`，禁止在页面/服务里直接 `datetime.now()`**（否则"12 分钟前"会漂移）。
- 过滤器（在 `deps.py` 注册）：`dt(x)` → `2026-10-18 17:04:12`；`date(x)` → `2026-10-18`；`time(x)` → `17:04`；`rel(x)` → `刚刚` / `12 分钟前` / `2 小时前` / `昨天 09:12` / `2 天前` / `10-16`；`wait(x)` → `48m` / `1h05m` / `2h10m`。
- 问候语按 `app_time()` 小时：`<12 早上好`、`<18 下午好`、其余 `晚上好`。

### 11.2 数字格式化

| 过滤器 | 规则 | 示例 |
|---|---|---|
| `bytes(x)` | 1024 进制；同单位下 `<10` 保留 1 位小数，否则取整；B 无小数 | `2.4 MB`、`480 KB`、`96 MB`、`8 KB`、`12.4 GB`、`1.42 TB` |
| `count(x)` | 千分位 | `1,286`、`84,532` |
| `pct(x)` | 整数百分比 | `62%`、`95%`、`100%` |
| `wait(x)` | 见 11.1 | `1h05m` |

容量显示统一 `bytes()`；`quota.used_bytes=13314004992` → `12.4 GB`（12.4 GiB ≈ 13.31e9 B，实现按 1024 进制换算，seed 用同一函数反算，保证显示一致）。

### 11.3 排序与分页

- 排序参数白名单：`mtime`（`updated_at desc`）/ `name` / `size` / `ctime`；`?sort=-size` 表示降序，无前缀为升序；默认 `-mtime`。
- 分页：`?page=` 1 基，`per_page` 按 PRD 固定——G2 用户 20、G4 审计 20、D3 笔记 50（左侧列表滚动）、D2 文件不分页（单目录 ≤ 60）。
- 分页控件必须显示 `共 N 项 · 第 P/T 页`，N 来自真实 `count()`。

### 11.4 错误响应与提示

- **JSON**：`{"code": "...", "data": null, "message": "人话说明"}`，HTTP 状态码语义正确。
- 错误码全集：`OK` `UNAUTHENTICATED`(401) `FORBIDDEN`(403) `NOT_FOUND`(404) `VALIDATION_ERROR`(422) `FILE_TOO_LARGE`(413) `QUOTA_EXCEEDED`(409) `RATE_LIMITED`(429) `CONFLICT`(409) `SHARE_EXPIRED`(410) `SHARE_CODE_INVALID`(401) `INTERNAL`(500)。
- **SSR**：所有异步操作失败用**顶部赭石描边提示条**（`.flash-bar--warn`），文案格式「发生了什么 + 我该做什么」；flash 通过签名 Cookie `zs_flash`（1 次性、30 秒过期）传递，读完即删。
- **空态**：三件套「图示 + 一句解释 + 一个主操作」（`.empty`），禁止只写"暂无数据"。
- 抛错位置：`services` 抛 `AppError(code, message, status)`（定义在 `app/api/__init__.py`，`main.py` 注册处理器 → JSON 或错误页）；路由不写 try/except。

### 11.5 CSRF

- 会话 Cookie：`HttpOnly` + `SameSite=Lax` + `Path=/`；`Secure` 在 `http://127.0.0.1` 下不设。
- 所有非 GET 请求（`/api/*` 与表单 POST）经过 `security.verify_origin(request)`：校验 `Origin`（缺失时回落 `Referer`）的 host+port 与 `request.base_url` 一致，不一致返回 403。**不使用 CSRF token**（同源 + SameSite=Lax 已覆盖演示场景，且减少 3 个模板隐藏字段的维护成本）。
- 例外：`/s/{code}` 的 POST 不校验 Origin（外部访客可能从任意来源打开，且不携带会话 Cookie），代价是投递箱可被脚本刷——演示版可接受，限流用 `TTLCache` 按 IP 每分钟 10 次。

### 11.6 模板禁止硬编码

- 上下文统一由 `deps.ctx(request, **extra)` 构造，必含：`app_name` `app_name_login` `app_name_admin` `theme` `user` `admin` `nav_active` `flash` `force_mobile` `demo_badge`。
- `demo_badge = "演示数据：展示 36 / 统计口径 1,286"` 由 `services/stats.py` 提供，在 G2 表头、G1 KPI 脚注渲染；D1 的 328/96/4/12.4GB 全部来自查询与 `quota`。
- 唯一允许的字面量：ICP 备案号（`京ICP备00000000号-1`，常量 `ICP_TEXT` 放 `config.py`）、品牌文案（`你的东西，都在这儿。` 等静态营销文案）、KPI 涨跌文案（存 `stat_snapshot.delta_text`）。

### 11.7 日志与埋点位置（统一，禁止散落）

| 事件 | 写入位置 | 表 |
|---|---|---|
| 登录成功/失败 | `services/auth.login()` 末尾 | `login_log` |
| 新设备登录通知 | `services/auth.login()` → `audit.enqueue_outbox()` | `outbox` |
| 文件上传/下载/删除/还原/彻底删除/移动/重命名 | `services/file.*()` commit 之后 | `activity_log`（`FILE_*`） |
| 笔记新建/保存/删除 | `services/note.*()` commit 之后 | `activity_log`（`NOTE_*`；**自动保存合并写，同一笔记 60s 内只记 1 条**） |
| 空间成员变更/移除/新建空间 | `services/permission` 调用方 `services` 内 | `activity_log`（`MEMBER_*`/`SPACE_*`） |
| 分享链接创建/停用/访问 | `services/share.*()` | `activity_log` + `share_link.access_count` |
| 占位功能点击 | `POST /api/placeholder` | `activity_log`（`PLACEHOLDER_CLICKED`，`detail.feature`） |
| 后台决策/配额变更/禁用/导出/检查链失败 | `services/review`、`services/audit` | `audit_log`（哈希链，**唯一入口 `audit.append()`**） |

- 应用日志：`logging.getLogger("app")`，INFO 记录启动/seed 结果，WARNING 记录 403/429，ERROR 记录未捕获异常（`main.py` 的 handler 里 `logger.exception`）。**不打印密码、Cookie、提取码**。

### 11.8 SQLAlchemy 2.1 注意事项（本机实测差异）

1. `AsyncSession` **没有** `exec_driver_sql()` —— 原生 SQL 一律 `await session.execute(text("..."))`。
2. 统一 `async_sessionmaker(expire_on_commit=False)`（否则 commit 后访问 ORM 属性会触发 `MissingGreenlet`）。
3. SQLite 需显式开启外键与 WAL（在 `connect` 事件里 `PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL`）。
4. 关系加载一律显式 `selectinload`，禁止依赖隐式懒加载（异步下会崩）。
5. `create_all` 不处理列变更：改字段必须删 `data/app.db` 重建（演示期可接受，README 写明）。
6. JSON 字段用 `Text` + `json.dumps(ensure_ascii=False)`，**不用 `JSON` 类型**（避免 SQLite JSON1 版本差异）。

### 11.9 其他跨文件约定

- 路由命名：`app/web/*` 用 `APIRouter` 无前缀；`app/api/*` 用 `APIRouter(prefix="/api")`；两处都在 `app/main.py` 注册。
- 模板命名：页面 `{area}/{page}.html`，片段全部写成 `macros.html` 里的宏并以 `{% import %}` 引入（不建 `partials/` 目录，控制文件数）。
- 静态资源指纹：无（`/static/css/app.css?v=1` 手动版本号，避免浏览器缓存旧 CSS）。
- 所有页面的 `<title>`：前台 `{{ page_title }} · {{ app_name }}`，登录 `{{ page_title }} · {{ app_name_login }}`，后台 `{{ page_title }} · {{ app_name_admin }}`。
- 可访问性：每个图片 `alt`；纯装饰 `aria-hidden="true"`；所有 button 有可读文案或 `aria-label`；抽屉/模态 `role="dialog" aria-modal="true"` + 焦点陷阱 + Esc 关闭。

---

## 12. 风险与待明确事项（每条已给默认处理，不需回复确认）

| # | 事项 | 影响 | **默认处理（直接这么做）** |
|---|---|---|---|
| R1 | 品牌名三处不一致（纸间 / 知远空间 / 纸间·管理后台） | 全部 16 页标题、logo、页脚 | 按 PRD Q1 默认：三个常量 `APP_NAME="知远空间"`、`APP_NAME_LOGIN="纸间"`、`APP_NAME_ADMIN="纸间 · 管理后台"`，模板**只准引用常量**；一行可切换 |
| R2 | 域名与分享短链是占位（`space.zhiyuan.dev`），备案号是假号 | D4/M4 链接卡、页脚、`/s/*` 是否需外网可达 | 链接卡显示完整文案，点击/复制均指向**站内真实路径** `/s/{code}`（保证不是死链）；备案号常量 `ICP_TEXT="京ICP备00000000号-1"`。**不部署公网** |
| R3 | 设计稿字体 Inter / Inter Tight / JetBrains Mono 无法离线获取 | 全站字形差异 | 字体栈首选设计稿字体名 + 系统中文字体回退，不引入字体文件；验收以字号/字重/字距/行高一致为准 |
| R4 | 密码与提取码存储强度取舍 | 安全 | 密码 argon2id；**提取码演示期明文存储**（设置层要回显），在 `share_link.access_code` 注释与 README 中标注"生产须改哈希"；不为此增加额外表 |
| R5 | "1,286 用户 / 84,532 文件" 与真实行数（36 / 340）不一致，可能被 QA 判为造假 | G1/G2 数字验收 | 双轨制：KPI 与 chips 总数读 `stat_snapshot`（口径），表格与列表显示真实行数，并在 G2 表头渲染 `演示数据：展示 36 / 统计口径 1,286`；D1 的 328/96/4/12.4GB **全部走真实查询**（不含口径数字），因此 D1 与设计稿天然一致 |
| R6 | 缩略图/PDF 预览/媒体模糊揭示的边界 | D2 抽屉、G3/G5 面板 | PNG/JPG 用 Pillow 生成 160px 真实缩略图；PDF/DOCX/MP4 显示类型图标块（不渲染内容）；审核媒体用「同图缩放 + CSS `filter:blur(12px)` + 遮罩点击揭示」，不引入任何预览库 |
