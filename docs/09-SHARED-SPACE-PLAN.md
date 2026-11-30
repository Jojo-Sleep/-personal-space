# 共享空间改造方案（已落地，见 §12 结果与偏离）

> 对应 6 条需求：5 个占位功能落地、共享空间改成"文件夹式"管理器、容器数据落 `D:\store`、
> 空间列表按成员过滤、邀请链接加入。
>
> **本文只给方案，未改动任何代码。** 确认后按 §10 的批次实施。

---

## 0. 一句话结论

5 个「演示版说明」里，**3 个的后端接口早就写完了**，纯粹是前端没接表单：

| 占位功能 | 前端入口 | 后端现状 | 真正缺什么 |
|---|---|---|---|
| 新建共享空间 | `SpacesView.vue:44` | ✅ `POST /api/spaces` 已实现 | 只缺表单弹窗（+ 一个配额账本的坑，见 §2.1） |
| 新建共享链接 | `SpaceDetailView.vue:121` | ✅ `POST /api/shares` 已实现，连提取码都会自动生成 | 只缺表单弹窗 |
| 偏好设置 | `AppShell.vue:173` | 🟡 主题已有 `POST /api/prefs/theme` | 通知开关要不要落库（见 §2.3） |
| 个人资料 | `AppShell.vue:170` | ❌ 没有接口 | 新增 `PATCH /api/me` |
| 邀请成员 | `SpaceDetailView.vue:116` | ❌ `/invite` 返回的是假 URL | 邀请链接整套（表 + 接口 + 页面） |

真正的工作量在后三条：**空间文件管理器**（§3）、**邀请链接**（§6）、**空间可见性**（§5）。
存储迁移（§4）是纯配置，不动业务代码。

---

## 1. 现状盘点（改之前必须知道的三个事实）

### 1.1 共享空间的文件能力其实已经通了

`GET /api/files?space={id}&folder={n}` **已经实现且带权限**：

```python
# app/api/file.py:91  list_files
if space:
    space_obj = await permsvc.require_space(db, int(space), user, permsvc.VIEW)
    otype, oid = OWNER_SPACE, int(space)
    mask = await permsvc.space_mask(db, int(space), user)
```

上传 / 新建文件夹 / 改名 / 移动 / 软删 / 还原 / 下载 也都支持 `owner_type=space`，
`DriveView.vue` 甚至已经能吃 `?space=` 参数。

**也就是说：需求 2 不是"新建一套文件系统"，而是"把已经能用的能力搬到空间页里，并做成三栏"**。

### 1.2 空间列表现在返回"全部活跃空间"

```python
# app/services/stats.py:232
async def spaces_of_user(db, user_id) -> list[Space]:
    """侧栏切换卡列出的空间（演示口径：全部活跃空间，共 4 个）。"""
    ...  # 只 where status=active，完全没用 user_id
```

这就是需求 4 那个截图的根因。有 4 处调用它：`/api/spaces`、`/api/files` 的 `spaces` 字段、
`bootstrap.nav.spaces`、首页 dashboard。

### 1.3 没有数据库迁移工具

`Base.metadata.create_all` 只会 **建新表**，不会给已有的表加列。
所以本方案 **只新增表，不改任何现有列**（否则只能删库重建）。详见 §7。

---

## 2. 需求 1 · 五个占位功能怎么实现

### 2.1 新建共享空间

**后端**：`POST /api/spaces` 已存在，`permission.create_space()` 会建空间 + 把创建者写成 Owner 成员。
**但有个坑**：它**没有建 `quota_usage` 账本行**（对比 `seed.py` 是给每个空间都建了的）。
不补这一行，新空间的配额水位会读到 0，上传时 `quota.ensure_capacity()` 行为不确定。

改动：

```python
# app/services/permission.py: create_space 尾部补一行
db.add(QuotaUsage(owner_type=OWNER_SPACE, owner_id=space.id,
                  used_bytes=0, trash_bytes=0, file_count=0, folder_count=0,
                  capacity_bytes=space.quota_bytes, reconciled_at=app_time()))
```

**前端**：`SpacesView.vue` 把 `ui.openPlaceholder(...)` 换成 `Modal` 表单。

| 字段 | 控件 | 校验 |
|---|---|---|
| 空间名称 | input | 必填，1–64 字，同名不算错（允许重名） |
| 空间说明 | textarea | 选填，≤500 字 |
| 空间配额 | select 1 / 5 / 10 / 20 / 50 GiB | 默认 10 GiB |

提交成功后：`router.push('/spaces/' + space_id)`，直接进新空间的"文件"页（空目录 + 上传引导）。
同时写一条 `activity_log`（`action=SPACE_CREATED`，需在 `models/ops.py` 加常量）。

### 2.2 个人资料

新增 `GET /api/me` + `PATCH /api/me`（复用 `bootstrap` 的 `user_payload` 结构）。

| 字段 | 可否改 | 说明 |
|---|---|---|
| `display_name` | ✅ | 1–32 字，改完头像首字跟着变（`User.initial` 是算出来的） |
| `avatar_color` | ✅ | 只能从 8 个设计令牌色里选（`seed_content.AVATAR_COLORS`），不允许自定义 HEX，否则设计系统会崩 |
| `email` | ❌ 只读 | 改邮箱要重新验证归属，演示版不做；界面上显示但置灰 |
| `username` | ❌ 只读 | 它是 ACL 的 `subject_key`，改了会让历史权限记录对不上 |
| `group_name` | ❌ 只读 | 后台/管理员维护的字段 |
| 密码 | ❌ | 单独做"修改密码"要旧密码校验 + 踢会话，本批不做（在 §11 标记为可选） |

