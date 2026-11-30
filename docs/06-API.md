# 06 · 接口文档（后端 API）

> 适用版本：v1.0.0 ｜ 后端：FastAPI ｜ 代码位置：`app/api/*.py`、`app/web/media.py`
>
> 本文只写**后端对外提供什么**。前端怎么组织请求见 `frontend/src/api/*.js`；
> 哪些配置能改见 `docs/07-CONFIG.md`。

---

## 1. 总览

### 1.1 地址与端口

| 场景 | API 基地址 |
|---|---|
| 本地开发（`uv run uvicorn app.main:app --reload`） | `http://127.0.0.1:8000` |
| 容器（`docker compose up -d`） | `http://127.0.0.1:8010`（宿主）→ 容器内 8000 |
| 前端开发服务器（5173） | 浏览器只跟 `http://127.0.0.1:5173` 说话，`/api`、`/thumb`、审计 CSV 由 Vite 代理到 **8000** |

> ⚠️ 两个 8000 不是同一个东西：容器把**内部** 8000 映射到宿主 **8010**，
> 所以本地开发直连 8000、跑容器时连 8010，两者可以同时活着（宿主端口不冲突）。
> **但它们的数据库是两份**：本地进程读 `data/app.db`，容器读命名卷 `zhiyuan-api-data`。
> 这意味着「Vite 代理指 8000」时你看到的是**本地库**，跟 `localhost:8010` 打开的**不是同一套数据**——
> 登录后数据对不上时先确认自己连的是哪一个。端口与数据卷的完整说明见 `docs/07-CONFIG.md` §2。

**所有接口路径都以 `/api` 开头**（`app/api/__init__.py` 里 `APIRouter(prefix="/api")`），
另有 4 条不在 `/api` 下的端点，见 §5。

### 1.2 响应包络

成功与失败都是同一个信封：

```json
{ "code": "OK", "data": { }, "message": "" }
```

| 字段 | 说明 |
|---|---|
| `code` | 机器码。成功恒为 `"OK"`；失败见 §1.4 |
| `data` | 业务数据；失败时为 `null` 或诊断用的附加对象 |
| `message` | 面向用户的中文提示，前端直接显示 |

### 1.3 认证与请求约束

| 项 | 规则 | 代码位置 |
|---|---|---|
| 会话 Cookie | `zsid`（含签名，`httponly`，`SameSite=Lax`） | `app/security.py`、`app/config.py` |
| 登录态注入 | 路由用 `Depends(api_user)` / `Depends(api_admin)` | `app/deps.py` |
| 未登录 | **401** `{"code":"UNAUTHORIZED"}`，前端据此跳 `/login`（不是 302） | `app/main.py` |
| 已登录但无后台身份 | **403** `{"code":"FORBIDDEN"}` | `app/main.py` |
| 同源校验 | **所有非 GET 请求**必须 `Origin` 与 `Host` 同源（无 `Origin` 时回退校验 `Referer`），否则 403 | `app/main.py` 的 `verify_write_origin` |
| 请求体 | JSON（`Content-Type: application/json`）；上传类接口用 `multipart/form-data` | — |
| 排序/分页 | 由各接口的 query 参数决定，见 §2–§4 | — |

> ⚠️ **curl/Postman 调试最容易踩的坑**：POST 时不带 `Origin` 又没有 `Referer`，会直接被 403。
> 手工调试请显式加 `-H "Origin: http://127.0.0.1:8010"`。

### 1.4 状态码与 `code` 对照

| HTTP | `code` | 含义 | 典型场景 |
|---|---|---|---|
| 200 | `OK` | 成功（**密码错也是 200**，见下） | 正常响应 |
| 200 | `OK` + `ok:false` | 登录失败（密码错/账号禁用） | `POST /api/auth/login` |
| 401 | `UNAUTHORIZED` | 会话失效/未登录 | 任何需要登录的接口 |
| 403 | `FORBIDDEN` | 权限不足（只读角色写作、跨源写请求、非成员操作） | 文件写、后台写、审核决策 |
| 404 | `NOT_FOUND` | 资源不存在或不可见（不泄露存在性） | 别人的文件、失效分享码 |
| 409 | `CONFLICT` | 状态冲突（重复处理） | 审核条目已被他人处理 |
| 422 | `VALIDATION_ERROR` | 入参校验失败 | 缺必填字段、主题值非法 |
| 429 | `RATE_LIMITED` | 触发限流 | 登录失败过多（带 `lock_seconds`）、提取码试错过多 |
| 500 | `INTERNAL_ERROR` | 未捕获异常（日志里有 traceback） | 服务端 bug |

> **为什么"密码错"返回 200**：前端拦截器把 401 统一当作"被踢下线"处理并跳登录页。
> 若密码错也回 401，用户会看到登录页刷两次。因此密码错走 `200 + ok:false + remaining`。
> 「请填写邮箱与密码」这类**格式**问题仍走 422。

---

