# 个人空间网站：Python Web 分阶段开发流程方案

> 版本：v1.2 ｜ 定位：给开发者照着执行的作战地图 ｜ 配套文档：《个人空间网站_需求与技术选型调研报告.md》《个人空间网站 UI 设计方案.pdf》
>
> v1.2 修订（用户拍板：**哪个简单用哪个，不为"零 Node"牺牲开发体验**）：§1.4 改为「Node.js 使用策略」，默认改为**务实混用路线**——前端工具链用 **npm + Vite + Tailwind**（HMR 与 `tsc` 完整可用），协同服务端用 **y-websocket（官方实现，跑在 Docker 容器内）**；pycrdt-websocket 降级为备选方案。同步修订 §1.1、§1.2、§1.3、Stage 0/4/7 文件清单、§5.1–§5.3。
>
> v1.1 修订（历史）：新增 §1.4「Node.js 依赖盘点与纯 Python 路线」，当时默认零 Node；v1.2 已按用户决策翻转，盘点表与"浏览器 JS ≠ Node"的认知纠正保留。
>
> 总原则：**每一步都能独立跑起来、独立验收；先简单后难；不做超阶段的功能。**

---

## 目录

1. 技术栈最终选型（锁定 Python Web）
2. 分阶段开发路线（Stage 0 → Stage 8）
3. 数据模型（演进式设计）
4. 关键流程时序图（大文件上传）
5. 依赖包清单与技术债务预告
6. 工作量估算与风险清单
7. 待用户拍板事项

---

# 1. 技术栈最终选型（Python Web 锁定）

## 1.1 选型结论总表

| 层 | 结论 | 理由（一句话） |
|---|---|---|
| Web 框架 | **FastAPI**（async）+ 路由按模块拆 `APIRouter` | 异步 IO 对文件/存储代理场景友好；自动生成 OpenAPI 文档（P2 开放 API 直接受益） |
| SSR 模板 | **Jinja2**（FastAPI 原生集成） | 早期页面服务端渲染，零构建、最快跑通 |
| ORM / 迁移 | **SQLAlchemy 2.0（async）+ Alembic** | async 与 FastAPI 配套；Alembic 从第一天启用，表演进全靠 migration，禁止手改库 |
| 异步任务 | **Celery + Redis broker** | 缩略图、转码、清理回收站、邮件发送全走队列；Celery 生态最成熟，资料最多 |
| 缓存 / 会话 / 限流 / 配额计数 | **Redis** | 一物四用，减少组件数 |
| 数据库 | **PostgreSQL 16+** | JSONB + 全文检索（tsvector + pg_trgm）+ 递归 CTE（目录树），一个库覆盖 P0/P1 全部检索需求 |
| 对象存储 | **只依赖 S3 API**；开发期 Docker 起 **RustFS**，生产切阿里云 OSS / 腾讯 COS | ⚠️ MinIO 已归档停用；业务代码只允许 import 自己的 `StorageService` 抽象，禁止直接散落 boto3 调用 |
| 搜索 | 阶段内用 **PG FTS**；Stage 7 后再评估 **Meilisearch** | 百万行内 PG 够用，零额外组件 |
| 认证 | **Session Cookie（HttpOnly+Secure+SameSite=Lax）+ Argon2id 密码哈希** 为基线；Passkey（`webauthn` 库）与 TOTP 2FA（`pyotp`）放 Stage 6 之后 | 调研报告第四章第 9 条；先跑通主流程，再补安全增强 |
| 协同编辑 | **Yjs 生态**；协同服务端用 **y-websocket（官方 Node 实现，Docker 容器部署）**，Python 侧负责房间 ticket 鉴权与快照持久化 | 官方参考实现文档与示例最多，排障最省力；容器化后服务器宿主机无需安装 Node（见 §1.4、§5.3）。备选：pycrdt-websocket（纯 Python，协议兼容，约 1 人日可切） |
| 部署 | **Docker Compose**（app / postgres / redis / rustfs / celery-worker / flower）一套文件从开发用到小规模生产 | 单机 2C4G 起步；后期再拆 |
| 代码质量 | ruff + mypy（宽松档）+ pytest | 个人项目也要保住底线，否则 Stage 4 以后重构成本爆炸 |

## 1.2 前端渐进式路线（本方案最关键的决策）

### 结论

**"SSR 打底、按需长岛"**：整站生命周期内，Jinja2 服务端渲染 + HTMX + Alpine.js 始终是骨架；重前端（Vue3 SPA）**以"岛屿"方式按路由局部挂载**，只覆盖真正需要重交互的页面，且一旦引入便与 SSR 长期共存，**永不整站重写**。

### 三档前端形态

| 档位 | 技术 | 覆盖页面 | 引入阶段 |
|---|---|---|---|
| L0 纯 SSR | Jinja2 模板 + Tailwind | 登录/注册、个人资料、设置、分享公开页、管理后台 | Stage 0 起 |
| L1 SSR + 轻增强 | + HTMX（局部刷新/表单提交）+ Alpine.js（下拉、弹窗、Tab） | 备忘录列表、文件列表（基础版）、成员管理 | Stage 2 起 |
| L2 SSR 壳 + SPA 岛 | 页面仍由 Jinja2 渲染外壳（侧栏、顶栏），指定 `<div id="spa-root">` 挂载 Vue3 应用（**Vite 构建**，产物输出到 `static/spa/`，见 §1.4） | 云空间文件管理器（虚拟滚动/拖拽上传/任务管理器）、笔记编辑器（TipTap）、协同编辑 | **Stage 4 起** |

### 为什么是这个路线

1. **P0 阶段 80% 的页面是 CRUD**：登录、资料卡、笔记列表、成员表格、后台表单——这些用 SSR + HTMX 开发速度是 SPA 的 2–3 倍，且天然 SEO/首屏友好。
2. **真正需要 SPA 的只有两类页面**：
   - **文件管理器**：虚拟滚动（万级目录）、拖拽上传、分片进度、多任务队列——DOM 状态复杂到 HTMX 无法胜任；
   - **富文本/协同编辑器**：TipTap + Yjs 必须活在 JS 运行时里。
   这两类页面加起来不超过 5 个路由。为 5 个路由让全站 30+ 页面背上前端构建链，是典型的过度工程。
3. **共存方式成熟**：前端构建产物是纯静态 JS/CSS，FastAPI 用 `StaticFiles` 直接托管；模板里一行 `<div data-spa="drive">` + `<script type="module" src="/static/spa/drive.js">` 即完成挂载。SSR 与 SPA 通过同一个 Session Cookie 鉴权，无跨域、无 Token 双轨制。构建器用 **Vite（S4 起，HMR 与 `tsc` 完整可用）**；Node 只存在于开发机与 Docker 容器内，**生产服务器宿主机不需要安装 Node**（§1.4）。

### 引入重前端的明确触发节点

| 节点 | 触发需求 | 动作 |
|---|---|---|
| **Stage 4** | 分片上传需要 Web Worker 算哈希、并发控制、断点状态机；大目录需要虚拟滚动 | 创建 `frontend/`（Vue3 + Vite + TS，`npm create vite` 一句话起），首个岛屿：文件管理器 `/drive` |
| **Stage 7** | 笔记需要富文本（TipTap）与协同（Yjs） | 第二个岛屿：笔记编辑器 `/notes/{id}`（列表页仍 SSR） |
| 不做的事 | 个人主页、分享页、后台 **永远保持 SSR** | — |

### 认证落地取舍