**不新增表、不新增列**，全部复用 `user` 表现有字段。

### 2.3 偏好设置

分两类，处理方式不同：

| 偏好 | 存储 | 现状 |
|---|---|---|
| 主题（浅色/深色） | 已有 `POST /api/prefs/theme` + `user.theme` + Cookie `zs_theme` | ✅ 只需补一个设置弹窗里的开关 |
| 上传后是否弹提示 / 列表密度 / 默认视图 | **localStorage**（纯前端，不影响任何业务口径） | 新增，前端 `stores/prefs.js` |
| 通知偏好（站内信 / 邮件 / 每周摘要） | 二选一，见下 | 待定 |

通知偏好有两个选项：

- **方案 A（推荐，本批）**：只做界面 + 存 localStorage，标注"演示版：通知策略未接入发件服务"。
  理由：`outbox` 表目前只落不发（`status=queued`），改了也不会真发信，落库没有实际收益。
- **方案 B**：新增 `user_pref(user_id, key, value)` 表落库，为将来接真实发件留口子。

我建议 A，把 B 留给"什么时候真要发信"再做。

### 2.4 新建共享链接

**后端 `POST /api/shares` 已经完整**，`sharesvc.create()` 里 `need_code=True` 时会 `new_access_code()` 自动生成 4 位码，`expires_in` 自动算 `expires_at`。前端只需表单。

| 字段 | 控件 | 说明 |
|---|---|---|
| 标题 | input | 默认「{空间名} · 分享」 |
| 权限模式 | 单选 3 项 | 仅预览不可下载 / 可下载 / 仅上传（投递箱） |
| 有效期 | 单选 | 1 天 / 7 天 / 30 天 / 永久（`expires_in=0`） |
| 提取码 | 开关 | 打开后展示后端生成的四位码，可手动改；关掉则 `need_code=false` |

创建成功后在"共享链接"卡片列表顶部插入新卡（不整页刷新），并 toast 提示"链接已复制"。

### 2.5 邀请成员

**不做"输入邮箱发送邀请邮件"**（那才真的需要邮件服务）。
改成 **生成邀请链接 + 可选设定有效期/次数**，见 §6 —— 这也正好是需求 5。

---

## 3. 需求 2 · 共享空间改成 Windows 资源管理器式

### 3.1 布局

`/spaces/:id` 从「成员表 + 链接卡」改成 3 个 Tab，默认第一个：

```
┌──────────────────────────────────────────────────────────────┐
│ 设计共建   7 名成员 · 6.2 GB / 50 GB      [邀请成员] [新建链接] │
├──────────────────────────────────────────────────────────────┤
│ [ 文件 ]  [ 成员与权限 ]  [ 共享链接 ]                        │
├───────────┬────────────────────────────────┬─────────────────┤
│ 📁 设计稿  │  名称   修改时间   大小  状态   │  （预览区）      │
│  📁 首页   │  📁 切图    今天 15:40   —     │  ┌──────────┐   │
│  📁 详情页 │  📄 首页-v3.png 今天 14:02 2.1MB│  │  缩略图   │   │
│ 📁 交付物  │  📄 说明.md  昨天 18:20  4KB   │  └──────────┘   │
│ 📁 素材    │                                │  首页-v3.png    │
│           │                                │  2400×1600 · 2.1 MB│
│           │                                │  [下载] [改名]   │
└───────────┴────────────────────────────────┴─────────────────┘
```

对齐需求里那张 Windows 截图：**左侧目录树 + 中间文件列表 + 右侧预览**（"选择要预览的文件"）。
空间名、成员数、配额条保持在顶部卡片，成员/链接降级为 Tab（不再占整页）。

### 3.2 数据来源（几乎不需要新接口）

| 区域 | 数据来源 | 是否新增 |
|---|---|---|
| 顶部卡片 | 复用现有 `GET /api/spaces/{id}` 的 `space` + `card` | 否 |
| 文件列表 | `GET /api/files?space={id}&folder={n}&view=&sort=&q=&type=` | 否 |
| 左侧目录树 | `GET /api/files?space={id}&folder={n}&type=dir`（只要子目录） | 否 |
| 右侧预览（图片） | `GET /thumb/{id}`（已有）+ `GET /api/files/{id}`（宽高/大小） | 否 |
| 右侧预览（文本） | **`GET /api/files/{id}/preview`** | **是**（见 3.3） |
| 上传/新建夹/改名/移动/删除/下载 | 现有 `/api/files*` 全套 | 否 |

### 3.3 唯一的新接口：文本预览

```python
@router.get("/files/{node_id}/preview")
async def preview_file(node_id, user, db):
    """文本类文件前 64 KB 预览（只读，纯文本返回，不渲染 HTML）。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.VIEW)
    # 只允许 text/* + json/markdown/csv；超出 64KB 截断并标 truncated=True
    # 种子里的假文件没有真实字节 → 返回占位文本（与 open_download 同款策略）
```

安全要点：**必须按纯文本返回**（`Content-Type: text/plain; charset=utf-8`），
前端用 `{{ text }}` 插值或 `textContent` 渲染，绝不能 `v-html` —— 否则用户上传的
SVG/HTML 会变成存储型 XSS。