## 2. 会话与外壳

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/bootstrap` | 匿名可 | 一次性拿齐外壳上下文：用户、品牌、主题、导航、配额 |
| POST | `/api/auth/login` | 匿名 | 登录，成功写 `zsid` Cookie |
| POST | `/api/auth/register` | 匿名 | 免费注册：邮箱 + 密码直接开通，**不发送/校验验证码**，成功后自动登录并写 `zsid` Cookie |
| POST | `/api/auth/logout` | 匿名可 | 登出，撤销会话 + 清 Cookie（幂等） |
| GET | `/api/me` | 登录 | 个人资料 + 可选头像色 |
| PATCH | `/api/me` | 登录 | 改 `display_name` / `avatar_color` / `theme`（白名单） |

### GET /api/bootstrap

无参数。匿名返回 `200` 且 `authenticated:false`，前端据此决定渲染登录页还是应用壳。

```json
{ "code": "OK", "data": {
  "authenticated": false,
  "user": null,
  "admin": null,
  "theme": "light",
  "brand": {
    "app_name": "知远空间", "app_name_login": "纸间", "app_name_admin": "纸间 · 管理后台",
    "app_tagline": "...", "icp_text": "京ICP备00000000号-1", "version": "1.0.0",
    "demo_badge": "演示数据", "demo_mode": true, "demo_anchor": "2026-10-18 17:00",
    "upload_max_mb": 10, "demo_password": "zhiyuan2026"
  },
  "nav": { "spaces": [], "quota": { } }
} }
```

> `brand` 的每个字段都来自 `app/config.py`，改品牌名只需改配置（见配置文档 §3）。
> `nav.quota` 字段集合见 §6.1。

### POST /api/auth/login

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `email` | string | ✅ | 登录邮箱 |
| `password` | string | ✅ | 密码 |
| `remember` | bool | ❌ | true → 会话 30 天，否则 7 天 |
| `next` | string | ❌ | 登录后跳转路径（只接受站内相对路径） |

成功：`data.next` 给前端跳转目标（后台身份 → `/admin`，否则 `/space`），并 `Set-Cookie: zsid`。

失败（密码错，HTTP 200）：

```json
{ "code": "OK", "data": {
  "ok": false, "next": "", "user": null, "admin": null,
  "message": "邮箱或密码不正确",
  "remaining": 3, "requires_captcha": false, "lock_seconds": 0
}, "message": "邮箱或密码不正确，还可尝试 3 次" }
```

- `data.message` 是**错误原因**（`ERROR_INVALID` / `ERROR_DISABLED` / `ERROR_CAPTCHA`）：前端 `http.js` 解包后只拿得到 `data`，信封顶层 `message` 会被丢掉，所以这里必须冗余一份，否则「账号被禁用」会被前端兜底成「邮箱或密码不正确」。
- **次数刻意不放进 `data.message`**：由 `data.remaining` 单独给，登录页自己渲染「还可尝试 N 次」，避免错误条与下方提示两行重复。信封顶层 `message` 仍是给 API 消费者的完整文案（含次数）。
- 连续失败第 3 / 4 次有 1s / 2s 渐进延迟；达 5 次 → **429** `RATE_LIMITED`，`data.lock_seconds=3`（前端按钮倒计时），且**不再校验密码**。

> **失败限流走真实墙钟**：`app_time()` 在演示模式下固定为 `2026-10-18 09:00 UTC`，若用它算「近 15 分钟」窗口，写进去的失败记录永远等于窗口基准、永不过期 —— 用户累计 5 次失败后即使密码正确也会被永久挡在门外且不会自动解锁。因此 `authsvc.login_clock()` 使用 `utcnow()`（真实墙钟、naive UTC，与全库时间列约定一致），`failure_count()` 与 `LoginLog.created_at` 都走它；会话签发、分享有效期、审计展示等其它业务仍走 `app_time()` 演示时钟。

### POST /api/auth/register

演示版免费注册。**没有短信 / 邮箱验证码环节**：请求体里不需要（也不读取）任何 `code` / `verify` / `captcha` 字段。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `email` | string | ✅ | 注册邮箱，唯一（大小写不敏感） |
| `password` | string | ✅ | 明文密码，至少 8 位，落库为 argon2id 哈希 |
| `display_name` | string | ❌ | 展示名，不填则用邮箱前缀生成的登录名 |
| `next` | string | ❌ | 注册后跳转路径（只接受站内相对路径，默认 `/space`） |

实现要点：

- 复用 `adminsvc.create_user`（邮箱格式 / 密码长度 / 唯一性 / 配额账本行一次建好）；
- 登录名由邮箱本地部分折成 `3–32` 位 `[A-Za-z0-9_]`，撞名时追加 `_2` / `_3`…；
- `create_user(commit=False)` + `authsvc.authenticate()` 内部的 commit 保证「账号 + 账本 + 会话」在同一事务落库；
- 返回体与 `POST /api/auth/login` **同构**，前端共用一个跳转分支；同时写一条 `USER_REGISTERED` 活动流；
- 前端有「确认密码」二次输入（防止手输错），但**该字段不发往后端**——后端只认 `password`，接口契约不因此变复杂。

成功：

```json
{ "code": "OK", "data": {
  "ok": true, "next": "/space",
  "user": { "id": 12, "display_name": "newcomer", "email": "newcomer@example.com",
            "avatar_color": "#14161A", "theme": "light" },
  "admin": null, "remaining": 5, "requires_captcha": false, "lock_seconds": 0
} }
```

| 情况 | HTTP | code |
|---|---|---|
| 邮箱格式错 / 密码少于 8 位 / 缺字段 | 422 | `VALIDATION_ERROR` |
| 邮箱已被注册 | 409 | `EMAIL_TAKEN`（文案：邮箱「x」已被注册） |
| 自动登录未完成（理论上不发生） | 500 | `INTERNAL_ERROR` |

### POST /api/auth/logout

无参数。返回 `{"ok": true}`，同时下发删除 `zsid` 的 Set-Cookie。

### GET /api/me · PATCH /api/me

`GET` 返回 `data.user`（`me_payload`）与 `data.avatar_colors`（可选色板）。

```json
{ "code": "OK", "data": {
  "user": {
    "id": 1, "username": "lin", "display_name": "林知远", "email": "lin@zhiyuan.dev",
    "avatar_color": "#14161A", "theme": "light", "group_name": "产品研发组",
    "editable": { "display_name": true, "avatar_color": true, "theme": true,
                  "email": false, "username": false, "group_name": false }
  },
  "avatar_colors": ["#14161A", "#2F6BFF", "..."]
} }
```

`PATCH` 只接受三个字段，其余字段**静默忽略**（不是报错）——因为前端会把整个表单拍上来：

| 字段 | 约束 | 违约结果 |
|---|---|---|
| `display_name` | 去空白后 1–32 字 | 422 `VALIDATION_ERROR` |
| `avatar_color` | 必须在 `AVATAR_COLORS` 内 | 422 |
| `theme` | `light` \| `dark` | 422 |

返回更新后的 `data.user`。邮箱 / 用户名 / 分组是**只读**的：这是演示站，改邮箱会影响登录口径，
所以 `editable` 明确给前端一个"为什么不能改"的依据，而不是让前端硬编码灰掉。

---

## 3. 首页 / 杂项

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/dashboard` | 登录 | D1/M1 首页全量聚合（问候语、4 张统计卡、最近文件、待办、笔记、动态、配额、空间） |
| GET | `/api/search` | 登录 | 全局搜索，参数 `q`；文件/笔记/标签各 ≤5 条 |
| POST | `/api/prefs/theme` | 登录 | 保存主题，参数 `theme: light\|dark`；同时写 `zs_theme` Cookie 与 `user.theme` |
| POST | `/api/placeholder` | 登录 | 占位功能点击埋点，参数 `feature`、`dependency`；返回统一的"演示版说明"文案 |
| POST | `/api/todos` | 登录 | 新建待办，参数 `title`；返回 `{id,title,progress:{done,total}}` |
| POST | `/api/todos/{todo_id}` | 登录 | 勾选/取消，参数 `done: bool`；返回最新进度；不存在 → 404 |

> `GET /api/dashboard` 里**所有**时间与体积都是后端算好的字符串（`time_text` / `size_text` / `date_line` / `greeting`）。
> 前端不做格式化 —— 因为演示时钟固定为 `2026-10-18 17:00`，由前端算会和设计稿对不上。

---

## 4. 业务接口

### 4.1 文件与回收站（`app/api/file.py`）

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/files` | 登录 | 列表 / 搜索 / 回收站 / 空间目录 |
| GET | `/api/files/{node_id}` | 登录 | 单节点详情（含面包屑、配额） |
| POST | `/api/files/upload` | 登录 | 上传（multipart） |
| POST | `/api/folders` | 登录 | 新建文件夹（viewer 角色 403） |
| POST | `/api/files/doc` | 登录 | 新建 Word / Excel / PPT / 文本文档（生成真文件） |
| POST | `/api/files/{node_id}` | 登录 | 重命名 / 移动 |
| POST | `/api/files/{node_id}/copy` | 源可见 + 目标可写 | 复制到指定目录（「复制 + 粘贴」生成副本） |
| GET | `/api/files/{node_id}/content` | 登录 | 读取可编辑内容（`text` + Word 专用的 `html`） |
| PUT | `/api/files/{node_id}/content` | 编辑权限 | 保存：Word 接受受限富文本 `html`，其余类型接受 `text` |
| DELETE | `/api/files/{node_id}` | 登录 | 软删除（进回收站，配额总量不变） |
| POST | `/api/files/{node_id}/restore` | 登录 | 从回收站还原 |
| DELETE | `/api/files/{node_id}/purge` | 登录 | 彻底删除（真正释放配额） |
| POST | `/api/files/trash/empty` | 登录 | 清空回收站 |
| GET | `/api/files/{node_id}/preview` | 登录 | 文本内联预览（≤64 KB），**只回纯文本** |
| GET | `/api/files/{node_id}/raw` | 登录 | 原始字节内联（`inline`），给 `<img>` / `<video>` 用 |
| GET | `/api/files/{node_id}/download` | 登录 | 流式下载（`attachment`） |

#### GET /api/files

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `owner_type` | `user` \| `space` | `user` | 个人盘还是共享空间 |
| `owner_id` | int | 当前用户 | `owner_type=space` 时必填 |
| `folder` | int | 根目录 | 父目录节点 id |
| `view` | string | `list` | 视图模式（`list` / `grid`），仅影响前端渲染，后端原样回传。**注意：`/drive` 改成文件树后前端不再传 `grid`，但接口仍接受**（旧深链与测试还在用） |
| `sort` | string | `-mtime` | `字段` 前缀 `-` 表示倒序（`name` / `mtime` / `size`） |
| `q` | string | `""` | 关键词搜索 |
| `type` | string | 全部 | 类型过滤（图片/文档/…） |
| `space` | int | — | 空间维度快捷参数 |
| `trash` | 0 \| 1 | `0` | 1 = 回收站列表 |

返回 `data.items[]`（`id/name/is_dir/icon/size_text/time_text/status_label/shared/href`）、
`data.crumbs[]`（面包屑）、`data.quota`（见 §6.1）。

#### POST /api/files/upload（multipart/form-data）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | 文件 | ✅ | 单文件；超过 `UPLOAD_MAX_MB` → 413 |
| `owner_type` | string | ❌ | 默认 `user` |
| `owner_id` | int | ❌ | 空间 id |
| `parent_id` | int | ❌ | 目标目录 |

返回 `{node_id, name, size, size_text, quota}`。

#### POST /api/folders

`{ "owner_type": "user", "owner_id": null, "parent_id": 12, "name": "新建文件夹" }` →
`{node_id, name}`。

#### POST /api/files/{node_id}

| 字段 | 说明 |
|---|---|
| `action` | `rename` → 需要 `name`；`move` → 需要 `parent_id`（`null` 表示移到根） |

其他取值 → 422「未知操作」。

#### POST /api/files/{node_id}/copy

资源管理器「复制 + 粘贴」的粘贴动作：在 `parent_id` 下生成一份**副本**（不是移动）。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `parent_id` | int \| null | ❌ | 目标目录（`null` = 同一归属的根） |

权限是**两个方向的合取**：源节点要 `VIEW`（能看见才能复制），目标目录要 `UPLOAD`（能往这里写）。
只在同一归属内复制——跨空间复制会变成一条新的授权通道，属于「共享/转移」的范畴，不由复制顺手完成。

```json
{ "parent_id": 7 }
→ { "node_id": 402, "name": "周会纪要(1).md", "size": 6144,
    "size_text": "6.0 KB", "quota": { "used": 13314011136, "...": "见 §6.1" } }