| 能力 | 阶段 | 说明 |
|---|---|---|
| Session Cookie 基线 + 渐进延迟防爆破 + 登录审计 | Stage 1 | 调研报告第 9 条，第一天就做好，事后补最痛 |
| 邮箱验证码注册 / 找回密码（统一模糊文案） | Stage 1 | |
| 手机号 + 短信验证码 | Stage 8（上线前） | 依赖实名与备案，且短信要钱；开发期用邮箱足够 |
| TOTP 2FA（自适应触发，非强制） | Stage 6 | 共享空间出现后才有资产值得保护 |
| Passkey | Stage 7 | 体验好但调试成本高，不挡主流程 |
| 第三方 OAuth | Stage 8+ | 视上线渠道决定 |

## 1.3 部署形态

```yaml
# docker-compose.yml 服务演进
# Stage 0: app + postgres + redis + rustfs
# Stage 3: + celery-worker + flower(可选)
# Stage 7: + collab (y-websocket 官方镜像，Node 在容器内，宿主机无需装 Node)
# 生产: 同一套 compose 文件 + .env 切换 S3 endpoint 到云 OSS
# 注: 前端 Vite 构建在开发机/CI 完成，产物为静态文件，生产环境不跑构建进程
```

## 1.4 Node.js 使用策略（v1.2：哪个简单用哪个）

### 1.4.1 先纠正两个关键认知

**认知一：「浏览器里的 JS」≠「服务器上的 Node」。** 本方案里有大量 JavaScript——HTMX、Alpine、TipTap、Yjs、PDF.js——但它们全部**运行在浏览器里**，只是以静态文件（本地 vendor 或 Vite 构建产物）形式被 FastAPI 托管，与 Node.js 毫无关系。"技术栈用 Python Web"指的是**服务端用 Python 写**，不意味着前端不能有 JS，也不意味着不能用 Node 做工具。

**认知二：「开发机装 Node」≠「生产服务器装 Node」。** Vite 构建在开发机或 CI 上完成，产物是纯静态 JS/CSS；协同服务端跑在 Docker 容器里。**服务器宿主机从头到尾不需要 `apt install nodejs`**——Node 只存在于开发机和容器镜像内部。

### 1.4.2 Node 接触点盘点表（v1.2 决策）

| # | 接触点 | 出现阶段 | 性质 | v1.2 决策 |
|---|---|---|---|---|
| 1 | Tailwind CSS 构建 | S0 起 | 仅构建期（开发机） | ✅ **用 npm 版 `tailwindcss`**：`npm i -D` 一条命令，比下载 40MB standalone 二进制再手动管版本更简单 |
| 2 | Vue3 SPA 岛构建 | S4 起 | 仅构建期，产物静态 | ✅ **用 Vite**：HMR、`tsc` 类型检查、Vue SFC 开箱即用；比"esbuild 独立二进制 + 自写 watch 脚本"简单得多 |
| 3 | Yjs 协同服务端 | S7 | 生产运行时（**容器内部**） | ✅ **用 y-websocket 官方实现**：文档与示例最多、排障最省力；以 Docker 容器运行。备选：pycrdt-websocket（见 1.4.4） |
| 4 | OnlyOffice / Collabora（P2） | P2 | 与 Node 无关 | Docker 镜像整体部署（OnlyOffice 服务端实为 .NET/Java，Collabora 为 C++），不构成 Node 依赖 |
| 5 | TipTap / Yjs / PDF.js / HTMX / Alpine | 各阶段 | **浏览器 JS，非 Node** | 由 Vite 打包进静态产物，服务器无需 Node |

**结论：Node 只出现在「开发期的构建工具链」和「S7 协同容器的镜像内部」两处，服务器宿主机永远不需要安装 Node。**

### 1.4.3 逐环节取舍：为什么这些地方 Node 版更简单

| 环节 | Node 版 | 零 Node 版 | 判断 |
|---|---|---|---|
| CSS 构建 | `npm i -D tailwindcss`，一条命令 | 下载 Tailwind standalone 二进制（~40MB） | **Node 版更简单**：npm 装完还能随 `package.json` 锁版本；二进制要手动下载、手动升级、写脚本管理 |
| SPA 打包 | Vite：HMR 热更新、Vue SFC 开箱、`tsc` 查类型 | esbuild 独立二进制：无 HMR，需自写 watch + reload 脚本，且不查类型 | **Node 版更简单**：岛屿虽少，但**文件管理器是最难调的一类 UI**（分片进度、虚拟滚动、多任务队列），没有 HMR 的调试损失是实打实的 |
| 协同服务端 | `y-websocket`（Yjs 官方参考实现） | `pycrdt-websocket`（纯 Python，协议兼容） | **两者难度接近，选 Node 版**：文档与社区示例最多、排障最省力；且 S4 起项目已有 Node 工具链，此处不新增技术栈种类 |
| 生产运维面 | 多起一个协同容器 | 少一个容器 | 代价仅一个轻量容器，换来开发体验提升，值 |

**结论（v1.2）**：**工具链交给 Node，业务代码留在 Python。** 不为了"技术栈纯粹"而放弃 HMR 和类型检查——那是用开发效率换意识形态，不划算。

### 1.4.4 分阶段落地

| 阶段 | Node 状态 | 做法 |
|---|---|---|
| S0–S3 | 开发机需要 Node（仅构建 CSS） | `npm i -D tailwindcss` + `npx tailwindcss` 构建；HTMX/Alpine 用 npm 装后 vendor 到本地 |
| S4–S6 | 开发机需要 Node（Vite） | `frontend/` 走标准 Vite 工程（Vue3 + TS + HMR），`npm run build` 产物输出到 `static/spa/` |
| S7 | 开发机 + 协同容器 | 协同用 y-websocket 官方镜像；Python 侧负责房间 ticket（JWT, 5min）与快照持久化 |
| P2（OnlyOffice 等） | 与 Node 无关 | Docker 镜像部署 |

⚠️ **边界原则**：Node 只当工具用，**不在 Node 里写业务逻辑**。路由、鉴权、权限、存储、配额、审计全部留在 Python 侧；Node 侧最多写几十行 y-websocket 的鉴权适配。

### 1.4.5 备选：pycrdt-websocket（想彻底去掉生产 Node 进程时启用）

- 由 Jupyter 官方组织（jupyter-server）维护，**JupyterLab / Notebook 7 的实时协同（jupyter-collaboration）即建于其上**，有大规模生产验证。
- PyPI 月下载约 85 万，纯 Python wheel，依赖仅 anyio + pycrdt + pycrdt-store，MIT 协议，持续发版。
- **协议与 Yjs 完全兼容**：前端仍用官方 `y-websocket` 客户端库连接，只换服务端，前端代码零改动。
- 风险点：高并发（单房间数百人）性能数据不充分——个人空间的协同场景远低于此阈值。

**切换成本：约 1 人日。** 接口已隔离在两点——① 协同房间鉴权 ticket（JWT, 5min）② 快照持久化 API——换服务端实现时 Python 业务代码不动。**先上 y-websocket，日后想换成纯 Python 随时可以。**

---

# 2. 分阶段开发路线

## 2.0 阶段总览

```mermaid
graph LR
    S0["S0 项目骨架<br/>3-4人日"] --> S1["S1 账号体系<br/>6-8人日"]
    S1 --> S2["S2 备忘录 MVP<br/>6-8人日"]
    S2 --> S3["S3 云空间基础<br/>8-10人日"]
    S3 --> S4["S4 大文件三件套<br/>10-12人日"]
    S4 --> S5["S5 分享与预览<br/>6-8人日"]
    S5 --> S6["S6 共享空间与权限<br/>10-12人日"]
    S6 --> S7["S7 笔记增强与协同<br/>10-15人日"]
    S7 --> S8["S8 后台与合规上线<br/>12-15人日"]
```