### 3.4 复用而不是重写

现在 `DriveView.vue` 里那套列表/排序/视图切换/抽屉已经能跑空间数据了。
做法：抽出 `components/FileExplorer.vue`（props: `ownerType` / `ownerId` / `spaceId`），
`DriveView` 与 `SpaceDetailView` 都用它，避免两套代码日后行为不一致。

风险点：`DriveView` 有回收站模式、面包屑、批量操作等分支，抽取时要保证个人空间行为零变化
（现有 167 条测试 + CDP 视觉测试会兜住）。

### 3.5 关于「不需要连接」

不做任何"挂载/连接/同步"概念。**被邀请进空间 = 立刻拥有该角色的文件操作能力**：

| 角色 | 看 | 下载 | 上传 | 改名/移动 | 删除 | 管成员 | 建链接 |
|---|---|---|---|---|---|---|---|
| owner | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| admin | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ 可管成员不可建链接（掩码 191） |
| editor | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ | ✅ |
| viewer | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |

这套掩码 `ROLE_MASK` 已经存在且被服务端强制执行，前端只按 `masks` 置灰按钮。

### 3.6 本批不做

拖拽移动文件、右键菜单、多选批处理、上传文件夹。第一版先把"能看能传能改"跑通。

---

## 4. 需求 3 · 容器数据落 `D:\store`

### 4.1 先分清"三块东西"

| 东西 | 现在在哪 | 能不能改 |
|---|---|---|
| 项目数据（SQLite / 上传文件 / 缩略图 / 导出） | 命名卷 `zhiyuan-api-data` → `/var/lib/docker/volumes/...`（物理在 **C 盘**） | ✅ 可以改到 D:\store |
| 镜像层（`zhiyuan-api:latest` 315 MB） | Docker Desktop 的 `ext4.vhdx`（**C 盘**） | 只能改 Docker Desktop 全局设置 |
| 其它容器的数据（Dify 11 个 + ps-* 4 个） | 同上 | 同上 |

所以「不要占 C 盘」要分两步才彻底，但**第一步就能解决 99% 的增量**（上传的文件才是会长大的那个）。

### 4.2 方案 A（推荐）：只把大文件搬走，SQLite 留在卷里

```yaml
# docker-compose.yml
services:
  api:
    environment:
      PS_STORAGE_DIR: /data-store/files
      PS_THUMB_DIR: /data-store/thumbs
      PS_EXPORT_DIR: /data-store/exports
    volumes:
      - zhiyuan-api-data:/app/data                 # 只放 app.db（约 1 MB，WAL 必须留在块设备上）
      - D:/store/zhiyuan:/data-store               # 文件 / 缩略图 / 导出
```

为什么 SQLite 不一起搬：`app/db/session.py` 显式开了 `PRAGMA journal_mode=WAL`，
WAL 依赖共享内存映射（`-shm`），而 Windows 目录 bind mount（9p/virtiofs）上的文件锁不可靠，
典型症状是 `database is locked`、偶发 `disk I/O error`，严重时库损坏。
**这是 compose 里原来那条注释警告的事，不是猜的。**

再补一条保护：`.env` / compose 里**不要**设 `PS_DB_URL`，让它继续用默认的 `/app/data/app.db`。

### 4.3 方案 B：全量搬到 D 盘（含 app.db）

需要额外改代码：新增 `PS_SQLITE_JOURNAL` 配置，容器里用 `journal_mode=DELETE` 替代 WAL。

```
优点：D 盘一个目录装完，C 盘只留镜像
代价：失去 WAL 并发（单用户演示无所谓）；写放大，删除/更新变慢
风险：bind mount 上 SQLite 仍可能出现偶发锁失败，出问题排查成本高
```

### 4.4 方案 C（可选，彻底）：把 Docker 引擎的磁盘映像也搬到 D 盘

Docker Desktop → Settings → Resources → Advanced → **Disk image location** 改成 `D:\store\docker`。
这一步会搬整个 `ext4.vhdx`，**影响全部 17 个容器**（含 Dify），必须停 Docker 后操作，
耗时取决于现有体积。建议**单独一次做，不和代码改动混在一起**。

### 4.5 迁移步骤（方案 A，5 分钟）

```powershell
# 1) 停容器
docker compose -p zhiyuan-api down

# 2) 把现有数据导出来（现在只有 5.4 MB）
New-Item -ItemType Directory -Force D:\store\zhiyuan | Out-Null
docker run --rm -v zhiyuan-api-data:/from -v D:/store:/to alpine `
  sh -c "cp -a /from/files /from/thumbs /from/exports /to/zhiyuan/ 2>/dev/null; ls -R /to/zhiyuan | head -20"

# 3) 改 compose（上面 4.2 的 volumes + environment）
# 4) 重起，验证
docker compose -p zhiyuan-api up -d
curl --noproxy '*' http://127.0.0.1:8010/healthz   # 或 8000，看你最终选的端口
```

验收：上传一个文件 → 在 `D:\store\zhiyuan\files\` 里能看到它的 storage_key 对应文件；
`docker volume inspect zhiyuan-api-data` 的体积不再增长。

---

## 5. 需求 4 · 空间列表只显示"我在的空间"

### 5.1 改一行查询

```python
# app/services/stats.py:232
async def spaces_of_user(db, user_id) -> list[Space]:
    """我参与的空间（owner/admin/editor/viewer 都算）。"""
    result = await db.execute(
        select(Space)
        .join(SpaceMember, SpaceMember.space_id == Space.id)
        .where(SpaceMember.user_id == user_id, Space.status == SPACE_STATUS_ACTIVE)
        .order_by(Space.id)
    )