```

行为细节：

- **同目录粘贴**自动去重成 `名称(1).ext`；**粘贴到别的目录**则保持原名；
- **文件夹**会连子节点一起复制（含多级子目录），单次上限 500 个节点；
- 有真实字节的文件会**复制字节**（新 `storage_key`，缩略图重建）；只有元数据的占位文件按声明体积记账；
- 禁止复制进自己的子目录（422）、目标不是文件夹（422）、配额不足（409）、跨归属（422）。

#### POST /api/files/doc

新建一份**真实可打开**的 Office 文档（服务端用 python-docx / openpyxl / python-pptx 生成 OOXML 字节，
不是空壳），落盘、记账、写活动流，行为与 `POST /api/files/upload` 完全同源（复用 `filesvc.upload`）。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `owner_type` | `user` \| `space` | ❌ | 默认 `user` |
| `owner_id` | int | ❌ | 空间 id |
| `parent_id` | int | ❌ | 目标目录（缺省=根） |
| `kind` | `word` \| `excel` \| `ppt` \| `text` | ✅ | 文档类型，其他值 422 |
| `name` | string | ❌ | 留空用默认名；**无扩展名自动补**（`.docx/.xlsx/.pptx/.txt`） |

```json
{ "owner_type": "space", "owner_id": 1, "parent_id": null, "kind": "word", "name": "周报" }
→ { "node_id": 331, "name": "周报.docx", "kind": "word", "size": 36642,
    "size_text": "35.8 KB", "quota": { "used": 13314041698, "...": "见 §6.1" } }
```

> **路由顺序陷阱**：`/files/doc` 必须声明在 `POST /files/{node_id}` **之前**，否则会被当成 `node_id="doc"`。

#### GET /api/files/{node_id}/content

在线编辑的取数入口。返回 `{id, name, kind, text, html, editable, hint, truncated, size_text}`：

| 字段 | 说明 |
|---|---|
| `text` | 纯文本（段落换行拼接）。保存时原样回传即可走上「纯文本整份重写」路径 |
| `html` | **仅 Word 且能成功抽出时**非空；受限富文本（见下）。Excel/PPT/文本恒为空串 |

`kind` 与来源：

| `kind` | 来源 | `editable` |
|---|---|---|
| `text` | 文件字节按 UTF-8 解码（上限 256 KB，超出 `truncated: true`） | 有编辑权限即可 |
| `word` / `excel` / `ppt` | 用对应库抽取纯文本（段落 / 行+制表符 / `---` 分页） | 同上 |
| `unsupported` | 如 `.zip`、`.mp4` | 恒 `false` |

三种降级都会把 `editable` 置 `false` 并给出 `hint`（**这是刻意的**，避免用户对着读不到的内容点保存）：
种子里的假文件（有元数据无字节）、字节损坏/改名后与 MIME 不符、以及不支持的类型。
`html` 的抽取是**尽力而为**：docx 解析失败只让 `html` 退化成空串并沿用上面的降级，
不会让接口 500，也不会影响 `text`。

#### PUT /api/files/{node_id}/content

Body 有两种形态，前端按文件类型只给一个：

| Body | 适用 | 行为 |
|---|---|---|
| `{"html": "..."}` | Word | 走**富文本**：解析受限 HTML 重新生成 docx，保住字体/字号/颜色/对齐/列表 |
| `{"text": "..."}` | Excel / PPT / 文本（Word 也可） | 原有契约：整份按纯文本重写 |

`{ "html": "<p><span style=\"font-weight:bold\">加粗</span></p>" }` →
`{ "ok": true, "kind": "word", "size": 4946, "size_text": "4.8 KB", "quota": {...} }`

判定规则（都写死在 `app/api/file.py::save_file_content`，不在服务层）：

1. `html` 是字符串 **且** 目标是 Word → 走富文本路径；
2. 否则 `text` 是字符串 → 走纯文本路径（**同时给两个时 html 优先**，Word 编辑器只会给 html）；
3. 否则（只给了 `html` 但不是 Word）→ 422 `内容必须是字符串`。给 `.xlsx` 塞 HTML
   只会把表格写成一段带标签的烂文本，所以直接拒绝而不是静默忽略；
4. 文件夹 → 422 `文件夹不支持在线编辑`。

其它约定：

- 需要节点级 `EDIT` 权限（空间里 `viewer` → 403）；
- **整份重写**：文本类直接写 UTF-8 字节；office 类按内容重新生成 OOXML。
  Excel/PPT 走纯文本路径时字体、图片、公式、版式会丢 —— 前端在编辑态会显式提示；
- 富文本单次上限 **256 KB**，超限 → 422 `内容过大，单次编辑上限 256KB`；
- 体积变化才调整配额（变大先 `ensure_capacity`），沿用同一个 `storage_key`（不换键，避免旧对象泄漏）；
- 不写活动流（编辑是高频动作，避免把动态流刷满）。

**受限富文本的白名单**（`app/services/office.py`，零新依赖，标准库 `html.parser`）：

| 维度 | 允许 | 处理方式 |
|---|---|---|
| 块级标签 | `p` `div` `h1` `h2` `h3` `li` `ul` `ol` | `div` 归一成 `p`；`li` 自动补 `ul`/`ol` 父节点 |
| 行内标签 | `span` `b` `strong` `i` `em` `u` `s` `strike` `br` | `b`/`strong` → `font-weight:bold` 等按语义归一到样式 |
| 属性 | 只有 `style`，且只留 7 个声明：`font-family` `font-size` `color` `font-weight` `font-style` `text-decoration` `text-align` | 属性按固定 `STYLE_ORDER` 输出，保证往返可逐字符比对 |
| 丢弃（连内容） | `script` `style` | 它们的文本是代码/样式，抽成正文只是噪音 |
| 丢弃（保文字） | `iframe` `object` `a` `img` 等其余标签 | 只丢标签保留文字，用户不会丢内容 |

归一化规则：`rgb(a,b,c)` → `#rrggbb`（小写）、`px` × 0.75 → `pt`（CSS 96dpi 约定，
所以 `18px` 存成 `13.5pt` 而不是 `18pt`）、`font-weight` ≥ 600 → `bold`、非法声明静默丢弃。

> 为什么不原样存 HTML：docx 的 OOXML 只有段落 + run + 少量字符属性，没有 CSS 盒模型；
> 浏览器产出的 `class`/`data-*`/`&nbsp;` 噪音会让「同一段内容」在不同浏览器存出不同字节，
> 往返比对永远不稳定；而白名单天然挡住了把任意 HTML 塞进文档的注入面。

#### 删除三兄弟的区别

| 接口 | 数据库 | 磁盘 | 配额 |
|---|---|---|---|
| `DELETE /api/files/{id}` | 标记 `deleted_at` | 保留 | 不变（仍计入 `occupied`） |
| `POST /api/files/{id}/restore` | 清 `deleted_at` | 保留 | 不变 |
| `DELETE /api/files/{id}/purge` | 物理删除 | 删除 | 释放（返回 `freed_bytes`） |

#### GET /api/files/{node_id}/preview

空间页右栏的在线预览。**只读前 64 KB**（`PREVIEW_LIMIT`），超限置 `truncated: true`。

```json
{ "code": "OK", "data": {
  "kind": "text", "id": 380, "name": "设计稿_006.md", "mime": "text/markdown",
  "text": "...", "truncated": false, "size_text": "12.4 KB"
} }
```