| 阶段 | 一句话目标 | 前端档 | 工作量 |
|---|---|---|---|
| S0 项目骨架 | 打开浏览器能看到带设计系统的首页 | L0 | 3–4 人日 |
| S1 账号体系 | 注册/登录/找回，进入个人空间首页 | L0 | 6–8 人日 |
| S2 备忘录 MVP | 写 Markdown 笔记、搜索、回收站 | L1 | 6–8 人日 |
| S3 云空间基础 | 传文件、建目录、回收站、配额 | L1 | 8–10 人日 |
| S4 大文件三件套 | 分片/断点/秒传/直传，SPA 岛登场 | **L2** | 10–12 人日 |
| S5 分享与预览 | 分享链接 + 图片/PDF/视频预览 + 打包下载 | L1+L2 | 6–8 人日 |
| S6 共享空间与权限 | 团队空间、成员角色、活动流 | L1 | 10–12 人日 |
| S7 笔记增强与协同 | 富文本、版本历史、Yjs 协同 | L2 | 10–15 人日 |
| S8 后台与合规上线 | 管理后台六页、审核队列、备案上线 | L0 | 12–15 人日 |

合计约 **71–92 人日**（个人开发、含自测，不含备案等待时间）。

---

## Stage 0 · 项目骨架与基础设施

- **阶段目标**：`docker compose up` 之后，浏览器打开 `localhost:8000` 能看到带完整设计令牌（UI 稿 §8.3）的首页骨架，健康检查接口返回全绿。
- **为什么现在做**：所有后续阶段都踩在这套骨架上；把"配置管理、迁移、静态资源、模板基座"一次性定好，后面每个阶段只管写业务。
- **功能范围（做）**：项目骨架、Docker Compose（app/postgres/redis/rustfs）、Alembic 初始化、配置分层（`.env` + `config.py`）、Jinja2 基座模板（含设计令牌 CSS、响应式断点 §8.2）、Tailwind CLI 构建链、ruff/mypy/pytest、健康检查页。
- **本阶段不做**：任何业务表、任何认证、任何前端框架。
- **涉及数据表**：无（只有 `alembic_version`）。
- **文件清单**：

| 文件 | 职责 |
|---|---|
| `docker-compose.yml` | 起 app/postgres/redis/rustfs 四服务 |
| `.env.example` | 全部配置项样例（DB DSN、Redis、S3 endpoint/密钥、SECRET_KEY） |
| `pyproject.toml` | 依赖与 ruff/mypy 配置 |
| `alembic.ini` + `alembic/env.py` | 迁移基座（async 模板） |
| `app/main.py` | FastAPI 入口：挂路由、StaticFiles、异常处理、健康检查 |
| `app/config.py` | pydantic-settings 配置类 |
| `app/db/session.py` | async engine / session 工厂 |
| `app/core/exceptions.py` | 统一异常 → `{code, data, message}` 响应 |
| `app/web/views.py` | SSR 页面路由（首页） |
| `app/templates/base.html` | 基座模板：240 侧栏 + 主区栅格、断点、深浅色 |
| `app/templates/index.html` | 首页骨架 |
| `app/static/css/tokens.css` | 设计令牌（色板/字体/圆角/间距，照抄 UI 稿 §8.3） |
| `app/static/vendor/htmx.min.js`、`alpine.min.js` | 本地化第三方 JS（不依赖 CDN，开发期离线可用） |
| `package.json` + `tailwind.config.js` | npm 安装 `tailwindcss`，`npx tailwindcss` 构建 CSS（开发机需 Node LTS，见 §1.4） |
| `tests/test_health.py` | 冒烟测试 |

- **关键技术点与踩坑**：命中设计点 ④ 的前置（目录结构先按模块切好 `api/services/models`）；⚠️ RustFS 容器要在 compose 里预创建 bucket 并开启 path-style（SDK 配 `addressing_style=path`），否则本地直传签名 404。
- **验收标准（DoD）**：① 全新机器 clone 后 `docker compose up --build` 一次成功；② `GET /healthz` 返回 db/redis/s3 三项全 ok；③ 首页在 390/768/1440 三个宽度下布局符合断点表；④ `alembic upgrade head` / `downgrade base` 可反复执行。
- **里程碑演示点**：三分钟从零拉起整套环境，展示响应式首页。

---

## Stage 1 · 账号体系与个人空间首页