```

4 处调用自动全部生效（列表 / 侧栏 / 文件页空间切换 / 首页）。

### 5.2 非成员直达 `/spaces/{id}` 怎么处理

现在返回 `restricted:true` 并展示 **成员人数 + 所有者姓名**。这既是需求 4 截图里那张卡，
也是一处**信息泄露**（不该让外人知道这个空间有几个人、谁所有）。

改成：

```
┌────────────────────────────────────────┐
│              🔒                         │
│      你还不是这个空间的成员              │
│  可用邀请链接加入，或联系空间所有者       │
│                                        │
│  [ 输入邀请码/链接 ]  [ 返回共享空间 ]    │
└────────────────────────────────────────┘
```

- 去掉 `member_count` / `owner_name`（接口层面也删，不只是前端不渲染）；
- 保留"空间存在"这个事实（否则用户分不清"邀请码错"和"空间被删"）；
- 提供邀请码输入框，直接调 §6 的接受接口。

### 5.3 会破的测试（必须同步改）

| 测试 | 现在 | 改后 |
|---|---|---|
| `tests/test_acceptance.py:55` | `len(data["spaces"]) == 4` | `== 2`（lin 在设计共建 + 2026 校招） |
| `tests/test_api_contract.py:188` | 断言 4 张卡的成员数 | 改成对照 lin 的 2 个空间 |
| `tests/test_seed_idempotent.py:122` | `counts["space"] == 4` | 不变（这是表行数，不是可见数） |

### 5.4 演示数据的影响（要提前知道）

改完后各账号能看到的空间：

| 账号 | 可见空间 | 说明 |
|---|---|---|
| `lin` | 设计共建、2026 校招 | 首页侧栏从 4 个变 2 个 |
| `chen` | 设计共建、作业投递箱、读书会 | 3 个 |
| `zhou` | 设计共建、读书会、2026 校招 | 3 个 |
| `li` | 设计共建、读书会 | 2 个（且是 viewer） |

如果希望设计稿那种"4 个空间"的观感，就把 `lin` 补进另外两个空间（改种子），
**但这会违背需求 4 的本意**，我建议不改种子，接受侧栏变短。

---

## 6. 需求 5 · 邀请链接加入空间

### 6.1 为什么新建一张表，而不是复用 `share_link`

| | `share_link`（已有） | `space_invite`（新增） |
|---|---|---|
| 目的 | 让**匿名访客**访问内容 | 让**登录用户**成为成员 |
| 结果的权限 | 一次性的预览/下载/上传 | 长期的 editor/viewer 角色 |
| 需要的字段 | mode / need_code / max_downloads | role / max_uses / used_count |
| 过期语义 | 链接失效 | 邀请失效（已加入的人不受影响） |

混在一张表里，`mode` 会变成 4 值且一半字段对彼此无意义，权限判定也会分叉。分开更干净。

### 6.2 表结构

```sql
CREATE TABLE space_invite (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  code         VARCHAR(32)  NOT NULL UNIQUE,      -- /join/<code>，10 位随机
  space_id     INTEGER      NOT NULL REFERENCES space(id) ON DELETE CASCADE,
  role         VARCHAR(16)  NOT NULL DEFAULT 'editor',  -- 可邀请成 viewer/editor
  created_by   INTEGER      NULL REFERENCES user(id) ON DELETE SET NULL,
  expires_at   DATETIME     NULL,                 -- NULL = 永久
  max_uses     INTEGER      NULL,                 -- NULL = 不限次数
  used_count   INTEGER      NOT NULL DEFAULT 0,
  status       VARCHAR(12)  NOT NULL DEFAULT 'active',  -- active / disabled / expired
  created_at   DATETIME     NOT NULL,
  last_used_at DATETIME     NULL
);
CREATE INDEX ix_space_invite_space ON space_invite(space_id, status);
```

`status` 与 `expires_at` 并存是刻意的冗余：前者进索引做列表筛选，后者是精确时刻，
过期由服务层按 `app_time()` 判定后回写（和 `share_link` 同一套路）。

### 6.3 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| `POST` | `/api/spaces/{id}/invites` | `MANAGE_MEMBERS` | 建邀请链接：`{role, expires_in_days, max_uses}` → `{code, url, expires_text}` |
| `GET` | `/api/spaces/{id}/invites` | `MANAGE_MEMBERS` | 该空间的有效邀请列表（含已用次数） |
| `POST` | `/api/invites/{id}/status` | `MANAGE_MEMBERS` | 停用/启用 |
| `GET` | `/api/join/{code}` | **公开（免登录）** | 只返回：空间名、邀请人、剩余有效期、目标角色。**不含成员列表、不含文件** |
| `POST` | `/api/join/{code}` | 需登录 | 接受邀请 → 加成员 → 返回 `{space_id}` |

替换掉现在这个假实现：

```python
# app/api/space.py:255 现在的样子（要删）
"invite_url": f"space.zhiyuan.dev/join/{space_id}-{app_time().strftime('%m%d')}"
```

### 6.4 边界条件（每一行都要有明确文案）

| 情况 | 结果 |
|---|---|
| 未登录访问 `/join/xxx` | 跳 `/login?next=/join/xxx`，登录后自动回到邀请页 |
| 已经是成员 | 不报错，直接跳 `/spaces/{id}`，提示"你已是该空间成员" |
| 邀请已过期 | 422「邀请链接已过期，请联系空间所有者重新获取」 |
| 邀请被停用 | 422「邀请链接已停用」 |
| 次数用尽 | 422「邀请链接已达使用上限」 |
| 空间已归档 | 422「该空间已归档，无法加入」 |
| 目标角色 ≥ 创建者角色 | 创建时就拒绝（不能让 editor 邀出一个 admin） |
| 自己邀自己 | 忽略（幂等） |

### 6.5 前端页面

新增 `views/JoinView.vue` + 路由 `/join/:code`（`meta: { public: true }`，独立 layout，同 `/s/:code`）。

```
┌────────────────────────────────────┐
│            设计共建                 │
│   邀请你加入共享空间（编辑权限）      │
│   邀请人：林知远 · 7 天后失效        │
│                                    │
│         [ 加入空间 ]                │
│   （未登录时按钮变成"登录后加入"）    │
└────────────────────────────────────┘
```

`SpaceDetailView` 的「邀请成员」按钮改成打开**邀请面板**：角色选择 + 有效期 + 次数 → 生成链接 + 复制。

### 6.6 审计

- `INVITE_CREATED` — 谁为哪个空间建了邀请（含角色、有效期）
- `INVITE_ACCEPTED` — 谁通过哪个邀请加入了哪个空间
- `MEMBER_ADDED` 也可复用现有 `activity_log` 的 11 种 action 之外的扩展

都写进 `activity_log`（D1 动态流会显示"xxx 加入了 设计共建"），管理员操作的再写 `audit_log` 哈希链。

---

## 7. 数据库变更清单

**只加表，不改列**（没有 Alembic，`create_all` 不会 ALTER）。

| 表 | 类型 | 说明 |
|---|---|---|
| `space_invite` | 新增 | §6.2 |
| `user_pref` | 新增（**仅当**偏好选方案 B） | `(user_id, key, value)`，复合主键 |

`create_all` 会自动建新表，**不影响现有 23 张表的数据**，也不需要重置 `data/app.db`。
启动自检 `_assert_integrity()` 的行数门槛只校验已有表，新增表不会被它拦。

⚠️ 如果后面想给 `user` 加 `bio` / `phone` 这类列，**必须**：
删库重建，或手动 `sqlite3 data/app.db "ALTER TABLE user ADD COLUMN bio VARCHAR(200)"`。
本方案刻意回避了这一点。

---

## 8. 接口变更清单

| 方法 | 路径 | 状态 |
|---|---|---|
| `GET` | `/api/files?space=&folder=&type=dir` | 已有，仅新增 `type=dir` 用法（已支持） |
| `GET` | `/api/files/{id}/preview` | **新增** |
| `GET` / `PATCH` | `/api/me` | **新增** |
| `POST` | `/api/spaces/{id}/invites` | **新增** |
| `GET` | `/api/spaces/{id}/invites` | **新增** |
| `POST` | `/api/invites/{id}/status` | **新增** |
| `GET` / `POST` | `/api/join/{code}` | **新增** |
| `POST` | `/api/spaces/{id}/invite` | **删除**（假实现） |
| `GET` | `/api/spaces/{id}` | **改**：非成员响应去掉 `member_count` / `owner_name` |
| `GET` | `/api/spaces` | **改**：只返回我参与的空间 |

---

## 9. 前端文件变更清单

| 文件 | 动作 |
|---|---|
| `views/SpaceDetailView.vue` | 重写为 Tab 结构（文件 / 成员 / 链接） |
| `components/FileExplorer.vue` | **新增**（从 DriveView 抽出，三栏 + 预览） |
| `components/InvitePanel.vue` | **新增**（角色 + 有效期 + 生成链接 + 复制） |
| `components/NewSpaceModal.vue` | **新增**（新建空间表单） |
| `components/NewShareModal.vue` | **新增**（新建链接表单） |
| `components/ProfileModal.vue` | **新增**（个人资料） |
| `components/PrefsModal.vue` | **新增**（偏好设置） |
| `views/JoinView.vue` | **新增**（`/join/:code`） |
| `views/DriveView.vue` | 改为使用 `FileExplorer`（行为必须零变化） |
| `views/SpacesView.vue` | 新建空间接真实接口 |
| `layouts/AppShell.vue` | 三个 `placeholder(...)` 换成打开对应弹窗 |
| `router/index.js` | 加 `/join/:code` |
| `api/spaces.js` / `api/misc.js` / `api/drive.js` | 加对应方法，删 `invite` 假方法 |
| `stores/prefs.js` | **新增**（localStorage 偏好 + 主题） |

---

## 10. 实施顺序（4 批，每批可独立验收）

| 批次 | 内容 | 验收标准 | 风险 |
|---|---|---|---|
| **1** | 存储迁移到 `D:\store`（§4.2 方案 A） | 上传文件落在 D 盘；容器 healthy；`pytest` 167 通过 | 低（纯配置） |
| **2** | 空间可见性（§5）+ 新建空间（§2.1）+ 新建链接（§2.4）+ 个人资料（§2.2）+ 偏好（§2.3） | 用 `lin` 登录只看到 2 个空间；4 个弹窗都能真做事；`pytest` 全绿（含改动后的断言） | 中（要改 3 处测试断言） |
| **3** | 空间文件管理器（§3） | 成员能在空间里浏览/上传/新建夹/改名/删除/预览；viewer 按钮全灰；`pytest` + CDP 视觉测试通过 | **高**（DriveView 抽取是主要回归风险） |
| **4** | 邀请链接（§6） | A 生成链接 → B 打开 → 登录 → 加入 → 立刻能操作文件；过期/停用/满次/已是成员四种边界文案正确 | 中 |

批次 1 与 2 可以并行；批次 3 建议单独一批（回归面最大）。

---

## 11. 需要你拍板的 6 件事

| # | 问题 | 我的建议 |
|---|---|---|
| 1 | 容器存储用**方案 A**（文件走 D 盘，SQLite 留卷）还是**方案 B**（连库一起搬，需关 WAL）？ | **A**，安全且解决增量 |
| 2 | 要不要顺带把 Docker 引擎的磁盘映像也搬到 `D:\store\docker`（方案 C，影响全部 17 个容器）？ | 单独一次做，不和本次混 |
| 3 | 通知偏好是**只存前端**（方案 A）还是**落库 `user_pref`**（方案 B）？ | 只存前端，等真要发信再说 |
| 4 | 邀请默认给什么角色？可选 `viewer` / `editor` 还是固定 `editor`？ | 默认 `editor`，允许创建时降级到 `viewer` |
| 5 | 有效期选项给你哪几档？ | 1 天 / 7 天 / 30 天 / 永久 + 次数 1 / 10 / 不限 |
| 6 | 空间里**成员能否删除别人上传的文件**？现在 `ROLE_MASK` 是「editor 可删任何文件」 | 保持现状（`editor` 能删），真实产品通常只允许删自己的 —— 要改就是 `file_service` 里加 `created_by` 判定 |

另外两个小确认：

- 需求 4 改完后 `lin` 首页侧栏只剩 2 个空间（设计稿画的是 4 个）。**接受，还是把 `lin` 补进另两个空间？**
- 版本号：这次改动加了不少能力，要不要把 `app/__init__.py` 的 `__version__` 和首页"演示数据"标注同步更新？

---

## 12. 落地结果（已完成，与本方案的差异）

四批全部落地，`uv run pytest -q` → **174 passed**，`npm run build` → 116 modules 无错。

### 12.1 实际交付

| 需求 | 落地形态 | 关键文件 |
|---|---|---|
| 1 · 五个占位功能 | 全部改成真弹窗 / 真接口，占位层只剩"升级容量""免费注册"等确实需要外部服务的入口 | `ProfileModal` / `PrefsModal` / `NewSpaceModal` / `NewShareModal` / `InvitePanel` |
| 2 · 资源管理器 | 空间详情「文件」tab 内嵌三栏浏览器（目录树 / 列表 / 预览），**未抽取 DriveView** | `SpaceFilesPanel.vue` |
| 3 · 存储落 D 盘 | 方案 A：命名卷放 SQLite，`D:/store/zhiyuan` 放文件/缩略图/导出 | `docker-compose.yml` |
| 4 · 空间可见性 | `spaces_of_user()` 改 join `space_member`；非成员进详情页只看到"粘贴邀请链接" | `services/stats.py`、`SpaceDetailView.vue` |
| 5 · 邀请链接 | 新表 `space_invite` + `services/invite.py` + `/join/{code}` 落地页 | `models/space.py`、`api/space.py`、`JoinView.vue` |

### 12.2 与本方案的 4 处偏离（都是主动收窄）

| # | 方案里写的 | 实际做法 | 为什么 |
|---|---|---|---|
| 1 | 从 `DriveView` 抽 `FileExplorer` 复用 | 新写 `SpaceFilesPanel`，只调同一套 `/api/files*` | 抽 DriveView 是"高"风险回归面（§10 自己也标了），而两者交互差异比想象大（空间无回收站、有角色灰化）。共用的是**接口**，不是组件 |
| 2 | 邀请次数用尽 → 写 `status='disabled'` | **不回写**，由 `state_of()` 推导 `exhausted` | 回写会让"放宽上限"变成手工改库；推导状态则天然复活 |
| 3 | 通知偏好落库 | 只存 `localStorage`（`stores/prefs.js`） | 演示站没有发信通道，落库等于造假数据 |
| 4 | 侧栏「新建共享空间」不在清单里 | 一并改成真弹窗 | 原来它还在弹"演示版说明"，和 §2.1 自相矛盾 |

### 12.3 顺带修掉的两个坑

- **`exhausted` 判定顺序**：`accept()` 原本先看链接状态再看"是否已是成员"，导致老成员点旧链接被"已达使用上限"挡住。改为先判成员身份。
- **`create_space` 漏建配额账本行**：新空间读不到容量水位，`ensure_capacity()` 上限判定失效。种子数据每个空间都建了行，运行时创建却没建。

### 12.4 验证方式

| 层面 | 手段 | 结果 |
|---|---|---|
| 接口契约 | `tests/test_api_extra.py` 新增 6 个用例（邀请创建/加入、角色天花板、过期拒绝、空间可见性、资料白名单、文本预览） | 通过 |
| 真实浏览器 | `tests/test_responsive_cdp.py` 新增 `/join/{code}` 与空间详情三 tab 两个用例 | 8 passed |
| 容器 | 重建镜像后 `/api/spaces/1/invites` 从 404 → 200，`lin` 仍只看到 2 个空间，配额 12.4 GB / 20 GB | healthy |
| 数据一致性 | 本地 `data/app.db` 曾被 curl 测试写脏（1 条邀请 + admin 加入空间 1 + 1 个上传节点 + 13 条埋点），已按种子口径清理并逐项复核 | 全部匹配 |

> 待拍板的 6 件事里，1/3/4/5 按建议执行；2（Docker 引擎映像搬迁）不在本次范围；6（editor 能否删别人的文件）保持现状。

### 12.5 补充（第 4 轮）· `/spaces` 页的「加入共享空间」入口

§6.5 只做了 `/join/:code` 落地页，漏了一件事：邀请链接是**发给别人**的，
收到链接的人如果先把链接存起来、之后从自己的空间列表进站，就没有任何地方能粘贴它。
补 `JoinSpaceModal.vue`，挂到 `SpacesView` 头部动作区（`btn--ghost` + `link` 图标）。

| 项 | 做法 |
|---|---|
| 输入 | 三种形态都认：完整链接 `https://…/join/86s3gred5y`、站内路径 `/join/86s3gred5y`、纯码 `86s3gred5y`。用 `join/([A-Za-z0-9_-]+)` 提取，提取不到就把整串当码并去掉查询串与尾斜杠 |
| 两段式 | 先「查看」→ `GET /api/join/{code}` 渲染卡片（空间名 / 描述 / 邀请人 / 角色 Badge / 有效期）→ 再「加入空间」→ `POST /api/join/{code}` → `window.location.assign('/spaces/<id>')` |
| 不可加入 | `can_join=false` 时显示接口给的 `state_text`（已过期 / 已停用 / 次数用尽 / 已归档）并禁用主按钮，**不让人点出一个 422 红字** |
| 已是成员 | 主按钮变「进入空间」，点进去而不是报错 |
| 错误 | 只在弹窗内 `.field__error` 显示，不跳转、不弹 toast（`邀请链接不存在` 等） |