`kind` 只有两种取值：

| `kind` | 含义 | 前端动作 |
|---|---|---|
| `text` | 命中 `TEXT_MIMES` 或 `TEXT_EXTS` | 用插值渲染 `text`（**不要用 `v-html`**） |
| `unsupported` | 图片 / PDF / Office / 压缩包等 | 图片走 `thumb_url`，其余显示"请下载后查看" |

- **内容一律按纯文本返回**：若当成 HTML 渲染，用户上传的 SVG 就是存储型 XSS。
- 文件夹 → 422；无 `VIEW` 权限 → 403；节点不存在 → 404。
- 种子里的假文件没有真实字节，返回与下载接口同源的占位文本。

#### GET /api/files/{node_id}/raw

给 `<img src>` / `<video src>` / `<audio src>` 用的**内联字节流**。与 `/download` 的唯一差别是
`Content-Disposition: inline`（`attachment` 会让浏览器拒绝渲染，用户只能看到破图）。

| 情况 | 返回 |
|---|---|
| 有真实对象 | 200，`Content-Type` 取节点 MIME，字节流式 |
| 图片但没有对象、有缩略图 | 200，返回 160px 缩略图 PNG（放大不了，总比破图好） |
| 其它（占位视频/音频） | 200，`text/plain` 占位文本，前端 `error` 事件切成提示面板 |
| 文件夹 | 422 |
| 非成员 / 不存在 | 404（不泄露存在性） |

刻意**不支持 Range**：占位存储没有随机读，声明 `Accept-Ranges` 反而会让浏览器发 206 卡住播放。
代价是视频进度条不可拖动（演示版可接受）。

### 4.2 笔记（`app/api/note.py`）

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/notes` | 登录 | 列表 + 计数，参数 `tag` / `notebook` / `untagged` / `q` / `page` |
| GET | `/api/notes/{note_id}` | 登录 | 单篇（含渲染后的 `html`、`meta_line`） |
| POST | `/api/notes` | 登录 | 新建，参数 `title?` / `content_md?` / `notebook_id?` / `tags?` |
| PUT | `/api/notes/{note_id}` | 登录 | 自动保存，参数 `title?` / `content_md?` / `tags?`（三者至少一个，否则 422） |
| DELETE | `/api/notes/{note_id}` | 登录 | 软删除（写 `deleted_at`，不进回收站、不可在界面上还原） |
| GET | `/api/tags` | 登录 | 标签列表 + 每个标签的笔记数 |
| POST | `/api/tags` | 登录 | 新建标签（**幂等**，已存在回 `created:false`，不是 409） |
| PATCH | `/api/tags/{tag_id}` | 登录 | 标签改名 |
| DELETE | `/api/tags/{tag_id}` | 登录 | 删除标签（**笔记一条都不删**） |

- `GET /api/notes` 额外回 `active_default_id`：无 `?note=` 时默认打开主角笔记（id=1），不存在则回落到最近编辑。
- `PUT` 的响应里直接带最新 `html` / `word_count` / `meta_line`，省一次详情往返（前端自动保存 1s 防抖）。
- `word_count` 由后端按中文口径统计，前端不要自己算。
- 两个 `DELETE` 都是**非幂等**的语义：第二次调用回 **404** `NOT_FOUND`。
  `DELETE /api/notes/{id}` 对"已软删"的笔记也回 404 —— 服务层 `get_note()` 把
  「不存在 / 别人的 / 已删除」折叠成同一个 `None`（不泄露存在性），所以删成功后
  前端**必须**把 URL 里的 `?note=` 清掉，不能靠"再删一次也成功"来兜底。
  这条曾经真出过事：`router.replace` 在已干净的 `/notes` 上是一次重复导航（不触发
  `watch(route.fullPath)`），于是状态没复位、用户再点删除就拿到第二个 404 ——
  完整复现与 11 个可达场景见 `docs/debug-notes-404.md`。

#### GET /api/notes（筛选参数与两种计数）

| 参数 | 类型 | 说明 |
|---|---|---|
| `tag` | string | **真标签过滤**（按 `tag.name` 精确匹配）。`全部` / `all` 视为"不筛标签" |
| `notebook` | string | 按**笔记本**名过滤（`笔记本` 与 `标签` 是两套独立维度，名字碰巧相同不代表同一件事） |
| `untagged` | `0` \| `1` | `1` = 只看**一个标签都没有**的笔记（「其他」视图，SQL 用 `NOT EXISTS`） |
| `q` | string | 标题 + 正文关键词 |
| `page` | int | 页号，从 1 开始；**`per_page` 固定 30**，不接受客户端改 |

响应 `data`：

```json
{ "items": [ { "id": 1, "title": "…", "excerpt": "…", "updated_at": "…",
               "time_text": "2 天前", "tags": ["会议", "设计"], "words": 328 } ],
  "counts_by_tag": { "全部": 96, "工作": 44, "读书": 28, "生活": 24 },
  "counts": {
    "all": 96, "untagged": 0,
    "tags": [ {"name": "工作", "count": 44}, {"name": "生活", "count": 29} ],
    "notebooks": [ {"name": "工作", "count": 44} ]
  },
  "tag": "会议", "notebook": "", "untagged": 0, "q": "", "page": 1,
  "active_default_id": 1 }
```

**两个计数并存，口径不同，别混用**：

| 字段 | 口径 | 状态 |
|---|---|---|
| `counts_by_tag` | **笔记本**计数（`全部` + 工作/读书/生活） | **冻结字段**，为兼容老前端与老测试保留，本轮不改、不要拿它喂标签 chips |
| `counts` | 真标签计数 + 「其他」 + 笔记本 | 新增，R2 之后 chips / 标签管理器只认这个 |

- `counts.all` / `counts.untagged` / `counts.tags[].count` / `counts.notebooks[].count` **一律排除软删笔记**
  （`note.deleted_at IS NOT NULL`）——否则「工作」chip 会显示 44 而点进去只有 43 条。
- 一条笔记可以同时属于多个标签，所以 `sum(counts.tags[].count)` **可能大于** `counts.all`，这是正常的。
- `active_default_id` 保留：它只认 `id=1` 存在且未删，与当前筛选无关。

#### 标签域（`GET/POST/PATCH/DELETE /api/tags`）

**名字规范化**（四个标签接口共用同一套，`services/note.py: normalize_tag_name`）：

1. `strip()` 去首尾空白 → 2. 反复去掉**开头**的 `#` 再 `strip()` → 3. 校验：

| 情况 | HTTP | `code` | `message` |
|---|---|---|---|
| 去空白后为空 | 422 | `VALIDATION_ERROR` | 「标签名不能为空」 |
| 长度 > 32 | 422 | `VALIDATION_ERROR` | 「标签名最多 32 个字符」 |
| ∈ `{全部, 其他, 置顶, 回收站}` | 422 | `VALIDATION_ERROR` | 「这是系统保留的名称」 |

> 保留名之所以要拦：前两个是 chips 的固定槽位（「其他」是**派生视图**，`tag` 表里永远没有这一行），
> 后两个是回收站语义。让它们落成真标签，界面上就会出现两个「其他」。
> **32 字上限必须在应用层挡**：`Tag.name` 是 `String(32)`，而 SQLite 不报错、直接**静默截断**。

`GET /api/tags`

```json
{ "code": "OK", "data": {
  "items": [ {"id": 5, "name": "会议", "count": 14}, {"id": 7, "name": "复盘", "count": 0} ],
  "total": 2
}, "message": "" }
```

- 顶层 key 是 **`items`**（与设计 §3.1 一致，U3 已裁）。
- 排序：`count` 降序，同 `count` 按 `name` 升序。
- 用 **LEFT JOIN**，所以刚建出来还没挂笔记的标签（`count = 0`）**也会出现**——
  标签管理器要能看见并删掉自己刚建的空标签（chips 那边才会过滤掉 0）。
- `count` 只数**未删除**笔记。

`POST /api/tags`

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | string | 原始名字（服务端按上面的规则规范化） |

```json
{ "code": "OK", "data": {
  "tag": {"id": 5, "name": "会议", "count": 14},
  "created": false
}, "message": "" }
```

> **幂等，不是 409。** 已存在（`lower()` 比较，大小写不敏感）→ **200** + `created:false` + 既有标签。
> 理由：前端「新建笔记」弹窗里是"现场新建标签"，输入一个已存在的名字应该直接选中它，不该报错。
> `created:true` 才是真的新建了。两种情况的 HTTP 状态码都是 **200**。