- **阶段目标**：用户可以邮箱注册、登录、找回密码，登录后看到自己的个人空间首页（资料卡 + 空统计 + 空动态时间线）。
- **为什么现在做**：账号是所有数据归属的根；备忘录和云空间都挂在 `user_id` 下。**为什么不在 S0 做**：S0 必须先验证环境可跑，否则认证调试会和环境调试搅在一起。
- **功能范围（做）**：注册（邮箱+验证码）、登录/登出、找回密码（统一模糊文案）、渐进延迟防爆破（Redis 计数）、登录日志、资料卡编辑（头像/昵称/简介）、个人空间首页 D1（统计卡先显示 0、快捷入口占位、右侧动态栏占位）。
- **本阶段不做**：❌ Passkey、2FA、OAuth、手机号、设备管理（见 §1.2 取舍表）；❌ 仪表盘 Widget 拖拽（P2）。
- **涉及数据表**：`user`、`email_verification`、`login_log`。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `app/models/user.py` | User / EmailVerification / LoginLog |
| `app/schemas/auth.py` | 注册/登录/找回的 pydantic 模型 |
| `app/core/security.py` | Argon2id 哈希、Session 签发与校验、渐进延迟 |
| `app/deps.py` | `get_current_user` 依赖注入 |
| `app/services/mail.py` | 邮件发送抽象（开发期写 MailHog/控制台，生产 SMTP） |
| `app/api/auth.py` | `/api/auth/register|login|logout|forgot|reset` |
| `app/api/profile.py` | 资料卡读写、头像上传（走 S3 预签名，小文件可直传应用） |
| `app/web/auth_views.py` | 登录/注册/找回/会话过期 四个 SSR 页（L1/L2 设计稿） |
| `app/web/dashboard.py` | 个人空间首页（D1） |
| `app/templates/auth/*.html`、`dashboard.html` | 模板 |
| `alembic/versions/0001_user.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 **⑨（会话与风控基线，全量照做）**；⚠️ 找回密码无论账号是否存在返回同一文案；⚠️ `autocomplete` 属性按调研报告第 5 条写对；⚠️ 头像裁剪上传后记得删旧对象，不然存储泄漏。
- **验收标准**：① 完整走完 注册→验证→登录→改资料→登出→找回密码 闭环；② 连续失败 5 次触发延迟且日志有记录；③ Cookie 带 `HttpOnly; Secure; SameSite=Lax`；④ 移动端登录页主按钮在拇指区（L2 稿）。
- **里程碑演示点**：注册一个账号，登录后看到"我的空间"首页。

---

## Stage 2 · 备忘录 MVP

- **阶段目标**：用户能创建/编辑 Markdown 笔记，用笔记本和标签组织，全局搜索标题+正文，删除进回收站 30 天可还原。
- **为什么现在做**：备忘录是全站最轻的 CRUD 模块，用它把"列表页 + 详情页 + HTMX 交互"的模式跑通，给 S3 云空间当模板。**为什么不在 S1 前做**：笔记必须挂在用户下。
- **功能范围（做）**：笔记 CRUD（Markdown + 实时预览）、笔记本/标签、PG 全文搜索（tsvector + pg_trgm 中文按 trigram 兜底）、回收站（软删 + 30 天定时清理）、D3 页面（320 笔记列表 + 编辑器双栏）。
- **本阶段不做**：❌ 富文本/TipTap、版本历史、双向链接、笔记共享、AI、离线 PWA（全在 S7/P2）；❌ 图片粘贴上传（等 S3 存储抽象出来后做，S3 阶段补）。
- **涉及数据表**：`notebook`、`note`、`tag`、`note_tag`。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `app/models/note.py` | Notebook / Note / Tag / NoteTag（Note 带 `search_vector` 触发器列） |
| `app/api/notes.py` | 笔记/笔记本/标签 CRUD、搜索、回收站操作 |
| `app/services/search.py` | PG FTS 封装（`to_tsvector` + `pg_trgm` 混合打分） |
| `app/web/note_views.py` | D3 页面 SSR |
| `app/templates/notes/*.html` | 列表、编辑器、回收站 |
| `app/static/js/md-editor.js` | 轻量 Markdown 编辑器（textarea + marked 预览 + 快捷键，Alpine 管理状态） |
| `app/tasks/celery_app.py` + `app/tasks/cleanup.py` | Celery 引入 + 回收站定时清理 |
| `alembic/versions/0002_note.py` | 迁移（含 FTS 索引与触发器 SQL） |

- **关键技术点与踩坑**：⚠️ 中文 FTS：`simple` 分词对中文效果差，采用 `to_tsvector('simple')` + `pg_trgm` 双索引，查询时 OR 合并打分——这是百万行内性价比最高的方案；⚠️ Celery 任务幂等（清理任务可重入）；命中设计点 ⑥ 的前置（任务队列就位）。
- **验收标准**：① 创建 100 篇笔记后搜索中文关键词 P95 < 300ms；② 删除→回收站→还原→再删除→30 天清理任务可手动触发验证；③ 列表页 HTMX 局部刷新无整页闪动。
- **里程碑演示点**：现场写一篇带代码块的笔记，搜索秒出，删了还能找回来。

---

## Stage 3 · 云空间基础（目录树 + 普通上传下载 + 配额）

- **阶段目标**：用户在自己的云空间里建文件夹、上传/下载/重命名/移动/删除文件（单文件 ≤50MB 走应用中转），回收站与配额条生效，D2 文件列表页（列表/网格 + 右侧详情抽屉）上线。
- **为什么现在做**：文件元数据模型（`file_node`）是分享、共享空间、预览的共同地基，必须先行。**为什么不和 S4 合并**：S4 的直传/分片是全项目最难链路，先用"应用中转小文件"把目录树/配额/回收站跑通，S4 只替换上传通道，不动数据模型。
- **功能范围（做）**：`StorageService` S3 抽象层（唯一允许碰 boto3 的地方）、`file_node` 目录树 CRUD、小文件上传（应用中转）/下载（302 到预签名 URL）、回收站、配额统计（Redis 增量 + 每日对账）、D2 页面 SSR 版（HTMX 交互）。
- **本阶段不做**：❌ 分片/断点/秒传（S4）；❌ 预览与缩略图（S5）；❌ 分享（S5）；❌ 版本历史（S7）。
- **涉及数据表**：`file_node`、`quota_usage`。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `app/services/storage.py` | S3 抽象：`put/get/delete/presign_get/presign_put/multipart_*` |
| `app/models/file.py` | FileNode / QuotaUsage |
| `app/services/quota.py` | Redis 增量计数 + 对账任务接口 |
| `app/services/file_service.py` | 目录树业务逻辑（移动/复制/软删/面包屑） |
| `app/api/files.py` | 文件 CRUD、上传下载、回收站 |
| `app/web/drive_views.py` | D2 页面 SSR |
| `app/templates/drive/*.html` | 列表/网格、详情抽屉、回收站 |
| `app/tasks/quota.py` | 每日对账 Celery 任务 |
| `tests/test_storage.py` | 用 RustFS 容器跑集成测试 |
| `alembic/versions/0003_file.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 **②（直传架构——下载先行，302 预签名）**、**③（目录模型，见 §3 选型结论）**、**⑤（配额不实时 SUM）**；⚠️ 配额规则第一天就按调研报告 §7.1 五条实现（谁上传计谁、回收站占配额、缩略图不计）；⚠️ S3 key 用 `u{user_id}/{uuid}` 不带原始文件名，避免改名/编码坑，原始名只存 DB；⚠️ 软删文件的对象存储清理走异步任务，不在请求里删。
- **验收标准**：① 目录树 5 层嵌套移动/复制正确；② 上传 50MB 文件成功且配额条实时更新；③ 删除进回收站仍占配额，清空后释放；④ 下载链是 302 到带签名的 S3 URL，应用服务器不承载文件流。
- **里程碑演示点**：搭出一个能用的"我的网盘"，传一整个文件夹的本地文档上去。

---

## Stage 4 · 大文件三件套（分片 / 断点续传 / 秒传）+ 前端 SPA 岛登场

- **阶段目标**：100MB–2GB 文件走"预签名直传 + 分片并发 + 断点续传 + 秒传"，上传任务管理器可暂停/重试/关页后续传；文件管理器升级为 Vue3 SPA 岛。
- **为什么现在做**：S3 的元数据与配额已稳定，本阶段只替换"上传通道"这一件事，风险可控。**这是引入重前端的触发节点**（§1.2）：分片状态机、Web Worker 哈希、虚拟滚动——HTMX 到此为止。
- **功能范围（做）**：S3 Multipart 全流程 API（check/init/sign-part/report/complete/abort）、秒传（sha256 去重）、断点续传（服务端分片状态 + 客户端 localStorage 任务快照）、上传任务管理器、大目录虚拟滚动、拖拽上传（含文件夹）、`frontend/` Vue3 工程初始化并挂载 `/drive`。
- **本阶段不做**：❌ 下载打包、预览（S5）；❌ 并发数的智能调度（固定 4–6 路即可）；❌ 上传限速。
- **涉及数据表**：新增 `upload_session`（分片状态）；`file_node` 加 `sha256`、`size` 索引（秒传用）。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `frontend/`（Vite 工程：`vite.config.ts`、`package.json`） | Vue3 + TS + Vite（HMR 与 `tsc` 可用，见 §1.4）；`npm run build` 产物输出 `app/static/spa/` |
| `frontend/src/main.ts`、`src/api/client.ts` | 入口与 API 封装（同源 Session Cookie，无 Token） |
| `frontend/src/views/Drive.vue` | 文件管理器岛（替换 SSR 版 `/drive` 主区） |
| `frontend/src/uploader/chunker.ts` | 分片切割（4–8MB 动态档） |
| `frontend/src/uploader/hash.worker.ts` | Web Worker + SparkMD5 增量哈希，不卡 UI |
| `frontend/src/uploader/task-store.ts` | 任务队列：暂停/重试/并发 4–6 路/快照持久化 |
| `frontend/src/components/VirtualList.vue` | 虚拟滚动（或直接用 `@tanstack/vue-virtual`） |
| `app/models/upload.py` | UploadSession |
| `app/services/upload_service.py` | 秒传检查、multipart 编排、合并登记 |
| `app/api/upload.py` | `/api/upload/check|init|sign-part|report|complete|abort` |
| `app/templates/drive_shell.html` | SSR 外壳 + `<div data-spa="drive">` 挂载点 |
| `alembic/versions/0004_upload.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 **①（三件套全套）**、**②（直传）**、**⑧（虚拟滚动 + 任务管理器）**；⚠️ 分片 ETag 必须在 complete 时全量回传并按序排列，S3 才接受合并；⚠️ `abort` 必须真调 S3 AbortMultipartUpload，否则未合并分片在存储侧持续计费（RustFS/OSS 都一样）——配生命周期规则兜底自动清 7 天前的未完成分片；⚠️ 秒传要校验 `sha256 + size` 双字段，防哈希碰撞伪造；⚠️ 配额检查放在 init 时（预估）+ complete 时（实算）两次。
- **验收标准**：① 上传 1GB 文件中途刷新页面，重选同一文件后从断点继续，总传输量不超过"缺失分片"大小；② 同一文件二次上传 3 秒内秒传完成；③ 8 个文件并发上传任务互不干扰，可单独暂停；④ 1 万条目录列表滚动不卡（虚拟滚动）。
- **里程碑演示点**：拖一部 1.5GB 视频进去，中途拔网线再插回，续传完成；再拖一遍，秒传。

---

## Stage 5 · 分享链接与在线预览

- **阶段目标**：用户能对文件/文件夹生成分享链接（密码/有效期/次数），外部访客打开公开页预览或下载；站内图片/PDF/Markdown/视频可直接预览；多文件打包 ZIP 下载。
- **为什么现在做**：文件链路（S3/S4）已完整，分享与预览是**纯增量**，不改任何已有表结构。**为什么在共享空间（S6）前做**：分享链接是"个人对外"的轻分享，数据模型简单；共享空间是"多人对多人"的重协作，权限模型依赖前者沉淀的防盗链/签名经验。
- **功能范围（做）**：`share_link` CRUD、公开访问页（SSR，免登录）、提取码/有效期/下载次数/仅预览、缩略图异步流水线（Pillow + FFmpeg 抽帧）、PDF.js 与视频 HLS 预览页、ZIP 流式打包下载、防盗链（签名 URL + Referer + 单 IP 限流）。
- **本阶段不做**：❌ 水印、"投递箱"匿名上传（S6 后补）；❌ Office 在线预览（依赖 OnlyOffice，P2 另行立项）；❌ 相册时间线（P2）。
- **涉及数据表**：`share_link`；`file_node` 加 `thumb_status`。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `app/models/share.py` | ShareLink |
| `app/services/share_service.py` | 链接签发/校验/计数 |
| `app/api/share.py` | 创建/管理分享链接 |
| `app/web/public_share.py` | 公开页 SSR（免登录，独立模板不带侧栏） |
| `app/api/preview.py` | 预览内容与缩略图获取（带签名校验） |
| `app/services/thumbnail.py` + `app/tasks/thumbnails.py` | 缩略图流水线（图片 Pillow / 视频 FFmpeg 抽帧，>50MB 视频跳过） |
| `app/core/ratelimit.py` | Redis 滑动窗口限流（预览/下载接口） |
| `frontend/src/views/Preview.vue` | 预览组件（PDF.js、HLS.js 封装），挂在分享页与 drive 岛 |
| `alembic/versions/0005_share.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 **⑥（缩略图异步 + 阈值）**、**⑦（防盗链三件套）**；⚠️ 公开页必须走独立鉴权中间件，严禁复用 `get_current_user`（免登录场景）；⚠️ ZIP 打包用流式 `zipstream` 边下边压，禁止在磁盘生成临时整包；⚠️ 视频 HLS 转码很贵，第一版只做 MP4 直读 + 抽帧缩略图，HLS 转码列为可选增强。
- **验收标准**：① 带提取码的分享链接，错码/过期/超次数各有明确提示页；② 图片目录分享后访客看到缩略图网格，点原图带签名防盗链；③ 外部 curl 盗链被 Referer/签名拦截；④ 20 个文件打包下载内存占用平稳（流式）。
- **里程碑演示点**：手机微信里打开一个分享链接，直接预览照片和 PDF。

---

## Stage 6 · 共享空间与权限（协作版核心）

- **阶段目标**：用户可创建共享团队空间、邀请成员（链接/邮箱）、分配 Owner/Admin/Editor/Viewer 角色，空间内文件归空间所有，成员退出文件不丢；空间活动流可见；个人账号侧补 TOTP 2FA。
- **为什么现在做**：三种空间边界（§3.3）的前两种已在 S1/S3 落地，此时加"空间"这一 owner 类型，是对 `file_node.owner_type` 的第一次真正扩容——越早做，历史数据越少。**为什么不在 S3 就做**：单人文件都没跑稳就做多租户权限，等于在地基没干时盖二楼。
- **功能范围（做）**：`space` / `space_member` / `permission` 三表与 RBAC（空间级）+ ACL（文件级）叠加校验中间件、空间首页与成员管理（D4 稿）、邀请链接/邮件、空间配额（独立于个人配额）、活动流 `activity_log`、TOTP 2FA（自适应触发）。
- **本阶段不做**：❌ 评论/@提及/站内通知中心（S8 前用邮件兜底）；❌ 文件锁定（S7 随版本历史）；❌ 审计日志后台（S8，但 `activity_log` 表本阶段就开始写，数据不断档）。
- **涉及数据表**：`space`、`space_member`、`permission`、`activity_log`；`file_node` 的 `owner_type` 启用 `'space'` 值。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `app/models/space.py` | Space / SpaceMember / Permission / ActivityLog |
| `app/services/permission.py` | RBAC+ACL 叠加判定（纯函数，可单测） |
| `app/core/authz.py` | 数据访问层强制权限校验依赖（`require_file_perm(node, action)`） |
| `app/api/spaces.py`、`app/api/members.py` | 空间与成员 CRUD、邀请 |
| `app/services/activity.py` | 活动流写入（所有文件/成员操作埋点） |
| `app/web/space_views.py` + `app/templates/spaces/*.html` | D4 页面（SSR + HTMX，成员表格无需 SPA） |
| `app/api/twofa.py` | TOTP 绑定/验证（pyotp） |
| `alembic/versions/0006_space.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 **④（RBAC+ACL 叠加，服务端每次访问必查）**、**⑨ 的 2FA 部分**；⚠️ 权限校验做成 `deps.py` 里的依赖注入，**任何新路由默认拒绝**而非默认放行；⚠️ 空间文件配额计到空间，"谁上传计谁配额"规则在空间内不适用——上传者退出后文件仍归空间（调研报告反复强调的 Nextcloud 设计）；⚠️ 移除成员时其个人空间不受影响，仅回收其在空间内的角色。
- **验收标准**：① Viewer 调删除 API 返回 403（不是只藏按钮）；② 成员被移除后空间文件完整，其个人空间不受影响；③ 空间配额与个人配额独立计算互不占；④ 活动流完整记录"谁在何时对何文件做了什么"；⑤ 2FA 仅在新设备登录时触发。
- **里程碑演示点**：两台浏览器两个账号，在共享空间里协同传文件、改目录，活动流实时滚动。

---

## Stage 7 · 笔记增强与协同编辑

- **阶段目标**：笔记升级为 TipTap 富文本（Markdown 双向兼容）、版本历史与回滚、笔记单独共享链接、双人实时协同编辑（Yjs）；文件版本历史（保留 N 版）与文件锁定上线。
- **为什么现在做**：协同编辑是全项目技术复杂度天花板（CRDT + WebSocket + 离线合并），必须有 S6 的权限模型兜底（协同房间鉴权）和 S4 的 SPA 工程基础。**这是最后一个重前端引入点**。
- **功能范围（做）**：TipTap 编辑器岛（`/notes/{id}`）、`note_version` 快照、Yjs 协同（**y-websocket 官方服务端，Docker 容器部署** + Python 侧鉴权与快照持久化）、笔记共享链接（只读/可编辑）、文件版本历史（`file_version`）与锁定、笔记图片粘贴上传（接 S3 存储）。
- **本阶段不做**：❌ 白板/思维导图、双向链接、AI 摘要（P2）；❌ 移动端离线同步（P2 PWA）。
- **涉及数据表**：`note_version`、`file_version`、`file_lock`；`note` 加 `content_yjs_state`（二进制快照列）。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `frontend/src/views/NoteEditor.vue` + `src/editor/*` | TipTap 编辑器岛（含 Markdown 快捷键、代码块、待办） |
| `frontend/src/collab/provider.ts` | y-websocket 客户端接入 |
| `app/collab/ticket.py` | 协同房间 ticket 签发（JWT, 5min）+ 快照持久化接口，供 y-websocket 容器调用（接口隔离点，见 §1.4.5） |
| `docker/collab/Dockerfile` | y-websocket 官方服务镜像（Node 只存在于容器内，宿主机不装 Node） |
| `app/api/collab.py` | 协同房间鉴权 ticket 签发、快照持久化 API |
| `app/models/version.py` | NoteVersion / FileVersion / FileLock |
| `app/api/versions.py` | 版本列表/回滚/锁定 |
| `app/api/note_share.py` | 笔记共享链接（复用 S5 share_service） |
| `docker-compose.yml` | 新增 `collab` 服务 |
| `alembic/versions/0007_version.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 ⑧ 的延伸；⚠️ Yjs 协同服务端用 **y-websocket 官方实现**（独立容器，见 §1.4），Python 主服务只发有时效的房间 ticket（JWT, 5min），**鉴权与快照持久化接口必须与具体服务端实现解耦**，否则日后切 pycrdt 要改业务代码；⚠️ 版本快照策略：协同中每 5 分钟 + 显式保存各存一版，保留最近 50 版；⚠️ 旧 Markdown 笔记首次打开时一次性转为 TipTap JSON，保留原 MD 备份列 30 天；⚠️ 文件锁是"建议锁"（UI 强提示 + API 拒绝覆盖），不做强制 OS 级锁。
- **验收标准**：① 两个浏览器同时编辑同一笔记，内容与光标位置实时同步，断网 30 秒重连后无丢字；② 回滚到任意历史版本内容正确；③ 笔记共享链接只读模式下无法提交任何写操作；④ 文件被锁后他人上传同名/覆盖被 409 拒绝。
- **里程碑演示点**：两台电脑实时协同写一篇会议纪要，中途一人断网，恢复后自动合并。

---

## Stage 8 · 管理后台、通知与合规上线

- **阶段目标**：管理后台六页（G1–G5）上线：运营总览、用户与配额、内容审核队列、审计日志、移动端审核处理；站内通知与举报入口打通；手机号注册、备案与协议齐备后正式上线。
- **为什么最后做**：审核/审计管的是"用户产生的内容"，前面所有阶段产出的操作数据（`activity_log`、`login_log`、`share_link`）此时才有被审的对象。早做就是空后台。
- **功能范围（做）**：后台独立权限模型（超管/组管理员/只读审计员——不复用前台角色，设计点 ⑩）、用户与配额管理（禁用优先于删除）、单一 intake 审核队列（举报/机审标记合并）+ 上下文面板 + 理由码（设计点 ⑪）、append-only 审计日志（before→after 快照 + 前序哈希）、运营看板 KPI、站内通知（WebSocket 推送 + 邮件）、手机号短信注册、用户协议/隐私政策页与同意留存。
- **本阶段不做**：❌ LDAP/SSO 外部身份源（企业化时再议）；❌ 等保测评（规模化后）；❌ 机器审核的内容识别模型（第一版用关键词 + 哈希黑名单 + 举报，模型采购云厂商 API 即可）。
- **涉及数据表**：`admin_user`（独立表）、`audit_log`、`review_item`、`notification`、`report`。
- **文件清单**（增量）：

| 文件 | 职责 |
|---|---|
| `app/models/admin.py` | AdminUser / AuditLog / ReviewItem / Report / Notification |
| `app/services/audit.py` | append-only 写入 + 前序哈希链校验 |
| `app/services/review.py` | 审核队列流转（状态机 + 理由码强制） |
| `app/api/admin/*.py` | users / quota / review / audit / dashboard 五组路由 |
| `app/web/admin_views.py` + `app/templates/admin/*.html` | G1–G5（SSR 足够，后台无需 SPA） |
| `app/services/notify.py` + `app/api/notify.py` | 站内信 + WebSocket 推送 + 邮件 |
| `app/services/sms.py` | 短信验证码（云厂商 SDK，env 切换） |
| `alembic/versions/0008_admin.py` | 迁移 |

- **关键技术点与踩坑**：命中设计点 **⑨⑩⑪ 全部**；⚠️ 审计表数据库层面 `REVOKE UPDATE, DELETE`，应用层只暴露 insert；⚠️ 审核员敏感媒体默认模糊 + 点击揭示（G3 稿）；⚠️ 后台侧栏墨黑 `#14161A` 与前台视觉隔离（UI 稿 §8.3），防误操作；⚠️ 通知 WebSocket 与协同 sidecar 是两个独立服务，别合并。
- **验收标准**：① 举报 → 队列 → 处置（带理由码）→ 通知用户 → 审计可查 全链路；② 只读审计员账号能看全部日志但所有操作按钮/API 均 403；③ 审计日志任何一行被手工篡改后校验接口报警；④ 后台首屏能回答"现在有没有事要处理"。
- **里程碑演示点**：完整演示"违规文件被举报 → 管理员手机端（G5）处理 → 用户收到通知 → 审计日志留痕"。

---

# 3. 数据模型（演进式设计）

## 3.1 核心表总览与引入阶段

| 表 | 引入阶段 | 一句话职责 |
|---|---|---|
| `user` | S1 | 账号主体 |
| `email_verification` / `login_log` | S1 | 验证码 / 登录审计 |
| `notebook` / `note` / `tag` / `note_tag` | S2 | 备忘录 |
| `file_node` | S3 | **文件/文件夹统一节点（核心表）** |
| `quota_usage` | S3 | 配额账本（Redis 增量的持久化快照） |
| `upload_session` | S4 | 分片上传状态 |
| `share_link` | S5 | 对外分享链接 |
| `space` / `space_member` / `permission` | S6 | 共享空间与权限 |
| `activity_log` | S6 | 空间活动流 |
| `note_version` / `file_version` / `file_lock` | S7 | 版本与锁 |
| `admin_user` / `audit_log` / `review_item` / `report` / `notification` | S8 | 后台与合规 |

> **原则：不提前建表。** 每个表随其阶段 migration 进入，避免"先建全套表再填业务"导致的返工。

## 3.2 `file_node` 设计（两个关键结论）

```mermaid
erDiagram
    USER ||--o{ FILE_NODE : owns
    SPACE ||--o{ FILE_NODE : owns
    FILE_NODE ||--o{ FILE_NODE : "parent_id 父子"
    FILE_NODE ||--o{ SHARE_LINK : shared_by
    SPACE ||--o{ SPACE_MEMBER : has
    USER ||--o{ SPACE_MEMBER : joins
    USER ||--o{ NOTE : writes
    NOTE ||--o{ NOTE_VERSION : snapshots
    FILE_NODE ||--o{ FILE_VERSION : versions
```

**结论一：目录结构用 `parent_id` 邻接表 + PostgreSQL 递归 CTE，不引入 materialized path。**

| 维度 | parent_id 邻接表 + 递归 CTE | materialized path |
|---|---|---|
| 移动/重命名 | 改 1 行 ✅ | 需更新所有子孙的 path 前缀 ❌ |
| 子孙查询/面包屑 | `WITH RECURSIVE`，十万级节点毫秒级 ✅ | `LIKE 'path%'` 更快 ✅ |
| 实现复杂度 | 低 ✅ | 中（path 维护易出 bug） |
| 结论 | **采用**。网盘场景"移动文件夹"是高频操作，路径重构代价不可接受；若未来单空间节点 >100 万，再以冗余 `path` 列演进（只加列，不改模型） | 备选 |

**结论二：文件归属用 `owner_type` + `owner_id` 双字段，不用可空外键。**

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | |
| `owner_type` | enum('user','space') | 归属类型——三种空间隔离的地基字段 |
| `owner_id` | UUID, 索引 | user.id 或 space.id（应用层保证一致性，不加跨表 FK） |
| `parent_id` | UUID NULL FK→file_node | 根目录为 NULL；同 owner 下必须唯一约束 `(owner_type, owner_id, parent_id, name, deleted_at)` |
| `is_dir` / `name` / `mime` / `size` | | `size` 仅文件有效 |
| `sha256` | char(64) NULL | 秒传索引 `(owner_type, owner_id, sha256, size)` |
| `s3_key` | text | `u{uid}/{uuid}` 或 `s{sid}/{uuid}`，不含原始名 |
| `thumb_status` | enum | none/pending/done/skipped |
| `deleted_at` / `created_by` / `created_at` / `updated_at` | | 软删即回收站 |

## 3.3 三种空间的模型层隔离（地基）

| 空间形态 | 数据体现 | 隔离机制 |
|---|---|---|
| **个人私有空间** | `file_node.owner_type='user', owner_id=user.id` | 所有查询强制 `owner_id = current_user.id`；配额计个人 |
| **共享团队空间** | `owner_type='space', owner_id=space.id`；成员关系在 `space_member`，细权限在 `permission` | 每次访问经 `require_file_perm`（RBAC 角色 → ACL 文件级叠加）；配额计空间；成员退出文件保留 |
| **对外公开分享页** | 不新增文件数据，`share_link` 指向已有 `file_node` | 独立免登录中间件，校验链：链接有效 → 密码/有效期/次数 → 只放行该节点子树的读操作，写操作一律 404 |

> `note` 归属同理：S2 只有 `user_id`；S6 加 `space_id NULL`（空间笔记），两列互斥由 CHECK 约束保证。

## 3.4 其余核心表字段要点

| 表 | 关键字段 | 备注 |
|---|---|---|
| `user` | id, username(不可改), email, phone NULL, password_hash(Argon2id), display_name, avatar_s3_key, totp_secret NULL, quota_bytes, status(active/disabled), created_at | 禁用优先于删除 |
| `share_link` | id, code(短码), node_id FK, created_by, password_hash NULL, expires_at, max_downloads, download_count, preview_only, created_at | 密码存哈希 |
| `space` | id, name, owner_id FK→user, quota_bytes, used_bytes, status | 所有权可转让 |
| `space_member` | space_id, user_id, role(owner/admin/editor/viewer), invited_by, joined_at | 联合主键 |
| `permission` | id, space_id, node_id NULL, subject_type(user/role), subject_id, actions(bitmask: view/edit/upload/download/delete/reshare/manage) | node_id NULL 表示空间级默认 |
| `quota_usage` | owner_type, owner_id, used_bytes, file_count, reconciled_at | Redis 增量，每日对账写回 |
| `upload_session` | id, owner_type, owner_id, parent_id, name, size, sha256, s3_upload_id, chunk_size, parts_done(JSONB), expires_at, status | 断点续传依据 |
| `activity_log` | id, space_id NULL, actor_id, action, target_type, target_id, detail JSONB, created_at | 读多写多，按 created_at 分区可选 |
| `audit_log` | id, admin_id, action, target, reason_code, before JSONB, after JSONB, prev_hash, hash, created_at | append-only，哈希链 |
| `note` | id, user_id, space_id NULL, notebook_id, title, content_md, content_tiptap JSONB NULL, yjs_state BYTEA NULL, search_vector, deleted_at | |
| `note_version` / `file_version` | 各自 parent FK, 快照内容/s3_key, created_by, created_at | 保留 N 版 |

---

# 4. 关键流程时序图：大文件分片上传 + 断点续传 + 秒传

```mermaid
sequenceDiagram
    autonumber
    participant FE as 浏览器<br/>(上传任务管理器)
    participant API as FastAPI<br/>应用服务
    participant DB as PostgreSQL
    participant RD as Redis
    participant S3 as 对象存储<br/>(S3 API)
    participant W as Celery Worker

    FE->>FE: Web Worker 增量计算 SHA-256<br/>(SparkMD5, 不卡 UI)
    FE->>API: POST /api/upload/check {sha256, size, parent_id}
    API->>DB: 查 file_node (owner+sha256+size)
    alt 秒传命中
        API->>DB: 复制元数据行(引用同一 s3_key, 引用计数+1)
        API-->>FE: 200 {instant: true, file_node}
        Note over FE: 秒传完成，零流量
    else 未命中
        API-->>FE: 200 {instant: false}
        FE->>API: POST /api/upload/init {name, size, sha256, parent_id}
        API->>RD: 预检配额(预估 size)
        API->>S3: CreateMultipartUpload
        API->>DB: 写 upload_session(status=init, parts_done=[])
        API-->>FE: {upload_id, chunk_size}
        loop 每个分片 (4-8MB, 4-6 路并发)
            FE->>API: POST /api/upload/sign-part {upload_id, part_no}
            API->>S3: 生成预签名 PUT URL(15min 有效)
            API-->>FE: presigned_url
            FE->>S3: PUT 分片直传(不经应用服务器)
            S3-->>FE: 200 + ETag
            FE->>API: POST /api/upload/report {upload_id, part_no, etag}
            API->>DB: parts_done 追加(断点续传依据)
            FE->>FE: localStorage 更新任务快照
        end
        FE->>API: POST /api/upload/complete {upload_id, parts[etag...]}
        API->>S3: CompleteMultipartUpload(ETag 按序)
        API->>DB: 建 file_node; upload_session→done
        API->>RD: 配额实算增量扣减
        API->>W: 派发缩略图/预览任务(异步)
        API-->>FE: 200 {file_node}
        W->>S3: 下载源文件→生成缩略图→写回
        W->>DB: thumb_status=done
    end

    rect rgb(247, 248, 250)
    Note over FE,API: 断点续传路径（页面刷新/断网后）
    FE->>FE: localStorage 找到任务快照(sha256)
    FE->>API: POST /api/upload/resume {sha256, size}
    API->>DB: 查未过期 upload_session + parts_done
    API-->>FE: {upload_id, 已传分片列表}
    Note over FE,S3: 只对缺失分片回到 sign-part 循环
    end

    rect rgb(247, 248, 250)
    Note over API,S3: 兜底: 超时未完成的 session 由定时任务<br/>调 AbortMultipartUpload 清理(防分片计费泄漏)
    end
```

---

# 5. 依赖包清单与技术债务预告

## 5.1 Python 依赖（按阶段分组）

```text
# ── S0 基座 ──
fastapi>=0.115           # Web 框架
uvicorn[standard]        # ASGI 服务器
jinja2                   # SSR 模板
pydantic-settings        # 配置管理
sqlalchemy[asyncio]>=2.0 # ORM
asyncpg                  # PG 异步驱动
alembic                  # 迁移
redis>=5                 # 缓存/会话/限流/配额
ruff / mypy / pytest / pytest-asyncio / httpx  # 工程底线

# ── S1 账号 ──
argon2-cffi              # 密码哈希
python-multipart         # 表单解析
itsdangerous             # 找回密码等时效 token 签名
# 邮件: aiosmtplib（或先用控制台 backend）

# ── S2 备忘录 ──
celery[redis]>=5         # 异步任务
markdown-it-py           # 服务端 Markdown 渲染（摘要/导出）

# ── S3 云空间 ──
boto3                    # S3 SDK（只允许出现在 services/storage.py）

# ── S4 大文件 ──
# （服务端无新增；前端见 5.2）

# ── S5 分享与预览 ──
pillow                   # 图片缩略图
ffmpeg-python            # 视频抽帧（调用系统 ffmpeg）
zipstream-ng             # 流式 ZIP 打包
shortuuid                # 分享短码

# ── S6 空间与权限 ──
pyotp                    # TOTP 2FA

# ── S7 协同 ──
pyjwt                    # 协同房间 ticket
# S7 协同服务端：y-websocket 官方镜像（容器内运行，宿主机不装 Node）
# 备选纯 Python 方案（想彻底去掉 Node 进程时启用）：pycrdt + pycrdt-websocket，见 §1.4.5

# ── S8 后台与合规 ──
websockets               # 站内通知推送
# 短信: 阿里云/腾讯云官方 SDK（上线前接）
# 可选: webauthn（Passkey，S7 后视排期插入）
```

## 5.2 前端依赖（按阶段分组）

```text
# ── S0–S3（无构建，本地 vendor 文件）──
htmx.org                 # 局部刷新/表单
alpinejs                 # 轻交互
tailwindcss (CLI)        # 只做 CSS 构建
marked                   # Markdown 预览（S2）

# ── S4（frontend/ 工程初始化）──
vue@^3, vue-router, pinia
vite, typescript（含 tsc 类型检查）, vue@3, @vitejs/plugin-vue
@tanstack/vue-virtual    # 虚拟滚动
spark-md5                # 增量哈希（Web Worker 内）
# 不引组件库：UI 稿是定制设计系统，用 Tailwind 自建组件

# ── S5 ──
pdfjs-dist               # PDF 预览
hls.js                   # 视频播放（可选增强）

# ── S7 ──
@tiptap/vue-3, @tiptap/starter-kit, @tiptap/extension-*
yjs, y-websocket, y-indexeddb   # 协同 + 离线缓存
```

## 5.3 技术债务预告（哪些妥协、何时偿还）

| # | 妥协决策 | 为什么现在妥协 | 偿还时机与方式 |
|---|---|---|---|
| 1 | **单体应用**（API + SSR + WebSocket 同进程） | 个人开发，拆服务等于给自己收税 | 日活过千或单机扛不住时，先拆 celery-worker 与 collab（天然独立），API 层最后拆；**单体边界即模块边界：`api/services/models` 三层不许反向依赖** |
| 2 | **SSR + SPA 岛共存** | 避免为 5 个重交互页面拖全站进构建链 | 不是债务，是终态架构；唯一风险是两套 UI 组件漂移——用同一套 tokens.css + Tailwind 配置约束 |
| 3 | **协同服务端用 y-websocket（Node），业务代码仍在 Python 侧** | v1.2 决策：Node 版文档与示例最多、排障最省力，且只当工具用（§1.4） | **风险不在 Node 本身，而在"业务逻辑外流"**：必须守住 §1.4.4 的边界原则——Node 侧只允许写鉴权适配，路由/权限/存储/审计全留在 Python。若日后想去掉 Node 进程，因接口已隔离（ticket + 快照 API），换 pycrdt-websocket 约 1 人日 |
| 4 | **PG FTS 搜索** | 零组件起步 | 笔记+文件总量 >100 万行或要"边打边搜"时接 Meilisearch，`services/search.py` 是唯一改动点 |
| 5 | **自建 RustFS** | 零成本开发 | 上生产切云 OSS = 改 env，不算债务；真正的决策点是§6 流量成本 |
| 6 | **无 Office 在线编辑**（OnlyOffice） | 部署重（~2GB 基线）且需求未验证 | P2 单独立项，反代必须透传 WebSocket 头（调研报告已踩点） |
| 7 | **通知先用邮件兜底** | 通知中心依赖后台权限模型 | S8 补站内信 + WebPush |
| 8 | **审计哈希链在应用层计算** | 简单直接 | 高合规场景迁到 WORM 存储或 QLDB 类服务 |

---

# 6. 工作量估算与风险清单

## 6.1 工作量（个人开发，人日）

| 阶段 | 估算 | 主要不确定性 |
|---|---|---|
| S0 骨架 | 3–4 | RustFS compose 调通 |
| S1 账号 | 6–8 | 邮件通道 |
| S2 备忘录 | 6–8 | 中文 FTS 调优 |
| S3 云空间基础 | 8–10 | 目录树边界 case |
| S4 大文件 | 10–12 | **最高**：前端任务管理器 + 断点状态机 |
| S5 分享预览 | 6–8 | FFmpeg 环境 |
| S6 空间权限 | 10–12 | RBAC+ACL 叠加的测试矩阵 |
| S7 协同 | 10–15 | **最高**：Yjs 联调与离线合并 |
| S8 后台合规 | 12–15 | 审核队列交互细节多 |
| **合计** | **71–92** | 约 3.5–4.5 个月（按每周 5 个工作日） |

## 6.2 风险清单与缓解

| 风险 | 等级 | 缓解措施 |
|---|---|---|
| **ICP + 公安备案周期**（1–4 周，不可压缩） | 🔴 高 | S0 一开始就买域名服务器并提交备案，与开发并行；未下来前只在内网/隧道演示 |
| **公网下行流量成本** | 🔴 高 | 上线即开 CDN 回源 + 分享链接默认限速/限次；月流量超阈值告警；成本失控时切"大带宽 VPS + 自建 S3"（存储抽象层已保证可切换） |
| **协同编辑复杂度超估** | 🟡 中 | S7 拆两个里程碑：先做"版本历史+锁"（1 周可演示），再做 Yjs 实时协同；若 Yjs 卡住，产品已可用 |
| **OnlyOffice 部署复杂度** | 🟡 中 | 明确划入 P2 不进入本排期；P0/P1 用 PDF 预览 + 下载本地编辑替代 |
| **内容审核合规义务** | 🔴 高 | 用户协议写明机审+人审范围（参考调研报告第八章雷区）；S8 前不开放注册，仅邀请制 |
| **个人开发者时间断档** | 🟡 中 | 每阶段 DoD + 迁移 + 测试齐备，任意阶段停下都是一个"完整产品" |
| **分片泄漏计费** | 🟢 低 | S3 生命周期规则 + abort 定时任务双保险（S4 已含） |
| **单表膨胀** | 🟢 低 | `activity_log`/`audit_log` 按月分区列入 S8 可选项 |

---

# 7. 待用户拍板事项

> **v1.2 已拍板（不再需要决策）**：Node.js 使用策略 = 「哪个简单用哪个，不为零 Node 牺牲开发体验」。前端工具链用 npm + Vite + Tailwind，协同服务端用 y-websocket（跑在容器内）；Node 只当工具，业务逻辑全部留在 Python 侧（详见 §1.4）。

1. **服务器放哪**：中国大陆（必须 ICP + 公安备案，手机号实名）还是香港/境外（免工信部备案但访问质量与合规责任不同）？—— 直接影响 S1 是否做手机号注册、S8 上线门槛。
2. **存储生产环境**：云 OSS（省心、流量费高）还是大带宽 VPS 自建 RustFS（省钱、运维自担）？—— 可先默认"开发 RustFS + 生产 OSS"，上线前按预估流量复核。
3. **Office 在线预览/编辑**是否确认为 P2（本排期不含 OnlyOffice）？
4. **协同编辑优先级**：S7 是全项目最贵阶段（10–15 人日），若可接受"版本历史 + 锁"作为协作终态，可将实时协同延后至 P2，省出约一半时间。
5. **是否做移动端**：本方案按响应式 Web（含 390 断点）设计；原生 App / PWA 离线同步均为 P2。

---

> **执行口诀**：每个阶段开工前只做三件事——跑一遍上一阶段 DoD、`alembic upgrade head`、打开本阶段的文件清单从上往下写。任意阶段结束时，产品都必须是"能演示、能验收、能停下"的状态。