不做的事：不自动读系统剪贴板（浏览器要求用户手势且会弹权限提示，打断"粘一下就加入"的节奏），
也不在 `/spaces` 页之外再放入口 —— 一个页面一个入口足够，多了就成噪音。


### 12.6 补充（第 5 轮）· 空间生命周期：退出 / 转让 / 解散

§5 / §6 只解决了"怎么进"，没解决"怎么出"。用户报障的截图里，`/spaces` 卡片右上角
只有一个没有动作的「⋯」，成员退不掉、所有者删不掉，空间只能建不能销。

**规则只有两条，由"调用者是不是 owner"决定，不用另一个开关参数**：

| 调用者 | 可选动作 | 为什么 |
|---|---|---|
| 普通成员（admin / editor / viewer） | 退出空间 | 他对空间没有所有权，走了不影响别人 |
| 所有者（`space.owner_id`） | 转让所有权（自己同时退出）或 解散空间 | `space.owner_id` 是 NOT NULL 外键，**不允许出现无主空间**，所以没有"所有者直接退出"这条路 |

这一轮顺带澄清了一个容易踩的坑：`space_member.role` 也有 `owner` 这个取值，但**"是不是所有者"
只认 `space.owner_id`**，不认 `role`。`admin` 虽然握着 `MANAGE_MEMBERS`，一样只能退出。
所以卡片下发 `is_owner`（布尔）和 `role`（字符串）两个字段，前端按钮显隐只看 `is_owner`，
`can_manage` 不能拿来推断所有者身份。