`PATCH /api/tags/{tag_id}`

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | string | 新名字（同样走规范化） |

```json
{ "code": "OK", "data": {
  "tag": {"id": 5, "name": "例会", "count": 14}, "renamed": true
}, "message": "" }
```

- 只 `UPDATE tag.name`，**`note_tag` 一行都不动** → 引用它的 14 篇笔记自动跟着改名。
- 新名与**别的**标签 `lower()` 相同 → **409** `CONFLICT`，「已有同名标签「例会」」，**不做自动合并**。
- 新名与本名只差大小写（`Work` → `work`）→ 允许写入，但回 `renamed:false`（语义上不算"改名"，
  前端不必刷新列表顺序）。
- 标签不存在 / 不属于自己 → **404**（不泄露他人标签存在性）。

`DELETE /api/tags/{tag_id}`

```json
{ "code": "OK", "data": {
  "ok": true,
  "tag": {"id": 6, "name": "设计"},
  "affected_notes": 11,
  "orphan_notes": 0
}, "message": "" }
```

两个数字必须分开给，前端据此决定文案：

| 字段 | 含义 |
|---|---|
| `affected_notes` | **带过**这个标签的笔记数（= 当前 `?tag=` 能查到的条数） |
| `orphan_notes` | 其中**删完一个标签都不剩**的笔记数 —— 也就是真正落到「其他」的那些 |

- 两者**都排除软删笔记**：回收站里的笔记不该让 chips 的数字比点进去的条数大。
- `note_tag` 关联行是**物理全删**的（含软删笔记的那些关联）——标签本身都没了，留着孤儿关联只会越积越多，
  且不影响上面两个已经算好的数字。
- **笔记一律不删**，只是少一个标签。
- 种子事实可当断言用：删「设计」→ `affected_notes=11`、`orphan_notes=0`（那 11 篇同时带「工作」）；
  删「工作」→ `44` / `22`。

#### POST /api/notes

| 字段 | 类型 | 说明 |
|---|---|---|
| `title` | string | 空则「无标题笔记」 |
| `content_md` | string | 正文（Markdown），默认 `""` |
| `notebook_id` | int \| null | **不再兜底第一个笔记本**，缺省 = `null` |
| `tags` | string[] | 标签**名**（不是 id）；逐个 `get_or_create` 后批量插 `note_tag` |

```json
// 请求 {"title":"评审复盘","content_md":"## 结论\n…","tags":["会议","复盘"]}
{ "code": "OK", "data": {
  "id": 97, "title": "评审复盘", "tags": ["会议", "复盘"], "notebook_id": null
}, "message": "" }
```

错误：422（`tags` 里有空名 / 超 32 字 / 保留名）、401。

#### PUT /api/notes/{note_id}

| 字段 | 类型 | 说明 |
|---|---|---|
| `title` | string | 省略 = 不动 |
| `content_md` | string | 省略 = 不动 |
| `tags` | string[] | **全量替换**：省略 = 不动标签；`[]` = 清空（该篇落到「其他」）；`["会议","灵感"]` = 恰好这两个 |

- 守卫：三个字段**全都没有** → 422「没有需要保存的内容」（传 `{}` 的既有用例仍 422，文案没变）。
- 响应新增 `tags` 字段（`saved_at` / `word_count` / `excerpt` / `title` / `meta_line` / `html` 全保留）：
  详情面板里点一下标签就是 `PUT {tags:[…]}`，返回的 `tags` 直接回填，不必再拉详情。

```json
// 请求 {"tags":["灵感"]}
{ "code": "OK", "data": {
  "saved_at": "2026-10-18T17:00:00", "word_count": 328, "excerpt": "…",
  "title": "周会纪要 · 10月16日", "meta_line": "…· #灵感",
  "html": "<h1>…</h1>", "tags": ["灵感"]
}, "message": "" }
```