#### 后端

新增 `app/services/space_ops.py`（三个函数 + 一个 `SpaceOpResult` 数据类）：

| 函数 | 关键动作 | 边界 |
|---|---|---|
| `leave_space` | 删 `space_member` 行 → `member_count - 1` | 非成员 404；所有者 409；**不删他上传的文件**（`owner_type='space'`，天然留在空间里） |
| `transfer_owner` | 目标成员 `role='owner'`、`space.owner_id` 换人、**原所有者成员行一并删除** | 非所有者 403；转给自己 / 非成员 / 演示占位成员 422 |
| `dissolve_space` | 依次清 `share_link` → `space_invite` → `file_node`（含回收站）→ 磁盘对象 → `quota_usage` → `space_member` → `space` | 非所有者 403；返回 `files / folders / freed_bytes / member_count` 供 toast 用 |

三个接口挂在 `app/api/space.py`：`POST /spaces/{id}/leave`、`POST /spaces/{id}/transfer`、`DELETE /spaces/{id}`。
契约见 `docs/06-API.md` §4.3「空间生命周期」。

三处刻意的选择：

1. **转让 = 转让 + 退出，一个接口做完**。产品口径是"转让持有权，然后自己退出"，
   拆成两个接口会让前端出现"转让成功但退出失败"的中间态（空间两个 owner 或原 owner 变 admin），
   同一个事务里做完就不会有这种脏数据。