### 4.3 共享空间与分享链接（`app/api/space.py`）

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/spaces` | 登录 | **只返回我参与的空间**（有 `space_member` 行）+ 个人配额 |
| GET | `/api/spaces/{space_id}` | 登录 | 空间详情（**非成员返回 200 + `restricted:true`**，不是 403） |
| POST | `/api/spaces` | 登录 | 新建空间，参数 `name`（必填）、`description?`、`quota_gb?`（1–50，默认 10） |
| POST | `/api/spaces/{space_id}/members/{user_id}` | 成员管理权限 | 改角色，参数 `role: owner\|admin\|editor\|viewer` |
| DELETE | `/api/spaces/{space_id}/members/{user_id}` | 成员管理权限 | 移除成员（其上传的文件保留在空间） |
| POST | `/api/spaces/{space_id}/invites` | `MANAGE_MEMBERS` | 生成邀请链接 |
| GET | `/api/spaces/{space_id}/invites` | `MANAGE_MEMBERS` | 该空间的邀请链接列表 |
| POST | `/api/invites/{invite_id}/status` | `MANAGE_MEMBERS` | 启用 / 停用，参数 `status: active\|disabled` |
| POST | `/api/shares` | `RESHARE` | 创建分享链接 |
| PATCH | `/api/shares/{share_id}` | `RESHARE` | 改分享设置（标题 / 权限 / 有效期 / 提取码） |
| POST | `/api/shares/{share_id}/status` | `RESHARE` | 启用/停用，参数 `status: active\|disabled` |
| POST | `/api/spaces/{space_id}/leave` | 空间成员 | 退出空间；**所有者调用 409**（先转让或解散） |
| POST | `/api/spaces/{space_id}/transfer` | **仅所有者** | 转让所有权并自己退出，参数 `to_user_id`（必须已是成员） |
| DELETE | `/api/spaces/{space_id}` | **仅所有者** | 解散空间，连带文件/回收站/链接/邀请/配额账本全删，**不可撤销** |

**两类"链接"别混用**（同一空间里两者并存，语义完全不同）：

| | `space_invite` | `share_link` |
|---|---|---|
| 给谁 | **登录用户** | **匿名访客** |
| 换到手的 | **成员身份**（可长期操作文件） | **一次性内容访问权**（可带提取码 / 有效期） |
| 落地页 | `/join/{code}`（前端路由） | `/api/share/{code}` |

#### POST /api/shares

| 字段 | 类型 | 说明 |
|---|---|---|
| `space_id` / `node_id` | int | 二选一，决定分享对象 |
| `title` | string | 默认「未命名分享」 |
| `mode` | `preview` \| `download` \| `upload` | 预览 / 可下载 / 投递箱 |
| `expires_in` | int | 有效期（**天**，见 U4），`0` = 永久 |
| `need_code` | bool | 是否需要提取码 |
| `access_code` | string | `need_code=true` 时的提取码 |

返回 `data.share`：`{id, code, url, mode, need_code, access_code, expires_at, expiry_text, status, status_text}`。

> 注意这是**精简形状**，与下面的 `_link_payload` **不同构**：少了 `title` / `mode_text` /
> `mode_upload` / `space_id` / `node_id` / `status_tone`。前端 `onShareCreated()` 需要自己补
> `space_id`（= 当前空间）/ `node_id`（null），否则新建出来的卡片既判不出归属、也显示不了
> 「编辑设置」的正确态。要拿完整载荷请用 `GET /api/spaces/{id}` 或 `PATCH /api/shares/{id}`。
>
> `access_code` 在这个响应里、以及 `GET /api/spaces/{id}` 的 `links[i]` 里都会回传
> （创建者必须能把码告诉访客），**但公开路由永远不返回**——见下方 `_link_payload` 一节。

#### 链接卡载荷 `_link_payload`（`app/api/space.py: _link_payload`）

`GET /api/spaces/{id}` 的 `data.links[i]` 与 `PATCH /api/shares/{id}` 的 `data.share` 是**同一个结构**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `access_code` | string \| null | **仅 `need_code=true` 时非空**；`need_code=false` 时恒 `null`（库里即便残留旧码也不外泄） |
| `space_id` | int \| null | 链接归属空间。前端据此判断"这条链接是不是当前空间的"——演示数据里 `hw-3k9d` 属于空间 2 却挂在空间 1 的列表上，这种卡只能查看 |
| `node_id` | int \| null | 单文件链接的节点 id |

> ⚠️ **公开路由 `/api/share/{code}` 永不返回 `access_code`**（gate 态与 browse 态都不返回）。
> 这是 R8 的安全边界：`_link_payload` 加了 `access_code` 之后，一旦有人把它复用到
> `app/api/share.py`，提取码机制就整体作废。`tests/test_spaces_share.py::test_public_share_payload_never_leaks_access_code`
> 对两条链接 × 两种状态扫原始响应文本，同时断言 `"access_code" not in text` 与 `'"4826"' not in text`。

#### PATCH /api/shares/{share_id}

**省略即不改**——每个字段的"省略"语义都不一样，这是本接口最容易踩的地方：

| 字段 | 类型 | 取值 / 省略语义 | 422 文案 |
|---|---|---|---|
| `title` | string | 去空白后 **1–120** 字；省略 = 不改 | 「标题需 1–120 个字符」 |
| `mode` | `preview` \| `download` \| `upload` | 省略 = 不改 | 「权限取值不合法」 |
| `expires_in` | int | **单位是天**，∈ `{0, 1, 7, 30}`；`0` → `expires_at=null`（不限期）；`n` → `now + n 天`；**省略 = 保持原 `expires_at` 完全不动**（已过期的链接不会因为改个标题就自动续期） | 「有效期取值不合法」 |
| `need_code` | bool | 省略 = 不改；`false` → **同时清空 `access_code`**（旧码立即失效）；`true` 且原本无码 → 自动生成一个 | — |
| `regenerate_code` | bool | **规范字段名**。仅 `need_code=true` 时有意义；`true` → 换一个 4 位新码 | — |
| `reset_code` | bool | **兼容别名**，与 `regenerate_code` 完全等价（`regenerate_code or reset_code`，两者都接受） | — |

鉴权与 `POST /api/shares` 完全同源（`RESHARE`）：`link.space_id` → `require_space`，`link.node_id` → `require_node`。

| 错误 | 场景 | 文案 |
|---|---|---|
| 404 | 链接不存在 / 既无 `space_id` 也无 `node_id` 的孤儿链接 | 「链接不存在」 |
| 403 | 成员但无 `RESHARE`（如 `viewer` 李潇，掩码 3） | 「没有创建分享链接权限」 |
| 422 | `mode` 非法 / `expires_in` 不在 4 个值里 / `title` 空或 >120 | 见上表 |
| 401 | 未登录 | — |

响应回**完整的链接载荷**（前端拿它直接替换卡片，不必再拉一次空间详情）：

```json
// 请求  PATCH /api/shares/1   {"title":"设计共建 · 可下载","mode":"download","expires_in":0,
//                              "need_code":true,"regenerate_code":true}
{ "code": "OK", "data": {
  "share": {
    "id": 1, "code": "design-a7f3", "title": "设计共建 · 可下载",
    "url": "space.zhiyuan.dev/s/design-a7f3", "mode": "download", "mode_text": "可下载",
    "mode_upload": false, "need_code": true, "access_code": "7135",
    "space_id": 1, "node_id": null,
    "expires_at": null, "expiry_text": "不限期",
    "status": "active", "status_text": "生效中", "status_tone": "moss"
  }
}, "message": "" }
```

- 「什么都不改直接保存」= 一次**幂等**的 `PATCH {}`（所有字段省略 → 一个字段都不写）。
- 换码保证**与旧码不同**：`new_access_code()` 是 0000–9999 的随机数，有 1/10000 概率撞上旧码，
  服务层 `_fresh_access_code()` 循环到不同为止，否则「重置了但看起来没变」。
- 每次成功都记一条 `activity_log`（`action="SHARE_UPDATED"`）。

#### POST /api/spaces/{space_id}/members/{user_id}

`{"role": "editor"}` → `{ok, badge:{role,label}}`。**Owner 不可被降级**（服务层拦）。

#### POST /api/spaces

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `name` | string | 必填，去空白后非空 | 空间名（`NewSpaceModal` 额外限 ≤64 字） |
| `description` | string | 可选 | 一句话说明 |
| `quota_gb` | int | 1–50，默认 10 | 空间容量（GB） |

创建者自动成为 `owner`，并**同步写入 `quota_usage` 账本行**（`owner_type='space'`）。
账本行不是可选项：没有它就读不到容量水位，`quota.ensure_capacity()` 的上限判定会失效。

#### POST /api/spaces/{space_id}/invites

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `role` | `viewer` \| `editor` \| `admin` | `editor` | 通过该链接加入后的角色 |
| `expires_in_days` | int | `0`（永久） | 有效期（天） |
| `max_uses` | int | 不限 | 最多可被接受次数 |

返回 `data.invite`：

```json
{ "id": 1, "code": "zcvmwnrw6x", "url": "/join/zcvmwnrw6x",
  "role": "editor", "role_label": "编辑者",
  "status": "active", "status_text": "有效",
  "expires_at": null, "expiry_text": "永久有效",
  "uses_text": "已使用 0 次", "max_uses": null, "used_count": 0,
  "created_text": "刚刚", "last_used_text": "—" }
```

**角色天花板**：不能邀请高于自己的角色（`can_grant_role`），且 `owner` **永远不可**通过邀请授予
（`INVITABLE_ROLES` 不含 owner）→ 越界一律 422「不能邀请高于你自己的角色」。

`status` 由 `state_of()` 推导，取值 `active` / `expired` / `exhausted` / `disabled`。
注意 **`exhausted` 不会回写数据库**：用满次数时库里仍是 `active`，只是前端文案变"已达使用上限"——
这样后续放宽 `max_uses` 就能自然复活，不用手工改状态。

#### 空间生命周期：退出 / 转让 / 解散

三条路径的**唯一区别是"谁调用"**，不用另一个开关参数来区分：

| 调用者是 | 可选动作 | 说明 |
|---|---|---|
| 普通成员（`admin` / `editor` / `viewer`） | `POST .../leave` | 只有一条路，直接退出 |
| 所有者（`space.owner_id`） | `POST .../transfer` 或 `DELETE /api/spaces/{id}` | 空间不能无主，**不允许直接 leave** |

`POST /api/spaces/{space_id}/leave`

```json
{ "ok": true, "space_id": 3, "member_count": 6 }
```

- 只删 `space_member` 行，**不删他上传的文件**（文件属于空间，`owner_type='space'`）。
- 所有者调用：`409 CONFLICT`，文案「你是空间所有者，请先转让所有权或解散空间」。
- 非成员调用：`403 FORBIDDEN`。

`POST /api/spaces/{space_id}/transfer`

| 字段 | 类型 | 说明 |
|---|---|---|
| `to_user_id` | int | 接收者，**必须已是该空间成员**（先邀请加入再转让）|

```json
{ "ok": true, "space_id": 3, "owner_id": 9, "owner_name": "陈舒",
  "member_count": 6, "left": true }
```

一次做完两件事：目标成员 `role` 升为 `owner`、`space.owner_id` 换人、**原所有者的成员行同时删除**
（产品口径是"转让持有权，然后自己退出"）。所以转出方的 `GET /api/spaces` 立刻少这一张卡。

边界：转给自己 → `422`；目标不是成员 → `422`；非所有者 → `403`。

`DELETE /api/spaces/{space_id}`

```json
{ "ok": true, "space_id": 3, "name": "设计共建",
  "files": 12, "folders": 4, "freed_bytes": 5242880, "member_count": 7 }
```

按顺序清空：`share_link` → `space_invite` → `file_node`（含回收站的行）→ 磁盘对象 →
`quota_usage`（`owner_type='space'`）→ `space_member` → `space` 本身。
`freed_bytes` 是删除前的 `used_bytes`（**含回收站**，与配额口径一致）。

- **不可撤销**，前端必须二次确认（`ConfirmDialog` + 输入空间名）。
- 审计记录在删除**之后**写入：`activity_log.space_id` 没有外键约束，这条记录留着正好说明
  "这个 id 曾经存在、被谁解散了"，动态流里也还能读到空间名。

#### 空间卡上的 `is_owner` / `role`

`GET /api/spaces` 与 `GET /api/spaces/{id}` 的每张卡都带两个字段，**前端按钮显隐只认它们**：

| 字段 | 类型 | 含义 |
|---|---|---|
| `is_owner` | bool | `space.owner_id == 当前用户`，决定显示「转让/解散」还是「退出」 |
| `role` | string | `owner` / `admin` / `editor` / `viewer`，非成员时为 `null` |

不要用 `can_manage` 推断所有者：`admin` 也有 `MANAGE_MEMBERS`，但他只能退出，不能解散。

### 4.5 通过邀请加入（`app/api/space.py`）
| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/join/{code}` | **匿名可** | 邀请落地页数据 |
| POST | `/api/join/{code}` | 登录 | 接受邀请成为成员（幂等） |

`GET` 只暴露"进这个空间需要知道的信息"，**绝不返回成员列表 / 文件 / 配额**：

```json
{ "code": "OK", "data": {
  "code": "zcvmwnrw6x",
  "space": { "id": 1, "name": "设计共建", "description": "..." },
  "inviter": "林知远",
  "role": "viewer", "role_label": "只读",
  "state": "active", "state_text": "有效",
  "expiry_text": "7 天后失效",
  "can_join": true, "already_member": false, "authenticated": false
} }
```

`POST` 返回 `{space_id, joined, role, role_label}`。`joined=false` 表示**本来就是成员**（不报错）。
拒绝顺序很关键：**先判"已是成员"，再看链接状态** —— 否则一个已经加入的人点旧链接会被
"已达使用上限"挡回去，体验上很怪。链接不可用时返回 422，文案见 `REJECT_MESSAGES`：

| `state` | 文案 |
|---|---|
| `expired` | 邀请链接已过期 |
| `exhausted` | 邀请链接已达使用上限 |
| `disabled` | 邀请链接已停用 |

前端落地页是 `/join/:code`（`JoinView.vue`）；未登录时先跳 `/login?next=/join/{code}`，登录后自动回来。

### 4.4 公开分享（`app/api/share.py`，**无需登录**）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/share/{code}` | 分享页四态：`invalid` / `gate`（要提取码）/ `browse`（可浏览）/ `deliver`（投递箱） |
| POST | `/api/share/{code}/verify` | 提交提取码，参数 `access_code` |
| POST | `/api/share/{code}/upload` | 投递箱上传（multipart `file`），仅 `mode=upload` |
| GET | `/api/share/{code}/download/{node_id}` | 下载，仅 `mode=download` 且已过提取码 |

- 提取码通过后写 `zs_share_{code}` Cookie（30 分钟有效）。
- 试错上限 **5 次**（`app/services/share.py: MAX_CODE_ATTEMPTS`），超限 → 429。
- `GET` 的 `data.state` 决定前端渲染哪一屏；`data.blocked=true` 表示已被锁。
- **本组接口的响应里永远没有 `access_code`**（`gate` 与 `browse` 两态都没有）：
  提取码只有创建者/成员侧（§4.3 `_link_payload`）能拿到。改动这块前先看
  `tests/test_spaces_share.py::test_public_share_payload_never_leaks_access_code`。

---

## 5. 后台接口（`app/api/admin.py` + `app/web/media.py`）

全部需要 `AdminUser` 身份，并按能力位校验（能力表见 `app/services/permission.py: ADMIN_CAPS`）。
**只读审计员对所有写接口 403**。

| 方法 | 路径 | 能力位 | 说明 |
|---|---|---|---|
| GET | `/api/admin/stats` | `admin:view` | G1 全量 KPI、健康度、队列、风险；参数 `window`（默认 `7d`） |
| GET | `/api/admin/users` | `users:view` | G2 用户列表；参数 `filter`(`all\|user\|disabled\|admin`)、`q`、`page`、`per_page`(≤200，默认 20) |
| GET | `/api/admin/users/{user_id}/detail` | `users:view` | 用户详情（配额、文件、会话） |
| POST | `/api/admin/users` | `users:write` | 新建前台账号；体：`{username, email, display_name, password, quota_gb?, group_name?}`；`quota_gb` **1–1024 GB**（默认 20），用户名/邮箱重复 → **409** `USERNAME_TAKEN` / `EMAIL_TAKEN` |
| POST | `/api/admin/users/{user_id}` | `users:write` | 调配额 / 改状态；体：`{quota_gb?}` 或 `{status?}`。`quota_gb`：**1–1024 GB**（与建号同口径，缺失/非数字/超界一律 **422**，不会 500）；调整成功会同步 `user.quota_bytes` 与 `quota_usage.capacity_bytes` |
| POST | `/api/admin/users/{user_id}/kick` | `users:write` | 踢下线（撤销全部会话），返回 `revoked` 数量 |
| POST | `/api/admin/users/{user_id}/reset-password` | `users:write` | 重置密码，返回一次性 `temp_password` |
| GET | `/api/review` | `review:view` | G3 队列；参数 `queue`(`ip\|report\|machine\|appeal`)、`q`、`item` |
| GET | `/api/review/{item_id}` | `review:view` | 单条详情（含 `position` / `total` / `reasons`） |
| POST | `/api/review/{item_id}/decide` | `review:decide` | 单条决策：`{action, reason_code, note?}`，**理由码必填** |
| POST | `/api/review/batch` | `review:decide` | 批量决策：`{ids:[], action, reason_code}` |
| POST | `/api/review/{item_id}/skip` | `review:decide` | 跳过（不改数据） |
| GET | `/api/audit` | `audit:view` | G4 审计日志；参数 `range`(`1h\|24h\|7d\|30d`)、`queue`、`action`、`system`(`1\|0`)、`q`、`page`、`per_page` |
| POST | `/api/admin/audit/verify` | `audit:verify` | 全链校验，从 `seq=1` 重算 hash 与 `prev_hash` 衔接 |

> **审计导出不在 `/api` 下**：`GET /admin/audit/export.csv` 返回 CSV 二进制流（带 UTF-8 BOM），
> 供 `<a download>` 直接下载。详见 §6.3。

### GET /api/audit 的筛选契约

后端把可选项一并下发（`data.filters`），**前端不硬编码**：

```json
{ "filters": { "range_key": "24h", "queue_key": "all", "action_key": "all",
               "include_system": true, "keyword": "",
               "ranges": [], "queues": [], "actions": [] } }
```

同理 `GET /api/review` 的 `data.reasons` 是理由码清单，前端只渲染不判断。

---

## 6. 非 `/api` 端点

| 方法 | 路径 | 返回 | 鉴权 |
|---|---|---|---|
| GET | `/` | `200` + `API_ONLY` JSON 指路牌 | 无 |
| GET | `/healthz` | `200` + `{ok,db,seed,version}` | 无 |
| GET | `/thumb/{node_id}` | PNG 二进制 | **401**（未登录）/ **404**（非成员，不泄露存在性） |
| GET | `/admin/audit/export.csv` | `text/csv` 流（BOM 前缀） | 登录 + `audit:export`（只读审计员 403） |

其他任何路径（`/space`、`/login`、`/static/*`…）一律 **404 JSON**，`{"code":"NOT_FOUND"}`。
**后端不托管任何 HTML/静态资源**。

### 6.1 配额对象 `quota`（`app/api/__init__.py: quota_payload`）

| 字段 | 说明 |
|---|---|
| `occupied` | 已占用（**含回收站**），决定"容量是否要涨" |
| `used` | 展示口径（**不含回收站**） |
| `trash` | 回收站占用 |
| `capacity` / `capacity_text` | 配额总量 / 格式化文本 |
| `percent` / `occupied_percent` | 两个口径的百分比（前端进度条用） |
| `level` | 水位等级（正常/接近/已满），决定提示色 |
| `used_text` / `trash_text` / `summary` | 后端算好的文案，前端直接渲染 |
| `file_count` / `folder_count` | 文件数 / 文件夹数 |

### 6.2 `/healthz`

```json
{ "ok": true, "db": true, "seed": "v2", "version": "1.0.0" }
```

`db` 为 false 时说明 SQLite 打不开（卷权限、文件锁）；`seed` 是当前种子版本，
与 `app/db/seed.py: SEED_VERSION` 不一致会自动补种。

### 6.3 审计 CSV

`GET /admin/audit/export.csv?range=24h&queue=all&action=all&system=1&q=`

- 响应头：`Content-Type: text/csv; charset=utf-8`、`Content-Disposition: attachment; filename="..."`、`X-Export-Rows`
- 首列 `序号`，末列 `本行哈希` / `前序哈希`（哈希链可离线复算）
- **导出行为本身也写一条审计**（`AUDIT_EXPORTED`）