2. **`freed_bytes` 取删除前含回收站的 `used_bytes`**。与配额口径对齐——用户看到"释放 5 MB"
   就该是他空间占用掉下去 5 MB，不能只算活文件。
3. **审计写在删除之后**。`activity_log.space_id` 没有外键约束（这是全库唯一一张故意不设外键的表），
   解散后这条记录仍然留着，动态流里能读到"某某解散了空间《设计共建》（12 个文件）"。

#### 前端

`SpacesView.vue` 卡片右上 `DropdownMenu` 按 `card.is_owner` 分流：

- 所有者 → 「转让所有权」/「解散空间」（后者 `popover__item--danger` 红字）
- 成员 → 「退出空间」（同样红字）
- 两者都走已有的 `ui.ask()` 二次确认，文案里带上后果与数字（占用多少、几个成员失去访问权）

新增 `TransferSpaceModal.vue`：进弹窗才拉成员列表，**没选人时"转让并退出"是禁用的**（不能点了才报错）。
文案明确写"你将不再是这个空间的成员"，避免用户以为转让后自己还能留着当管理员。

三个动作成功后都调 `reload()`，它做两件事：刷本页卡片 + `auth.refresh()` 刷侧栏。
只刷一半的话，退出的空间会继续挂在左边导航，点进去才发现 404。