> 前端开发期由 Vite 代理该路径（`vite.config.js` 里用正则 `'^/admin/audit/export\\.csv'`）。
> 若自己去部署静态服务器，记得把这条也反代过去，否则下载下来会是一坨 HTML。

---

## 7. 前端调用对照

| 前端模块 | 覆盖接口 |
|---|---|
| `frontend/src/api/auth.js` | `/api/bootstrap`、`/api/auth/login`、`/api/auth/register`、`/api/auth/logout`、`/api/me`（GET/PATCH） |
| `frontend/src/api/drive.js` | `/api/files*`（含 `/copy`）、`/api/folders`、`/api/files/{id}/preview`、`/api/files/{id}/raw` |
| `frontend/src/api/notes.js` | `/api/notes*`、`/api/tags*`（9 个调用：`listNotes` / `noteDetail` / `createNote` / `saveNote` / `deleteNote` + `listTags` / `createTag` / `renameTag` / `deleteTag`） |
| `frontend/src/api/spaces.js` | `/api/spaces*`（含 `leave` / `transfer` / `DELETE`）、`/api/shares*`（含 `PATCH` 改设置）、`/api/spaces/{id}/invites`、`/api/invites/{id}/status`、`/api/join/{code}` |
| `frontend/src/api/misc.js` | `/api/dashboard`、`/api/search`、`/api/prefs/theme`、`/api/placeholder`、`/api/todos*` |
| `frontend/src/api/admin.js` | `/api/admin/*`、`/api/review*`、`/api/audit`、导出 URL |
| `frontend/src/api/share.js` | `/api/share/*` |
| `frontend/src/api/http.js` | 统一 `fetch` 封装：带 Cookie、`X-Requested-With`、错误归一化 |

对应的页面 / 组件：

| 路由 / 组件 | 用到的新接口 |
|---|---|
| `/join/:code`（`JoinView.vue`） | `GET /api/join/{code}`、`POST /api/join/{code}` |
| `/spaces/:id`（`SpaceDetailView.vue`）三 tab | 空间详情、`/api/files?owner_type=space`、members、invites |
| `InvitePanel.vue`（成员与权限 tab） | `POST/GET /api/spaces/{id}/invites`、`POST /api/invites/{id}/status` |
| `FileExplorer.vue`（云空间 / 文件 tab 共用，左树 + 右预览 + 右键菜单） | `/api/files*`、`/api/folders`、`/api/files/doc`、`/api/files/{id}/copy`、`/api/files/{id}/content`、`/api/files/{id}/preview`、`/api/files/{id}/raw` |
| `FilePreview.vue`（只读渲染：纸/表格/幻灯片/图片/音视频） | 纯展示组件，不直接发请求，数据由 `FileExplorer` / `FileViewer` 传入 |
| `FileViewer.vue`（查看/编辑窗口，图片缩放、视频播放、在线编辑） | `GET/PUT /api/files/{id}/content`、`/api/files/{id}/raw`、`/api/files/{id}/download` |
| `ContextMenu.vue`（右键菜单） | 纯交互组件，动作由 `FileExplorer` 发出（复制 / 粘贴 / 重命名 / 删除 / 新建 / 下载） |
| `NewDocModal.vue`（新建类型选择） | `POST /api/folders`、`POST /api/files/doc` |
| `SpacesView.vue` 卡片右上「⋯」菜单 | 所有者：`POST /api/spaces/{id}/transfer`、`DELETE /api/spaces/{id}`<br>成员：`POST /api/spaces/{id}/leave` |
| `TransferSpaceModal.vue`（转让弹窗） | `GET /api/spaces/{id}`（取成员列表）、`POST /api/spaces/{id}/transfer` |
| `NotesView.vue`（备忘录列表 + 编辑器 + chips） | `GET /api/notes`（翻页 / `tag` / `untagged` / `q`）、`GET/PUT/DELETE /api/notes/{id}`、`GET /api/tags` |
| `NoteCreateModal.vue`（新建笔记） | `POST /api/notes`、`POST /api/tags`（现场建标签，幂等） |
| `TagManagerModal.vue`（管理标签） | `GET/POST/PATCH/DELETE /api/tags*` |
| `ShareLinkCard.vue` + `EditShareModal.vue`（共享链接 tab） | `PATCH /api/shares/{id}`、`POST /api/shares/{id}/status` |
| `ProfileModal.vue` / `PrefsModal.vue` | `GET/PATCH /api/me`；偏好只存 `localStorage` |


所有请求都由 `http.js` 统一处理：非 2xx 抛 `ApiError(code, message)`，页面只 `catch` 后 toast。

---

## 8. 手测速查

```bash
# 探活（无鉴权）
curl --noproxy '*' http://127.0.0.1:8010/healthz

# 登录并保存 Cookie（注意 Origin，否则 403）
curl --noproxy '*' -c ck.txt -X POST http://127.0.0.1:8010/api/auth/login \
  -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8010' \
  -d '{"email":"lin@zhiyuan.dev","password":"zhiyuan2026"}'

# 带 Cookie 请求
curl --noproxy '*' -b ck.txt http://127.0.0.1:8010/api/dashboard | head -c 300

# 后台：审计全链校验（需 admin 身份的 Cookie）
curl --noproxy '*' -b ck.txt -X POST http://127.0.0.1:8010/api/admin/audit/verify \
  -H 'Origin: http://127.0.0.1:8010'
```

邀请 → 加入的完整链路（两条 Cookie 罐：A 是空间 owner，B 是被邀请人）：

```bash
# ① A 生成邀请链接（space 1 = 设计共建，owner 才有 MANAGE_MEMBERS）
curl --noproxy '*' -b ckA.txt -X POST http://127.0.0.1:8010/api/spaces/1/invites \
  -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8010' \
  -d '{"role":"viewer","expires_in_days":7}' | tee invite.json

# ② 匿名看落地页（只回空间名/邀请人/角色/有效期）
curl --noproxy '*' http://127.0.0.1:8010/api/join/<code>

# ③ B 登录后接受邀请（幂等，已是成员时 joined=false）
curl --noproxy '*' -b ckB.txt -X POST http://127.0.0.1:8010/api/join/<code> \
  -H 'Origin: http://127.0.0.1:8010'

# ④ B 的空间列表里应立刻出现该空间
curl --noproxy '*' -b ckB.txt http://127.0.0.1:8010/api/bootstrap
```

退出 / 转让 / 解散（`ckA` = 所有者，`ckB` = 普通成员）：

```bash
# ① 成员直接退出（200）
curl --noproxy '*' -b ckB.txt -X POST http://127.0.0.1:8010/api/spaces/1/leave \
  -H 'Origin: http://127.0.0.1:8010'

# ② 所有者调 leave → 409「请先转让所有权或解散空间」
curl --noproxy '*' -b ckA.txt -X POST http://127.0.0.1:8010/api/spaces/1/leave \
  -H 'Origin: http://127.0.0.1:8010'

# ③ 转让给成员 B（B 会自动变成 owner，A 同时被移出空间）
curl --noproxy '*' -b ckA.txt -X POST http://127.0.0.1:8010/api/spaces/1/transfer \
  -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8010' \
  -d '{"to_user_id":<B 的 user_id>}'

# ④ 解散（不可撤销；返回 files / folders / freed_bytes）
curl --noproxy '*' -b ckA.txt -X DELETE http://127.0.0.1:8010/api/spaces/1 \
  -H 'Origin: http://127.0.0.1:8010'
```

| 现象 | 原因 |
|---|---|
| 所有 POST 都 403 | 漏了 `Origin`（或代理把 `Host` 改了 → `changeOrigin: true` 必须改成 false） |
| 401 一直循环 | Cookie 没带上，或 `PS_COOKIE_SECURE=true` 但你在 http 上访问 |
| 下载 CSV 得到 HTML | `/admin/audit/export.csv` 没被代理，被前端 SPA fallback 接走了 |
| 端口连不上 | 后端与容器同时抢 8010，见 `docs/07-CONFIG.md` §2 |
| 邀请返回 422「不能邀请高于你自己」 | 用 admin 身份在 editor 角色下邀请，或传了 `role=owner` |
| `leave` 返回 409 | 你是 `space.owner_id`，先 `transfer` 或 `DELETE`，不要硬退 |
| `transfer` 返回 422 | `to_user_id` 不是该空间成员（先走邀请链接加入） |