`TransferSpaceModal` 的按钮禁用条件里必须带 `loading`：成员列表是异步拉的，
首帧 `candidates` 为空但请求还没回来，此时若只判 `!candidates.length` 会有一瞬间可点。

#### 验证

| 层面 | 手段 | 结果 |
|---|---|---|
| 服务层 + 接口 | 新增 `tests/test_space_lifecycle.py` 20 条：卡片的 `is_owner`/`role`、成员退出、重复退出 404、owner 退出 409、viewer 也能退、转让后自退 + 新 owner 可管理、转给自己 / 占位成员 / 非成员 422、非 owner 转让 403、解散清空七张表 + 磁盘对象、解散后详情 404 且侧栏同步、审计留痕、生命周期后首页计数与列表同口径 | 通过 |
| 真实浏览器 | `tests/test_responsive_cdp.py` 新增 3 条：菜单项按角色分流（owner 见两项、成员见一项）、菜单展开后不溢出卡片右边界且能收起、解散整链（建空间 → 菜单 → 确认 → 卡片消失）、转让整链（建空间 → 邀请陈舒 → 加入 → 菜单转让 → 转出方卡片消失 + 接收方 `is_owner=true`） | 19 passed |
| 全量 | `uv run pytest -q` | **321 passed** |

浏览器用例里有两个坑值得记下：

- `.popover` 用 `v-show` 时首帧读到的 `display` 还没生效，`sleep(80)` 之外还得先 `click()` 再读，
  否则断言"菜单展开"会假绿或假红。
- 转让用例必须用**两个账号的 Cookie 罐**（`lin` 建空间、`chen` 加入、再回 `lin` 操作），
  只用一个账号验证不了"转出方列表里确实没有这张卡"。

不做的事：不做"所有者把空间设为只读归档"、不做"解散前导出打包"。
前者与本轮报障无关，后者需要引入 zip 流式下载，属于新一轮需求。

### 12.7 补充（第 6 轮）· 邀请码化与分享设置可编辑

**① 邀请链接只显示「邀请码」，复制的是码本身。**
落地页仍是 `/join/{code}`，但界面上不再把整条 URL 当成可复制对象——邀请码是 10 位小写
（`abcdefghijkmnpqrstuvwxyz23456789`），后端 `invite` 查找是**精确匹配**，所以显示与复制都必须
**原样小写**（等宽 + `letter-spacing` 加重即可），**绝不做 `text-transform: uppercase`**，
否则复制出来的码贴回去查不到。后端 `data.invite.url` 字段**保留不动**——`tests/test_api_extra.py:413`
仍在断言它，删掉会连带打断那批用例。

**② 共享链接卡变成可点 + 显示提取码。**
`link.url` 是 `space.zhiyuan.dev/s/{code}`（**无 scheme**，粘到浏览器打不开），所以卡片上的文本
`<a>` 用站内路径 `href="/s/{code}"` + `target="_blank"` + `title` 说明"演示域名不可解析，点击在站内打开"，
显示文本仍是 `link.url` 原样（不 truncate、不补 scheme：卡片文本与剪贴板内容必须一致）。
需码时额外给一行 `提取码 4826` + 独立的「复制提取码」。
`access_code` **只出现在成员侧载荷**（`_link_payload`，且仅 `need_code=true` 时非空），
公开路由 `/api/share/{code}` 的响应里永远没有这个字段——这条边界由
`test_public_share_payload_never_leaks_access_code` 用字符串扫描守着。

**③「编辑分享设置」从占位层变成真 `PATCH`。**
新增 `PATCH /api/shares/{share_id}`（`RESHARE` 权限）+ `EditShareModal.vue`。
语义是**"省略即不改"**：`expires_in` 省略时保持原 `expires_at` 完全不动（已过期链接不会因为
改个标题就续期），`0` 才是"改为不限期"；`need_code=false` 顺手清空旧码；前端只把真的改过的字段发出去，
所以"什么都不改直接保存"是一次幂等的 `PATCH {}`。
「重置提取码」要做**循环到不同码**：`new_access_code()` 是 `0000–9999` 的随机数，有 **1/10000**
概率撞上旧码，撞上就等于"重置了但看起来没变"，用户会以为没生效——服务层 `_fresh_access_code()`
因此循环到与旧码不同为止。

验证：`tests/test_spaces_share.py` 11 → 18 条（新增 7 条覆盖 `access_code` 暴露、公开侧不泄露、
viewer 403、`mode`/`expires_in` 生效、`need_code=false` 清码、重置码后旧码失效、四类 422）；
全量 **351 passed + 1 条已知数据红**。

