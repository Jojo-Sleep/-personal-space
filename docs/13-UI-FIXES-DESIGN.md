# 13 · 九项交互与功能修正 · 架构设计与任务分解

> 输入：`docs/12-UI-FIXES-PRD.md`（验收口径，347 行）+ 4 条已拍板决定（Q1 打开方式 / Q2 chips 口径 / Q3 共享链接展示 / Q4 新建笔记留空 `notebook_id`）。
> 本文只回答**怎么实现、按什么顺序实现、怎么不破 321 passed 基线**。产品口径一律以 PRD 为准，不重新设计。
>
> 代码位置核对基准：`app/api/note.py`、`app/services/note.py`、`app/api/space.py`、`app/services/share.py`、`frontend/src/components/FileExplorer.vue`、`FileViewer.vue`、`views/NotesView.vue`、`tests/test_responsive_cdp.py`（均为本轮动手前快照）。

---

## 1. TL;DR

**9 条需求 = 5 个可独立验收的任务**：先做三条纯前端零风险项（R1 / R4 / R7）把用户最刺眼的「假功能」修掉，再做文件树语义 + 查看器（R5 / R3a / R3b，同一个文件、必须一次改干净），然后才动后端（R2 标签域、R8+R9 分享域）。**唯一必须修改的既有测试共 4 处**（PRD 说 1 处，实际是 4 处，见 §7.1 —— R4 改文案会连带打断两条 CDP 断言）。

### 改动规模

| 维度 | 数量 | 说明 |
|---|---|---|
| 涉及文件 | **24** | 新增 5（3 组件 + 1 测试 + 本文档），修改 19 |
| 新增接口 | **5** | `GET/POST /api/tags`、`PATCH/DELETE /api/tags/{id}`、`PATCH /api/shares/{share_id}` |
| 契约变更接口 | **4** | `GET /api/notes`、`POST /api/notes`、`PUT /api/notes/{id}`、`_link_payload`（影响 `GET /api/spaces/{id}`） |
| 新增前端组件 | **3** | `NoteCreateModal.vue`、`TagManagerModal.vue`、`EditShareModal.vue` |
| 新增样式规则 | **4 条** | `app.css` +1（R7）、三个新组件的 `<style scoped>`（不覆盖任何既有选择器） |
| 数据库变更 | **0** | 复用 `tag` / `note_tag` / `share_link`；不加表、不加列、不迁移 |
| 新增依赖 | **0** | 前后端都不引包 |
| 预计新增测试 | **约 24–27 条** | `test_notes_tag.py` 18–21 条 + `test_spaces_share.py` 5 条 + `test_rich_text.py` 1 条 |
| 必须改的既有测试 | **4 处** | `test_responsive_cdp.py`：`:635`、`:1018`（R5）、`:1589`、`:1684`（R4） |
| 基线预期 | 321 → **约 345–348 passed**，`ruff check .` 全绿 | |

---

## 2. 影响文件清单

### 2.1 后端（4 个文件，全为修改）

| 路径 | 改什么 | 需求 | 类型 |
|---|---|---|---|
| `app/services/note.py` | ① `list_notes()` 的 `tag` 改为**真标签**过滤（删掉"先匹配 notebook 名"的分支）；新增 `notebook` / `untagged` 参数 ② 新增 `counts()`（`all/untagged/tags[]/notebooks[]`）③ 新增 `get_or_create_tag()` / `rename_tag()` / `delete_tag()` / `list_tags()` / `set_note_tags()` ④ `create_note()` 收 `tags`、**`notebook_id` 不再兜底成第一个笔记本**（Q4）⑤ `save_note()` 收 `tags`（全量替换） | R2 | 修改 |
| `app/api/note.py` | ① `GET /notes` 加 `notebook` / `untagged` 参数、响应加 `counts`（保留 `counts_by_tag` / `active_default_id`）② `POST /notes` / `PUT /notes/{id}` 收 `tags`，响应回 `tags` ③ `PUT` 的"至少一个字段"守卫放行 `tags`-only ④ 新增 4 条 `/tags` 路由 | R2 | 修改 |
| `app/services/share.py` | 新增 `update()`（改 title/mode/expires_at/need_code/access_code），保留 `create()` 与 `set_status()` 不动；`view_of()` 不变 | R9 | 修改 |
| `app/api/space.py` | ① `_link_payload()` 加 `access_code`（仅 `need_code=true` 时非空）+ `space_id` / `node_id`（供前端判断"这条链接是否属于当前空间"）② 新增 `PATCH /shares/{share_id}`（RESHARE 鉴权） | R8 / R9 | 修改 |

> `app/api/share.py`（公开分享路由）**一行都不改** —— R8 的 `access_code` 只加在空间详情的 `_link_payload`，公开页保持 `_link_head()` 现状，这是防泄露的硬边界。

### 2.2 前端组件（4 改 + 3 新）

| 路径 | 改什么 | 需求 | 类型 |
|---|---|---|---|
| `frontend/src/components/FileExplorer.vue` | ① 行容器 `<button>` → `<div role="treeitem" tabindex="0">`，新增内部 `<button class="tree-row__name-btn">`，`onRowClick` / `onRowNameClick` / `onRowOpen` / `onRowKeydown` 四个处理函数 ② 右键菜单两处 `移到回收站` → `删除`，确认框标题/描述/按钮文案同步 ③ 右栏动作条加「在线编辑」主按钮，「预览」降为 `btn--ghost` ④ scoped 样式补 `.tree-row__name-btn` | R3a / R4 / R5 | 修改 |
| `frontend/src/components/FileViewer.vue` | ① 新增 prop `startEdit`（右栏「在线编辑」直接进编辑态）② Word 工具栏重排为 6 组，补撤销 / 重做 / 删除线 + 右侧常显「N 字」③ `marks` 加 `strike`，`refreshMarks()` 加 `queryCommandState('strikeThrough')` ④ 撤销栈计数器（`undoDepth` / `redoDepth`） | R3a / R3b | 修改 |
| `frontend/src/components/InvitePanel.vue` | 两处 `<code>{{ invite.url }}</code>` → 只显示 `invite.code`；`copy()` 复制码本身；按钮/标题文案统一「邀请码」；副文案「对方在「加入空间」里粘贴此码即可」 | R6 | 修改 |
| `frontend/src/components/ShareLinkCard.vue` | ① `<span class="mono truncate">` → `<a :href="'/s/'+link.code" target="_blank">`（文本仍是品牌短链，去掉 `truncate`）② 需提取码时显示 `提取码 4826` + 独立「复制提取码」③ `emit('placeholder')` → `emit('edit', link)` ④ 非本空间链接禁用「编辑设置」 | R8 / R9 | 修改 |
| `frontend/src/components/NoteCreateModal.vue` | **新建**：标题 / 正文 / 标签多选 / 现场新建标签 / `⌘+Enter` 提交 | R2 | 新增 |
| `frontend/src/components/TagManagerModal.vue` | **新建**：标签列表（含 count）/ 新建 / 改名 / 删除（附 `affected_notes` / `orphan_notes` 二次确认） | R2 | 新增 |
| `frontend/src/components/EditShareModal.vue` | **新建**：标题 / 访客权限 / 有效期 / 提取码开关 / 重置提取码 | R9 | 新增 |

### 2.3 前端视图（3 个，全为修改）

| 路径 | 改什么 | 需求 | 类型 |
|---|---|---|---|
| `frontend/src/views/SpaceView.vue` | `@click="ui.openPlaceholder('新建共享空间', …)"` → `@click="newSpaceOpen = true"`；挂 `<NewSpaceModal :open="newSpaceOpen" @close @created="onSpaceCreated">`；`onSpaceCreated` 用 `router.push('/spaces/'+id)`（不整页刷新，`/spaces` 页的 `location.assign` 不动） | R1 | 修改 |
| `frontend/src/views/NotesView.vue` | ① `chips` 改读 `data.counts`（全部 → 其他 → 各标签按 count 降序，count=0 不上 chips）② 加「＋ 标签」按钮 → `TagManagerModal` ③ `createNote()` 改为打开 `NoteCreateModal` ④ 详情面板加标签编辑器（增删即 `PUT {tags}`） | R2 | 修改 |
| `frontend/src/views/SpaceDetailView.vue` | ① `ShareLinkCard` 的 `@placeholder` → `@edit="openEditShare"` ② 挂 `<EditShareModal>`，保存后原地替换 `links` 数组里的那一条 | R7 不涉及 / R9 | 修改 |

> R7 的位置调整只靠一条 CSS（见 §2.4），`SpaceDetailView.vue` 的 `.space-links__head` 结构**不动**。

### 2.4 样式 / 前端 API 层 / 工具（4 个，全为修改）

| 路径 | 改什么 | 需求 | 类型 |
|---|---|---|---|
| `frontend/public/css/app.css` | 在 `.space-links__head` 规则**之后新增一条**：`.space-links__head .btn { margin-left: auto; }`（只加不改，不碰任何既有选择器） | R7 | 修改 |
| `frontend/src/api/notes.js` | 新增 `listTags()` / `createTag()` / `renameTag()` / `deleteTag()`；`createNote` / `saveNote` 的 JSDoc 补 `tags` | R2 | 修改 |
| `frontend/src/api/spaces.js` | 新增 `updateShare(shareId, payload)`（走 `patch()`，`http.js` 已导出，零改动） | R9 | 修改 |
| `frontend/src/utils/brand.js` | `TAG_CHIPS_FALLBACK` 从 4 项收成 `['全部']`（真值来自 `counts`）；新增导出 `RESERVED_TAGS = ['全部','其他','置顶','回收站']` 供两个弹窗做前置校验提示 | R2 | 修改 |

### 2.5 测试（3 改 + 1 新）

| 路径 | 改什么 | 需求 | 类型 |
|---|---|---|---|
| `tests/test_responsive_cdp.py` | **4 处**：`:635`、`:1018` 点击目标改为 `.tree-row__name-btn`；`:1589`、`:1684` 菜单文案 `移到回收站` → `删除`（精确改法见 §7.1） | R4 / R5 | 修改 |
| `tests/test_notes_tag.py` | **新建**：18 条标签域用例（清单见 §7.2） | R2 | 新增 |
| `tests/test_spaces_share.py` | 追加 5 条：`access_code` 载荷、公开页不泄露、`PATCH` 四类校验（清单见 §7.3） | R8 / R9 | 修改 |
| `tests/test_rich_text.py` | 追加 1 条：删除线 `sanitize → build_docx → extract` 往返（`<s>` 已在白名单，`office.py:482`；docx 侧 `run.font.strike` 双向已实现） | R3b | 修改 |

### 2.6 文档（收尾，可与其他任务分开提交）

| 路径 | 改什么 | 类型 |
|---|---|---|
| `docs/13-UI-FIXES-DESIGN.md` | 本文档 | 新增 |
| `docs/06-API.md` | §4.2 补 `/api/tags` 四接口、`GET /api/notes` 参数与 `counts`；§4.3 补 `PATCH /api/shares/{id}`；§4.4 补一句"公开路由永不回 `access_code`" | 修改 |

---

## 3. 接口契约（可直接抄）

统一信封 `{code, data, message}`；错误码沿用既有约定（401 `UNAUTHORIZED` / 403 `FORBIDDEN` / 404 `NOT_FOUND` / 409 `CONFLICT` / 422 `VALIDATION_ERROR`）。
**所有示例都用种子真实数据**：空间 `设计共建`（id=1）、标签 `会议`（id=5，14 篇）、链接 `design-a7f3`（id=1，`need_code=true`，`access_code=4826`）。

### 3.1 `GET /api/tags`

| 项 | 内容 |
|---|---|
| 鉴权 | 登录（`api_user`） |
| 参数 | 无 |
| `data` | `{items:[{id,name,count}], total}`，按 `count` 降序、同 count 按 `name` 升序 |
| 错误 | 401 |

```json
{ "code": "OK", "data": {
  "items": [
    { "id": 1, "name": "工作", "count": 44 },
    { "id": 3, "name": "生活", "count": 29 },
    { "id": 2, "name": "读书", "count": 28 },
    { "id": 5, "name": "会议", "count": 14 },
    { "id": 4, "name": "设计", "count": 11 },
    { "id": 6, "name": "灵感", "count": 5 }
  ],
  "total": 6
}, "message": "" }
```

> `count` 口径：该用户**未删除**笔记里带此标签的条数。`生活` 是 29（24 篇生活笔记本 + 5 篇读书笔记，见 `seed.py` 的 `_seed_notes()` 里 `note_tag` 分配段 `:914-924`），不是 24。

### 3.2 `POST /api/tags`（幂等）

| 项 | 内容 |
|---|---|
| 请求 | `{"name": "复盘"}` |
| `data` | `{tag:{id,name,count}, created: bool}` |
| 规则 | 名字规范化：`strip()` → 去掉开头所有 `#` → 再 `strip()`；长度 1–32（`Tag.name` 为 `String(32)`） |
| 幂等 | 已存在（`lower(name)` 相等）→ **200 + `created:false` + 返回既有标签**（不报 409，前端可直接选中） |
| 错误 | 422：空名 / 超 32 字 / 保留名（`全部` `其他` `置顶` `回收站`，文案「这是系统保留的名称」）；401 |

```json
// 请求  { "name": "#复盘" }
{ "code": "OK", "data": {
  "tag": { "id": 7, "name": "复盘", "count": 0 },
  "created": true
}, "message": "" }
```

```json
// 请求  { "name": "会议" }  → 幂等命中
{ "code": "OK", "data": {
  "tag": { "id": 5, "name": "会议", "count": 14 },
  "created": false
}, "message": "" }
```

### 3.3 `PATCH /api/tags/{id}`（改名）

| 项 | 内容 |
|---|---|
| 请求 | `{"name": "例会"}` |
| `data` | `{tag:{id,name,count}, renamed: bool}` |
| 语义 | 只 `UPDATE tag.name`；`note_tag` 引用不变 → 引用它的 14 篇笔记自动跟着改名（一条 UPDATE） |
| 查重 | 应用层 `func.lower(Tag.name) == lower(new_name)` 且 `Tag.id != id`；**大小写不同也算重名**（SQLite 的 `uq_tag_user_name` 是大小写敏感的，靠应用层兜住 `Work`/`work`） |
| 幂等 | 新名与本名 `lower()` 相等 → 200 + `renamed:false`（允许只改大小写） |
| 错误 | 404（不存在或不属于我，不泄露存在性）；409 `CONFLICT`「已有同名标签「例会」」；422（空/超长/保留名）；401 |

```json
{ "code": "OK", "data": {
  "tag": { "id": 5, "name": "例会", "count": 14 },
  "renamed": true
}, "message": "" }
```

### 3.4 `DELETE /api/tags/{id}`

| 项 | 内容 |
|---|---|
| 请求 | 无体 |
| 行为 | 删 `note_tag` 里该标签的全部关联 → 删 `tag` 行；**笔记一律不删** |
| `data` | `{ok, tag:{id,name}, affected_notes, orphan_notes}` |
| `affected_notes` | 带过这个标签的笔记数（会被改写标签集合） |
| `orphan_notes` | 其中**删完就没有任何标签**的笔记数（= 真正落到「其他」的） |
| 错误 | 404；401 |

```json
// 删除「设计」（11 篇，它们都还带「工作」，所以没有一篇变成无标签）
{ "code": "OK", "data": {
  "ok": true,
  "tag": { "id": 4, "name": "设计" },
  "affected_notes": 11,
  "orphan_notes": 0
}, "message": "" }
```

> ⚠️ **这是一处对 PRD 的必要修正**（见 §10 U1）：PRD R2-④ 的「11 篇笔记会变成「其他」」与种子数据不符 —— 这 11 篇都还带 `工作` 标签，删掉 `设计` 后仍归在 `工作` 下，不会落到「其他」。因此接口给**两个数**，前端按 `orphan_notes` 分支文案：`orphan_notes>0` → 「N 篇笔记会变成「其他」，笔记本身不会删除」；`orphan_notes==0` → 「这 11 篇笔记会移除该标签，仍保留其他标签；笔记本身不会删除」。

### 3.5 `GET /api/notes`（改：新增参数 + 新增 `counts` 字段）

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `tag` | string | `""` | **改为真标签过滤**（`Tag.name` 精确匹配；`全部`/`all` = 不过滤） |
| `untagged` | 0 \| 1 | `0` | 1 = 只看无标签笔记（「其他」视图） |
| `notebook` | string | `""` | 按**笔记本名**过滤（原 `?tag=工作` 的 notebook 分支搬到这里，供后续二级筛选/统计卡复用） |
| `q` | string | `""` | 关键词（不变） |
| `page` | int | `1` | 页号（不变） |
| `per_page` | int | **30** | **默认值不变**，`test_api_contract.py:165` 依赖它 |

响应新增（既有字段**一个都不删**）：

```json
{ "code": "OK", "data": {
  "items": [
    { "id": 1, "title": "周会纪要 · 10月16日", "excerpt": "…", "updated_at": "2026-10-16T19:20:00",
      "time_text": "2 天前", "tags": ["工作", "会议"], "words": 328 }
  ],
  "counts_by_tag": { "全部": 96, "工作": 44, "读书": 28, "生活": 24 },
  "counts": {
    "all": 96,
    "untagged": 0,
    "tags": [
      { "name": "工作", "count": 44 }, { "name": "生活", "count": 29 },
      { "name": "读书", "count": 28 }, { "name": "会议", "count": 14 },
      { "name": "设计", "count": 11 }, { "name": "灵感", "count": 5 }
    ],
    "notebooks": [
      { "name": "工作", "count": 44 }, { "name": "读书", "count": 28 }, { "name": "生活", "count": 24 }
    ]
  },
  "tag": "会议", "q": "", "page": 1, "untagged": 0,
  "active_default_id": 1
}, "message": "" }
```

**三条冻结语义（不许改）**

| 字段 | 冻结值 | 断言位置 |
|---|---|---|
| `counts_by_tag` | 仍是**笔记本**计数 `{全部:96,工作:44,读书:28,生活:24}` | `tests/test_api_contract.py:163` |
| `active_default_id` | 无 `?note=` 时仍回主角笔记 `1` | `tests/test_api_contract.py:164` |
| 第一页条数 | 默认 `per_page=30` → `len(items)==30` | `tests/test_api_contract.py:165` |

```json
// GET /api/notes?tag=会议  → 14 条（≤30，全在第一页）
{ "code": "OK", "data": { "items": [ /* 14 张卡，每张 tags 都含 "会议" */ ],
  "tag": "会议", "page": 1, "counts": { "all": 96, "untagged": 0, "…": "同上" } }, "message": "" }
```

```json
// GET /api/notes?tag=生活  → 29 条（行为变化：以前按笔记本只回 24）
{ "code": "OK", "data": { "tag": "生活", "page": 1, "items": [ /* 29 张卡 */ ] }, "message": "" }
```

### 3.6 `POST /api/notes`（改：收 `tags`，`notebook_id` 可空）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `title` | string | ❌ | 空则「无标题笔记」（不变） |
| `content_md` | string | ❌ | 正文，默认 `""` |
| `notebook_id` | int \| null | ❌ | **Q4：不再兜底第一个笔记本**，缺省 = `null` |
| `tags` | string[] | ❌ | 标签**名**（不是 id）；逐个 `get_or_create` 后批量插 `note_tag` |

响应（`tags` 为新增字段，`id`/`title` 不变）：

```json
// 请求 {"title":"评审复盘","content_md":"## 结论\n…","tags":["会议","复盘"]}
{ "code": "OK", "data": {
  "id": 97, "title": "评审复盘", "tags": ["会议", "复盘"], "notebook_id": null
}, "message": "" }
```

错误：422（`tags` 里有空名 / 超 32 字 / 保留名）；401。

### 3.7 `PUT /api/notes/{id}`（改：`tags` 全量替换）

| 字段 | 类型 | 说明 |
|---|---|---|
| `title` | string | 省略 = 不动（不变） |
| `content_md` | string | 省略 = 不动（不变） |
| `tags` | string[] | **全量替换**：省略 = 不动标签；`[]` = 清空（该篇落到「其他」）；`["会议","灵感"]` = 恰好这两个 |

守卫调整：原来「`title` 与 `content_md` 都没有 → 422」改为「三者都没有 → 422」（`tests/test_notes.py:59-66` 传 `{}` 仍 422，断言不变）。

响应新增 `tags` 字段（`saved_at/word_count/excerpt/title/meta_line/html` 全保留）：

```json
// 请求 {"tags":["灵感"]}
{ "code": "OK", "data": {
  "saved_at": "2026-10-18T17:00:00", "word_count": 328, "excerpt": "…",
  "title": "周会纪要 · 10月16日", "meta_line": "2026-10-16 19:20 · 更新于 2 天前 · 328 字 · #灵感",
  "html": "<h1>…</h1>", "tags": ["灵感"]
}, "message": "" }
```

### 3.8 `_link_payload`（改：加 `access_code` + `space_id` / `node_id`）

`GET /api/spaces/{id}` 的 `data.links[i]` 新增 3 个字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `access_code` | string \| null | **仅 `need_code=true` 时非空**；`need_code=false` 恒 `null` |
| `space_id` | int \| null | 链接归属空间；前端据此判断「这条链接是否属于当前空间」（演示数据里 `hw-3k9d` 属于空间 2，却挂空间 1 的列表） |
| `node_id` | int \| null | 同上（单文件链接） |

```json
{ "code": "OK", "data": { "links": [
  { "id": 1, "code": "design-a7f3", "title": "设计共建 · 只读分享",
    "url": "space.zhiyuan.dev/s/design-a7f3", "mode": "preview", "mode_text": "仅预览不可下载",
    "mode_upload": false, "need_code": true, "access_code": "4826",
    "space_id": 1, "node_id": null,
    "expires_at": "2026-10-25T17:00:00", "expiry_text": "7 天后过期",
    "status": "active", "status_text": "生效中", "status_tone": "moss" },
  { "id": 2, "code": "hw-3k9d", "title": "作业投递箱",
    "url": "space.zhiyuan.dev/s/hw-3k9d", "mode": "upload", "mode_text": "对方仅可上传，看不到其他文件",
    "mode_upload": true, "need_code": false, "access_code": null,
    "space_id": 2, "node_id": null,
    "expires_at": null, "expiry_text": "不限期",
    "status": "active", "status_text": "生效中", "status_tone": "moss" }
] }, "message": "" }
```

> 🚫 **公开路由 `app/api/share.py` 一律不回传 `access_code`**：`_link_head()` 维持现状（只有 `title/code/mode/mode_text/need_code/status/status_text/expiry_text`）。这是 R8 的安全边界，`tests/test_spaces_share.py:117-158` 那条 gate 用例必须继续成立，并新增一条「`"4826" not in response.text`」的正向证明。

### 3.9 `PATCH /api/shares/{share_id}`（新）

| 项 | 内容 |
|---|---|
| 鉴权 | `permsvc.RESHARE`（`link.space_id` → `require_space`；`link.node_id` → `require_node`），与 `POST /shares/{id}/status` 完全同源 |

| 字段 | 类型 | 校验 | 说明 |
|---|---|---|---|
| `title` | string | 去空白后 1–120 字 | 省略 = 不改 |
| `mode` | string | ∈ `preview` / `download` / `upload` | 省略 = 不改 |
| `expires_in` | int | ∈ `0` / `1` / `7` / `30` | **省略 = 保持原 `expires_at` 不动**（已过期链接不会自动复活）；`0` → `expires_at=null`（不限期）；`n` → `now + n 天` |
| `need_code` | bool | — | 省略 = 不改；`false` → `access_code=null`（旧码立即失效）；`true` 且原本无码 → 自动生成 |
| `regenerate_code` | bool | 仅 `need_code=true` 时有意义 | `true` → 换一个 4 位新码（旧码失效） |

`data`：`{share: {…与 `_link_payload` 同构的全字段（含 `access_code`）…}}` —— 前端拿到直接替换卡片，不必再拉一次详情。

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

| 错误 | 场景 | 文案 |
|---|---|---|
| 404 | 链接不存在 / 非该空间成员（不泄露存在性） | 「链接不存在」/「空间不存在」 |
| 403 | 成员但无 `RESHARE`（如 `viewer` 李潇，掩码 3） | 「没有创建分享链接权限」 |
| 422 | `mode` 非法 / `expires_in` 不在 4 个值里 / `title` 空或 >120 | 「权限取值不合法」/「有效期取值不合法」/「标题需 1–120 个字符」 |
| 401 | 未登录 | — |

> `permsvc` 的掩码事实（`app/models/space.py:39-53`）：`VIEW=1 … RESHARE=128`；`viewer=3`（无 RESHARE）、`editor=159`（**有** RESHARE）、`admin=191`、`owner=255`。所以 403 用例必须用 **李潇（viewer）**，不能用陈舒（editor）。

---

## 4. 数据流与调用链

### 4.1 时序图 ①：新建笔记（带标签，含现场新建）

```mermaid
sequenceDiagram
    autonumber
    actor U as 用户
    participant NV as NotesView.vue
    participant M as NoteCreateModal.vue
    participant A as api/notes.js
    participant R as api/note.py
    participant S as services/note.py
    participant DB as SQLite

    U->>NV: 点「新建笔记」
    NV->>M: :open="true" :tags="tagOptions"
    U->>M: 标题「评审复盘」+ 标签框输入「复盘」回车
    M->>A: createTag({name:"复盘"})
    A->>R: POST /api/tags
    R->>S: get_or_create_tag(db, uid, "复盘")
    S->>DB: SELECT id FROM tag WHERE user_id=? AND lower(name)='复盘'
    DB-->>S: 空
    S->>DB: INSERT INTO tag(user_id,name) VALUES(?, '复盘')
    S-->>R: (tag(id=7), created=True)
    R-->>A: {tag:{id:7,name:"复盘",count:0}, created:true}
    A-->>M: 把「复盘」加入已选项
    U->>M: 点「创建」
    M->>A: createNote({title, content_md, tags:["会议","复盘"]})
    A->>R: POST /api/notes
    R->>S: create_note(..., notebook_id=None, tags=["会议","复盘"])
    S->>DB: INSERT INTO note(notebook_id=NULL)
    S->>DB: INSERT INTO note_tag x2（会议、复盘 get_or_create 后）
    S-->>R: note(id=97)
    R-->>A: {id:97, title:"评审复盘", tags:[…], notebook_id:null}
    M-->>NV: emit('created', {id:97})
    NV->>NV: router.replace({query:{...route.query, note:"97"}})
    NV->>A: listNotes() + noteDetail(97)（复用 syncFromRoute）
    A->>R: GET /api/notes
    R-->>NV: counts{all:97, untagged:0, tags:[…,{复盘,1}]} → chips 立即多一项
```

### 4.2 时序图 ②：标签改名

```mermaid
sequenceDiagram
    autonumber
    actor U as 用户
    participant T as TagManagerModal.vue
    participant NV as NotesView.vue
    participant A as api/notes.js
    participant R as api/note.py
    participant S as services/note.py
    participant DB as SQLite

    U->>NV: 点「＋ 标签」
    NV->>A: listTags()
    A->>R: GET /api/tags
    R-->>NV: items=[{id:5,name:"会议",count:14}, …]
    NV->>T: :open="true" :tags="items"
    U->>T: 把「会议」改成「例会」→ 保存
    T->>A: renameTag(5, {name:"例会"})
    A->>R: PATCH /api/tags/5
    R->>S: rename_tag(db, uid, 5, "例会")
    S->>DB: SELECT id FROM tag WHERE user_id=? AND id<>5 AND lower(name)='例会'
    DB-->>S: 空（无冲突）
    S->>DB: UPDATE tag SET name='例会' WHERE id=5
    Note over S,DB: note_tag 一行都没动 → 引用它的 14 篇自动改名
    S-->>R: (tag, count=14)
    R-->>A: {tag:{id:5,name:"例会",count:14}, renamed:true}
    A-->>T: ok
    T-->>NV: emit('changed')
    NV->>A: listNotes()（或仅按当前 tag 重取）
    A->>R: GET /api/notes
    R-->>NV: items[].tags 已含「例会」；counts.tags 里「会议」变「例会」
```

冲突分支（同图内的 `409`）：`lower(new_name)` 命中另一行 → `ConflictError("已有同名标签「例会」", 409)` → 弹窗内红字提示，**不做自动合并**（PRD §6.5）。

### 4.3 ER 关系：`user → tag → note_tag → note`

```mermaid
erDiagram
    USER ||--o{ NOTE : "note.user_id"
    USER ||--o{ TAG : "tag.user_id（每用户独立命名空间）"
    USER ||--o{ NOTEBOOK : "notebook.user_id"
    NOTEBOOK ||--o{ NOTE : "note.notebook_id 可空（Q4 起新建不再自动填）"
    NOTE ||--o{ NOTE_TAG : "note_tag.note_id（复合主键）"
    TAG ||--o{ NOTE_TAG : "note_tag.tag_id（复合主键）"

    TAG {
        int id PK
        int user_id FK
        string name "String(32)"
    }
    NOTE_TAG {
        int note_id PK,FK
        int tag_id PK,FK
    }
    NOTE {
        int id PK
        int user_id FK
        int notebook_id FK "nullable"
        string title
        text content_md
        datetime deleted_at "non-null = 在回收站"
    }
```

**两条必须记住的约束**

1. **唯一约束 `uq_tag_user_name` 是 `(user_id, name)`，且 SQLite 默认大小写敏感** → 应用层一律用 `func.lower()` 查重，DB 约束只当兜底（见 §8 风险 4）。
2. **「其他」不落表**：它是 `NOT EXISTS (SELECT 1 FROM note_tag WHERE note_id = note.id)` 这条 SQL 的名字。`tag` 表永远只有用户真建的 6 行（种子），`counts.untagged` 与 `?untagged=1` 都从这条判断派生。所以删除某篇最后一个标签 → 自动回到「其他」，不需要写任何行。

---

## 5. 前端组件设计

### 5.1 `NoteCreateModal.vue`（新）

| 项 | 内容 |
|---|---|
| **props** | `open: Boolean`（必填）、`tags: Array<{id,name,count}>`（可选项来源，默认 `[]`）、`busy: Boolean`（父层防重复提交，默认 `false`） |
| **emits** | `close`（取消/遮罩/Esc）、`created({id, title, tags})`（成功，父层负责跳转）、`tags-changed`（现场新建了标签，父层重拉 `GET /api/tags`） |
| **内部 state** | `title`（`ref('')`）、`content`（`ref('')`）、`selected`（`ref([])`，元素是**标签名**）、`draftTag`（`ref('')`，现场新建输入框）、`saving`（`ref(false)`）、`error`（`ref('')`）、`titleInput`（`ref(null)`，`open` 变 true 后 `nextTick` 聚焦） |
| **校验** | 标题去空白后 > 100 字 → `error='标题最多 100 个字符'`（`Note.title` 是 `String(200)`，前端留一半余量，与后端不冲突）；标签名走 §3.2 同一套规范化（前端先剥 `#`、再判保留名与 32 字上限，命中就只提示不发请求） |
| **现场新建** | `draftTag` 上 `@keydown.enter.prevent="addDraftTag"` → `createTag()` → `created=false` 时 `toast.push({message:'已有同名标签，已为你选中'})`，两种情况都把名字塞进 `selected` 并 `emit('tags-changed')` |
| **提交** | 按钮 + `⌘/Ctrl+Enter`；`POST /api/notes {title, content_md, tags:selected}`；成功后 `emit('created')` + `emit('close')` |
| **复用** | `Modal.vue`（`okLabel="创建"`）、`Chip.vue`（已选标签的删除态用 `.chip` + 内部 `×`） |

### 5.2 `TagManagerModal.vue`（新）

| 项 | 内容 |
|---|---|
| **props** | `open: Boolean`、`tags: Array<{id,name,count}>` |
| **emits** | `close`、`changed`（父层重拉 `/api/notes` + `/api/tags`） |
| **内部 state** | `draft`（`ref('')`，新建输入）、`renamingId`（`ref(null)`）、`renameDraft`（`ref('')`）、`confirming`（`ref(null)`，待删除的 `{tag, affected_notes, orphan_notes}`）、`busy`、`error` |
| **交互** | 列表每行：`名称 · N 篇` + 「改名」「删除」两个图标按钮；顶部一行输入 + 「新建」 |
| **删除二次确认** | 先 `DELETE`? **不行** —— `affected_notes/orphan_notes` 只有删完才知道。改用两步：① 点「删除」→ 弹 `ui.ask({title:'删除标签「设计」？', desc:'删除后无法撤销', okLabel:'继续'})` ② 确认后调 `DELETE`，若响应 `orphan_notes>0` 再 `ui.ask` 一次？<br>**最终方案（更简单）**：`DELETE` 前先用 `tags` prop 里的 `count` 做第一层提示（「该标签下有 11 篇笔记」），`DELETE` 返回后在 toast 里给出精确结果：「已删除「设计」，11 篇笔记仍保留其他标签」/「已删除「设计」，3 篇笔记已归入「其他」」。**理由**：不为了让文案更精确而在前端维护一份"哪些笔记只有这一个标签"的影子数据（那份数据只有后端有）。 |
| **禁用** | 保留名不可创建（前端先拦）；`name` 与现有标签 `lower()` 相同 → 直接提示「已有同名标签，已为你选中」并高亮那一行 |

### 5.3 `EditShareModal.vue`（新）

| 项 | 内容 |
|---|---|
| **props** | `open: Boolean`、`link: Object \| null`（`/api/spaces/{id}` 的 `links[i]`）、`spaceId: Number` |
| **emits** | `close`、`saved({share})`（父层用返回对象原地替换 `links` 的那一条） |
| **内部 state** | `title`、`mode`、`expiry`（`'keep' \| 0 \| 1 \| 7 \| 30`）、`needCode`、`regenerate`（`ref(false)`，点「重置提取码」置 true 并展示新码预览位）、`saving`、`error` |
| **回填** | `title=link.title`；`mode=link.mode`；`expiry='keep'`（默认不动有效期，避免打开就改）；`needCode=link.need_code`；`regenerate=false` |
| **有效期下拉** | `[{value:'keep',label:'保持当前（'+link.expiry_text+'）'}, {value:0,label:'永久'}, {value:1,label:'1 天'}, {value:7,label:'7 天'}, {value:30,label:'30 天'}]` —— `keep` 只在不改动时出现，避免"打开弹窗顺手把已过期链接续期" |
| **提交体** | 只发**用户真的改过**的字段（`title` / `mode` / `need_code` 与回填值比较；`expiry!=='keep'` 才发 `expires_in`；`regenerate` 才发 `regenerate_code`）。这样「什么都不改直接保存」= 一次幂等的 PATCH，不会误把码重置 |
| **只读态** | `link.space_id && link.space_id !== spaceId` → 弹窗内灰掉并提示「这条链接属于其他空间（演示数据），只能查看」；入口本身由 `card.can_reshare` 控制显隐（沿用 R9-⑦） |

### 5.4 `FileExplorer.vue` 行结构改造（R5 的核心）

#### 改前（现 `:1032-1058`）

```html
<button v-for="row in rows" :key="row.id" type="button" class="tree-row"
        :class="{ 'tree-row--active': …, 'tree-row--dir': row.is_dir }"
        :style="{ paddingLeft: … }"
        @click="onRowClick(row)"
        @contextmenu.prevent.stop="openMenu($event, row)">
  <span v-if="row.is_dir" class="tree-row__chevron" @click.stop="toggleDir(row)">…</span>
  <span v-else class="tree-row__spacer"></span>
  <Icon class="tree-row__icon" :name="iconOf(row)" :size="13" />
  <span class="tree-row__name truncate">{{ row.name }}</span>
</button>
```

#### 改后

```html
<div v-for="row in rows" :key="row.id"
     class="tree-row"
     :class="{ 'tree-row--active': selected && selected.id === row.id, 'tree-row--dir': row.is_dir }"
     :style="{ paddingLeft: `${6 + row.depth * 12}px` }"
     role="treeitem" tabindex="0"
     :aria-selected="Boolean(selected && selected.id === row.id)"
     :aria-expanded="row.is_dir ? expanded.has(keyOf(row.id)) : undefined"
     @click="onRowClick(row)"
     @dblclick="onRowOpen(row)"
     @keydown="onRowKeydown($event, row)"
     @contextmenu.prevent.stop="openMenu($event, row)">
  <span v-if="row.is_dir" class="tree-row__chevron"
        :title="expanded.has(keyOf(row.id)) ? '收起' : '展开'"
        @click.stop="toggleDir(row)">…</span>
  <span v-else class="tree-row__spacer"></span>
  <Icon class="tree-row__icon" :name="iconOf(row)" :size="13" />
  <button type="button" class="tree-row__name-btn" @click.stop="onRowNameClick(row)">
    <span class="tree-row__name truncate">{{ row.name }}</span>
  </button>
</div>
```

#### 为什么不能嵌套 `<button>`

HTML 的内容模型规定 `<button>` 的子内容必须是 phrasing content 且**不得包含任何 interactive content**（`<button>` 自己就是 interactive content）。`<button><button>…</button></button>` 是**非法 HTML**：解析器会提前闭合外层标签，Vue 的运行时模板能挂上但 SSR / 静态解析会错位；无障碍上两层可聚焦元素让 Tab 走两遍、屏幕阅读器读不出"这一行是什么"；并且一个控件里出现两个点击意图，`event.target` 的判断会变成猜谜。因此行容器降级为 `role="treeitem"` 的 `<div>`（可聚焦、可选中），"名字即打开按钮"用内部唯一的 `<button>` 承担。

> **`<span class="tree-row__name">` 必须原样保留在 button 里面**：`tests/test_responsive_cdp.py:659 / 913 / 1038 / 1428 / 1482 / 1499 / 1554 / 1558` 一共 8 处按这个类名取文本（`_row_exists_js`、`_right_click_row_js`、`clickedTitle` 对比）。换类名会静默打断这些断言，**只允许在外层包一层 `.tree-row__name-btn`**。

#### 四个事件处理函数（语义分工）

| 处理 | 触发 | 目录行 | 文件行 |
|---|---|---|---|
| `onRowClick(row)` | 单击行的非名称区域 | **只选中**（右栏出文件夹卡，不展开） | 选中 + 刷新右栏预览（`selectFile`，**不开窗**） |
| `onRowNameClick(row)` | 单击 `.tree-row__name-btn` | 选中 + `toggleDir`（展开/收起） | 选中 + 预览 + `openViewer()` |
| `onRowOpen(row)` | 双击行任意处 | 选中 + **确保展开**（`ensureExpanded`，幂等） | 选中 + 预览 + `openViewer()` |
| `onRowKeydown(e, row)` | 行获得焦点后按键 | `Enter` → `onRowOpen`；`空格` → 只选中并 `preventDefault` | 同左 |
| `clearSelection()` | 点树区空白（已有 `@click.self`）/ 点右栏空白（新增 `@click.self`）/ `Esc` | — | — |

**为什么双击用 `ensureExpanded` 而不是 `toggle`**：双击必然先派发两次 `click`。若两者都是 `toggle`，双击文件夹名 = 展开→收起→再展开，视觉上闪两下；而「确保展开」是幂等的：`click1` 展开、`click2` 收起、`dblclick` 再展开 → 终态正确且不依赖定时器（比 180ms 双击判定简单得多，也不会让单击变慢）。

**键盘绑定**：`tabindex="0"` 让每行可 Tab 聚焦（`app.css:77` 的 `*:focus-visible` 已有 2px `--color-focus` 描边，零新样式）；`Esc` 挂在 `.explorer__scroll` 容器上（`@keydown.esc`），并二次判断 `if (viewerOpen.value) return` —— 避免用户在查看窗口里按 Esc 关窗时顺手把选中也清掉。

**移动端（390）**：触摸只产生 `click`，等价于「点行 = 选中」，符合 PRD 的边界约定；不额外加 `touchstart`。

#### 新增 scoped 样式（只加，不改 `app.css`）

```css
/* 名称按钮：视觉上就是文字，但语义上是"打开"热区 */
.tree-row__name-btn {
  min-width: 0;
  padding: 0;
  border: 0;
  background: none;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}
.tree-row__name-btn:hover .tree-row__name { text-decoration: underline; text-underline-offset: 2px; }
```

`.tree-row` 现有样式（`FileExplorer.vue:1306` 起）已经写了 `width:100% / border:0 / background:none / text-align:left / font-size / cursor:pointer / color:inherit`，**`<button>` → `<div>` 不会掉任何默认样式**，无需补 `appearance` 重置。

---

## 6. 任务列表（有序 · 带依赖 · 可独立验收）

> 硬约束：**同文件不并发**。`FileExplorer.vue` 只在 T01、T02 出现（串行）；`tests/test_responsive_cdp.py` 也只在 T01、T02 出现（串行）；`app/api/space.py` 只在 T05。

| ID | 标题 | 涉及文件 | 前置依赖 | 优先级 | 验收方式 |
|---|---|---|---|---|---|
| **T01** | **零风险前端快修（R1 + R4 + R7）** | `views/SpaceView.vue`、`components/FileExplorer.vue`（仅菜单/确认文案 3 处）、`public/css/app.css`（+1 条规则）、`tests/test_responsive_cdp.py`（`:1589`、`:1684` 两处文案） | — | P0 | `cd frontend && npm run build` → `uv run pytest -q`（**321 passed 不变**）；手测：首页点「新建共享空间」出真弹窗，创建后落在 `/spaces/{id}`；右键文件/文件夹看到「删除」；共享链接 tab 标题靠左按钮靠右 |
| **T02** | **文件树语义 + 查看器（R5 + R3a + R3b）** | `components/FileExplorer.vue`（行结构 / 四个 handler / 右栏「在线编辑」）、`components/FileViewer.vue`（`startEdit` prop / 工具栏 6 组 / 删除线 / 字数）、`tests/test_responsive_cdp.py`（`:635`、`:1018` 两处点击目标） | T01（同文件 `FileExplorer.vue`） | P0 | `npm run build` → `uv run pytest -q`；重点跑 `uv run pytest -q tests/test_responsive_cdp.py -k "explorer or folder_selection or drive"`；手测：点行只选中、点文件名才打开、双击行打开、Esc/空白取消选中；选中 `.txt` 右栏有「在线编辑」且点开即「编辑中」；Word 工具栏最左是撤销/重做、有删除线、右侧有「N 字」 |
| **T03** | **后端标签域（R2 后端）** | `app/services/note.py`、`app/api/note.py`、`tests/test_notes_tag.py`（新增） | — | P0 | `uv run ruff check . && uv run pytest -q`（基线不变 + 新增 18 条）；`uv run pytest -q tests/test_notes_tag.py`；`uv run pytest -q tests/test_api_contract.py tests/test_notes.py`（冻结字段必须原样通过） |
| **T04** | **备忘录标签 UI（R2 前端）** | `views/NotesView.vue`、`components/NoteCreateModal.vue`（新）、`components/TagManagerModal.vue`（新）、`api/notes.js`、`utils/brand.js` | **T03**（要真接口才联得起来） | P0 | `npm run build` → `uv run pytest -q`；手测：chips 显示 `全部96 / 工作44 / 生活29 / 读书28 / 会议14 / 设计11 / 灵感5`（「其他」不出现）；点「生活」列表正好 29 条；新建笔记弹窗里现场建标签→创建后带该标签；标签管理改名「会议」→「例会」14 篇立即变 |
| **T05** | **分享域全栈（R8 + R9）** | `app/services/share.py`、`app/api/space.py`、`components/ShareLinkCard.vue`、`components/EditShareModal.vue`（新）、`views/SpaceDetailView.vue`、`api/spaces.js`、`tests/test_spaces_share.py` | — （可与 T02/T03/T04 并行，文件零重叠） | P0 | `uv run ruff check . && uv run pytest -q`；`uv run pytest -q tests/test_spaces_share.py`；手测：`design-a7f3` 卡显示 `提取码 4826`、链接可点且在新标签打开站内 `/s/design-a7f3`、刷新后码仍在；`hw-3k9d` 无码区；点「编辑设置」出真弹窗，改权限/期限/码后卡片即时变 |

### 6.1 并行 / 串行矩阵

| 组合 | 结论 | 原因 |
|---|---|---|
| T01 ∥ T03 | ✅ 可并行 | 文件零重叠（T01 只碰前端 + CDP 测试，T03 只碰 `app/*` + 新测试文件） |
| T01 ∥ T05 | ✅ 可并行 | 后端文件不同（T05 碰 `api/space.py`），前端文件不同（T01 是 `SpaceView.vue` / `app.css`） |
| T02 ⟵ T01 | ❌ **必须串行** | 同一个 `FileExplorer.vue`（T01 改菜单文案、T02 改行结构）+ 同一个 `test_responsive_cdp.py` |
| T04 ⟵ T03 | ❌ **必须串行** | 前端要对着真接口调（`counts` / `tags` 字段），且 `test_notes_tag.py` 的断言是 T04 的行为契约 |
| T02 ∥ T03 ∥ T05 | ✅ 可并行 | 三组文件完全不重叠 |
| 任两任务 | ⚠️ `npm run build` 与 `uv run pytest -q` **不能并行** | `frontend/dist` 只有一份，两个 build 交错会产出一份混着未完成改动的前端产物，让 CDP 用例假红/假绿 |

### 6.2 建议的 wave 划分

```
Wave 1（可两路并行）：T01（前端快修）      T03（后端标签域）
Wave 2（可三路并行）：T02（树+查看器）      T04（备忘录 UI，依赖 T03）      T05（分享域）
Wave 3（收尾，单次提交）：docs/06-API.md 补文档 + 全量 `uv run pytest -q` + `ruff check .`
```

---

### 6.3 任务依赖图

```mermaid
graph LR
    T01["T01 零风险前端快修<br/>R1 + R4 + R7<br/>4 文件（含 2 处 CDP 文案）"]
    T02["T02 文件树 + 查看器<br/>R5 + R3a + R3b<br/>3 文件（含 2 处 CDP 点击）"]
    T03["T03 后端标签域<br/>R2 后端 + 18~21 条新测试<br/>3 文件"]
    T04["T04 备忘录标签 UI<br/>R2 前端<br/>5 文件"]
    T05["T05 分享域全栈<br/>R8 + R9<br/>7 文件"]

    T01 -->|同文件 FileExplorer.vue<br/>+ 同测试文件| T02
    T03 -->|依赖真接口与 counts 字段| T04
    T01 -.->|可并行| T03
    T03 -.->|可并行| T05
    T02 -.->|可并行| T05
    T04 -.->|可并行| T05
```

读法：**实线箭头 = 硬依赖（必须串行，同文件或需真接口）；虚线 = 可并行（文件零重叠）**。
关键路径 = `T01 → T02`（一个文件、一处测试文件被两个任务先后改），最短的并行路径 = `T01/T03/T05` 三路同时开工。

---

## 7. 回归与测试策略

### 7.1 必须修改的既有测试（**4 处，不是 1 处**）

> PRD §7 只识别出 R5 的 1 处（`:631-639`）。实测另有 1 处 R5（`:1014-1022`）与 **2 处 R4**（`:1589`、`:1684`）—— R4 把菜单项从「移到回收站」改成「删除」后，这两条 CDP 断言会直接挂。

#### ① `tests/test_responsive_cdp.py:631-639`（R5，`_expand_and_preview`）

改前：

```python
    opened = await cdp.evaluate(
        """(() => {
             const dir = document.querySelector('.tree-row--dir');
             if (!dir) return false;
             dir.click();
             return true;
           })()"""
    )
```

改后：

```python
    opened = await cdp.evaluate(
        """(() => {
             const dir = document.querySelector('.tree-row--dir');
             if (!dir) return false;
             const nameBtn = dir.querySelector('.tree-row__name-btn');
             if (!nameBtn) return false;
             nameBtn.click();
             return true;
           })()"""
    )
```

#### ② `tests/test_responsive_cdp.py:1014-1022`（R5，云空间懒加载）

改前：

```python
        opened = await cdp.evaluate(
            "(() => {"
            "  const dir = document.querySelector('.tree-row--dir');"
            "  if (!dir) return false;"
            "  dir.click();"
            "  return true;"
            "})()"
        )
```

改后：

```python
        opened = await cdp.evaluate(
            "(() => {"
            "  const dir = document.querySelector('.tree-row--dir');"
            "  if (!dir) return false;"
            "  const nameBtn = dir.querySelector('.tree-row__name-btn');"
            "  if (!nameBtn) return false;"
            "  nameBtn.click();"
            "  return true;"
            "})()"
        )
```

#### ③ `tests/test_responsive_cdp.py:1589-1591`（R4，右键删除副本）

改前：

```python
            assert await cdp.evaluate(_click_menu_item_js("移到回收站")) == "ok", (
                "菜单里没有「移到回收站」"
            )
```

改后：

```python
            assert await cdp.evaluate(_click_menu_item_js("删除")) == "ok", (
                "菜单里没有「删除」"
            )
```

#### ④ `tests/test_responsive_cdp.py:1684-1686`（R4，文件菜单文案合集）

改前：

```python
    joined = " ".join(state["fileMenu"])
    assert "复制" in joined and "粘贴" in joined and "移到回收站" in joined, (
        f"文件菜单应含 复制/粘贴/删除，实际 {state['fileMenu']}"
    )
```

改后：

```python
    joined = " ".join(state["fileMenu"])
    assert "复制" in joined and "粘贴" in joined and "删除" in joined, (
        f"文件菜单应含 复制/粘贴/删除，实际 {state['fileMenu']}"
    )
```

> 顺带把 `:1584` 的注释「⑥ 右键副本 → 移到回收站」改成「⑥ 右键副本 → 删除」。
> **这 4 处一律只换"点击目标 / 文案"，语义断言（行数是否变多、右栏标题是否等于被点行名字、删除后行是否消失）一个字都不改** —— 保住这些断言才是保住本轮的真实回归价值。

### 7.2 新增 `tests/test_notes_tag.py`（18–21 条）

文件头沿用现有风格：`pytestmark = pytest.mark.asyncio`、`from conftest import LIN_EMAIL, MEMBER_EMAIL, VIEWER_EMAIL, data_of, err_of`。

| # | 用例名 | 断言什么 | 为什么这条能抓住回归 |
|---|---|---|---|
| 1 | `test_tags_list_sorted_by_count` | `GET /api/tags` → 6 项，顺序 `工作44 / 生活29 / 读书28 / 会议14 / 设计11 / 灵感5` | chips 的顺序与数字全部来自这里；顺序错了用户会看到"生活排在工作前面" |
| 2 | `test_counts_field_matches_chips` | `counts.all==96`、`counts.untagged==0`、`counts.tags` 同 #1、`counts.notebooks` 为 44/28/24 | 同时锁住"新字段齐了"和"chip 数字=点进去条数"这条核心规则的前半句 |
| 3 | `test_counts_by_tag_semantics_frozen` | `counts_by_tag == {"全部":96,"工作":44,"读书":28,"生活":24}` 且 `active_default_id==1` 且 `len(items)==30` | 这条是**给冻结字段上的护栏**：任何人"顺手"把 `counts_by_tag` 改成标签计数，这里立刻红（也复述了 `test_api_contract.py:163-165` 的意图） |
| 4 | `test_tag_filter_meeting_is_14` | `?tag=会议` → 14 条，每条 `"会议" in item["tags"]` | 抓"`tag` 还在按 notebook 名匹配"这个老 bug 的复发（旧的实现永远回 0 条） |
| 5 | `test_tag_filter_life_is_29_not_24` | `?tag=生活` → **29** 条 | 抓"有人把 `tag` 分支偷偷改回 notebook 优先"（那会回 24）；同时是 Q2 决策的活文档 |
| 6 | `test_tag_filter_unknown_returns_empty` | `?tag=不存在的标签` → 200 + `items==[]`（**不是 404**） | 防止有人把"标签不存在"写成 404，前端 chips 点一下就报错 |
| 7 | `test_untagged_view_empty_for_seed` | `?untagged=1` → 0 条，`counts.untagged==0` | 种子每篇都至少 1 个标签；「其他」不该凭空出现 |
| 8 | `test_create_note_with_new_tags_creates_rows` | `POST /api/notes {tags:["会议","新标签QA"]}` → 笔记带两标签；`tag` 表新增 1 行；`counts.tags` 出现 `{新标签QA,1}` | 抓"`tags` 只写 `note_tag` 没 `get_or_create` tag 行"（外键会炸）与"新建后 chips 不刷新" |
| 9 | `test_create_note_without_tags_stays_untagged` | `POST /api/notes {title}` → `?untagged=1` 命中 1 条；`tag` 行数**不变** | 抓"有人把「其他」落成真标签"（PRD §4.1 的隐式兜底） |
| 10 | `test_create_note_notebook_defaults_to_null` | 新建笔记后 DB 里 `note.notebook_id is None` | Q4 决策的机器化：防"顺手沿用 `default_notebook()`" |
| 11 | `test_create_tag_idempotent_and_normalized` | `POST /api/tags {"name":"#会议 "}` → `created:false`、`id==5`、`name=="会议"` | 抓名字规范化（`#` / 空白）与幂等（弹窗现场新建时输入已存在的名字不能报错） |
| 12 | `test_create_tag_dedupes_case_insensitively` | 先建 `QA`，再建 `qa` → 第二次 `created:false` 且同一 id | **SQLite `uq_tag_user_name` 是大小写敏感**，不做应用层 `lower()` 查重就会出现 `QA`/`qa` 两行（PRD §4.2 明确要求） |
| 13 | `test_create_tag_rejects_reserved_and_illegal` | `全部/其他/置顶/回收站` → 422「这是系统保留的名称」；`""` → 422；33 字 → 422 | 保留名一旦被建出来，chips 就会出现两个「其他」；长度 33 会撞 `String(32)` 在 SQLite 的静默截断 |
| 14 | `test_rename_tag_moves_all_notes` | `PATCH 会议→例会` → `?tag=例会` 14 条、`?tag=会议` 0 条；`note_tag` 行数不变 | 抓"改名时去重插 `note_tag` 而不是只 UPDATE tag.name"（那样会丢引用或写死循环） |
| 15 | `test_rename_tag_conflict_409` | `PATCH 会议→设计` → 409 `CONFLICT`，且名字仍是「会议」 | 抓"冲突时先改后校验"（脏写）与"本轮偷偷做自动合并"（PRD §6.5 明确不做） |
| 16 | `test_rename_tag_to_self_is_noop` | `PATCH 会议→会议` → 200、`renamed:false` | 抓"查重时没排除自己"→ 自己改名必 409 的经典 bug |
| 17 | `test_delete_tag_keeps_notes_reports_orphans` | `DELETE 设计` → `affected_notes==11`、`orphan_notes==0`；`?tag=设计` 0 条；`counts.all` 仍 96；这 11 篇仍带「工作」 | 抓"删标签顺手删笔记"（最危险的一种）与"确认文案的数字说错" |
| 18 | `test_delete_last_tag_makes_notes_untagged` | `DELETE 工作` → `orphan_notes==22`、`?untagged=1` 22 条、`counts.all` 仍 96 | 抓隐式兜底的真正生效路径：44 篇里 22 篇有第二个标签（会议 14 + 设计 11 − 交集 3），另 22 篇删完变成「其他」 |
| 19 | `test_put_note_tags_replaces_fully` | `PUT {tags:["灵感"]}` → 该篇 tags 恰为 `["灵感"]`；再 `PUT {tags:[]}` → 该篇落入 `untagged` | 抓"`tags` 被实现成追加而不是全量替换"（PRD §3.6 的硬口径） |
| 20 | `test_put_tags_only_body_is_accepted` | `PUT {tags:["会议"]}` 单独提交 → 200（不是 422） | 抓"守卫没放行 `tags`-only"—— 前端在详情面板里点标签就是只发 `tags` |
| 21 | `test_other_user_cannot_touch_tag` | 陈舒 `PATCH`/`DELETE` lin 的 tag → 404 | 越权一律 404，不泄露他人标签存在性（与笔记一致的安全口径） |

> 上表 21 行、其中 #3 属于"护栏"类，落在 `test_notes_tag.py` 里便于集中阅读；若嫌重复可只留 18 条（去掉 #6 / #10 / #16 之外任选）。**目标：新增 18–21 条。**

### 7.3 新增 `PATCH /api/shares/{id}` 与 `access_code` 用例（`tests/test_spaces_share.py` 追加 5 条）

| # | 用例名 | 断言什么 | 为什么这条能抓住回归 |
|---|---|---|---|
| 1 | `test_link_payload_exposes_access_code_only_when_needed` | `GET /api/spaces/1` → `design-a7f3.access_code == "4826"`、`hw-3k9d.access_code is None`、两者都有 `space_id` | R8 的正向证明 + `need_code=false` 时不外泄（一旦无脑回 `access_code`，`hw-3k9d` 会是 `None` 但**任何一条无码链接若被误填**就会泄露） |
| 2 | `test_public_share_never_returns_access_code` | `GET /api/share/design-a7f3`（gate 态）→ `"4826" not in response.text` 且 `data["link"]` 无 `access_code` 键 | **这条是安全边界**：R8 最危险的走法就是把字段加到 `_link_head()`，让匿名访客直接拿到提取码 |
| 3 | `test_patch_share_updates_title_mode_expiry` | `PATCH {title:"设计共建 · 可下载", mode:"download", expires_in:0}` → 响应 `mode_text=="可下载"`、`expires_at is None`、`expiry_text=="不限期"`；再 `GET /api/spaces/1` 一致 | 抓"改了没落库"与"`expires_in=0` 被当成 `1`"（`if expires_in:` 会把 0 当假值 → 若写成 `expires_at = now + days(expires_in)` 而没分支，0 会变成"今天过期"） |
| 4 | `test_patch_share_toggle_code_and_reset` | `need_code:false` → `access_code is None` 且**旧码 verify 失败**；再 `need_code:true` → 有新码且 `POST /verify` 通过；`regenerate_code:true` → 新码 ≠ 旧码、旧码失效 | 抓"取消勾选没清码"（旧码仍能用 = 权限绕过的经典口子）与"重置等于没重置" |
| 5 | `test_patch_share_validation_and_permissions` | `mode:"delete"` → 422；`expires_in:5` → 422；`title:""` → 422；`title:"x"*121` → 422；viewer（李潇，掩码 3）→ **403**；非成员（admin@zhiyuan.dev）→ 404；`share_id=9999` → 404 | 抓"PATCH 忘了鉴权"（最强的破坏面：任何人都能改别人空间的分享权限）；403 必须用 viewer，editor 掩码 159 含 RESHARE 会 200 |

### 7.4 明确「不改既有断言」的清单

| 断言 | 位置 | 为什么不动 |
|---|---|---|
| `counts_by_tag == {"全部":96,"工作":44,"读书":28,"生活":24}` | `test_api_contract.py:163` | Q2 决策：字段语义冻结，新数据走 `counts` |
| `len(data["items"]) == 30` | `test_api_contract.py:165` | `per_page` 默认值不变 |
| `active_default_id == 1` | `test_api_contract.py:164` | 演示规则不变（前端不再强依赖，但字段保留） |
| `invite["url"] == f"/join/{code}"` | `test_api_extra.py:413` | R6 只改前端展示，后端 `code` / `url` 双字段都留 |
| `{link["code"] for link in data["links"]} == {"design-a7f3","hw-3k9d"}` 且 `expiry_text`/`mode_text` 非空 | `test_api_contract.py:242-244` | `_link_payload` 只**加**字段，不加不减已有键 |
| `all("工作" in item["tags"] …)` + `counts_by_tag["工作"]==44` | `test_notes.py:80-88` | 工作笔记本的 44 篇全都带「工作」标签 → 换成真标签过滤后集合仍是这 44 篇 |
| `word_count == 328`（GET 与 PUT 后） | `test_api_contract.py:199`、`test_notes.py:30` | 本轮不碰字数统计逻辑 |
| `/admin/review` 的 `.chip` 数量 == 5 | `test_responsive_cdp.py:783` | 后台 chips 与备忘录标签无关 |
| `?tag=工作` 的 44 条 | `test_notes.py:84-88` | 见上，集合不变（**行为变化只发生在 `?tag=生活`：24 → 29**，且没有既有断言锁它） |
| `app.css` / `admin.css` 零 HEX、`frontend/src` 无 328/1286/96 硬编码、`spa.css` 不覆盖设计系统类 | `test_visual_compliance.py` 三条 | 新增样式只写 `var(--color-*)`；新组件里的数字（120 字上限、4 位码、30 天）都不是被禁的三个业务数字 |

### 7.5 执行顺序（每次都同一套）

```bash
# 0) 每次改完前端都要重建产物，否则 CDP 用例量到的还是上一版 dist
cd frontend && npm run build && cd ..

# 1) 静态检查（一条都不能红）
uv run ruff check .

# 2) 全量回归（基线 321 → 预期 ~345）
uv run pytest -q

# 3) 单点定位（省时间）
uv run pytest -q tests/test_notes_tag.py
uv run pytest -q tests/test_api_contract.py tests/test_notes.py
uv run pytest -q tests/test_spaces_share.py
uv run pytest -q tests/test_responsive_cdp.py -k "explorer or folder_selection or drive or space"
```

---

## 8. 风险表

| # | 风险 | 触发条件 | 后果 | 缓解措施 |
|---|---|---|---|---|
| 1 | **同文件并发改坏** | 两个人/两个 turn 同时改 `FileExplorer.vue`（T01 改菜单文案、T02 改行结构）或同时 `npm run build` | 覆盖对方改动；`frontend/dist` 混着两个半成品 → CDP 用例假红/假绿，最难查 | 硬约束：**同文件绝不并发**；`FileExplorer.vue` 的归属按 §6 顺序（T01 → T02）；`npm run build` 与 `pytest` 不并行；每次提交前 `git status` 确认只有本任务涉及的文件 |
| 2 | **R5 改行结构导致右键菜单失效** | `<button>` → `<div>` 时漏掉 `@contextmenu.prevent.stop`，或 `.stop` 变成不冒泡导致 `openMenu` 收不到 | 右键文件没菜单 → 复制/粘贴/重命名/删除全废（CDP `test_folder_selection_and_context_menu` 整条红） | 行容器**原样保留** `@contextmenu.prevent.stop="openMenu($event, row)"`；`.explorer__scroll` 上的 `@contextmenu.prevent="openMenu($event, null)"`（空白右键）也不动；T02 验收必须跑 `-k folder_selection` |
| 3 | **`access_code` 误入公开接口** | 想"顺手复用" `_link_payload`，把它挂到 `api/share.py` 的四态响应里（或有人"统一一下"两个 payload） | 匿名访客直接拿到提取码 → 提取码机制完全失效（演示站最严重的安全问题） | ① `api/share.py` **一行不改**，写进 T05 的验收清单 ② 新增 `test_public_share_never_returns_access_code` 用 `"4826" not in response.text` 做全文扫描（不只查键名，防嵌套） ③ 代码注释里留一句"公开路由禁止回传提取码" |
| 4 | **tag 改名与 SQLite 大小写敏感唯一约束冲突** | 只靠 `uq_tag_user_name` 查重（`(user_id,name)` 大小写敏感），`会议` 改 `Meeting` 时另有一个 `meeting` | 要么产生两行"同名不同大小写"的标签（chips 出现两个几乎一样的项），要么 `IntegrityError` 500 | 应用层统一 `func.lower()` 查重且 `Tag.id != current_id`（改大小写要放行）；`IntegrityError` 兜底转 409；用例 #12 `QA`/`qa` 与 #15 冲突 409 双向覆盖 |
| 5 | **chips 数字变化引起用户误解** | 「生活」从 24 变 29（标签口径含 5 篇读书笔记）；用户以为数据丢了/多了 | 用户质疑"我原来 24 篇笔记怎么变 29 了" | ① 保持"**chip 数字 = 点进去的条数**"这条铁律（点「生活」正好 29 条，可自证）② 标签管理弹窗里给一句口径说明：「数字是带这个标签的笔记数，一篇可属于多个标签」③ `counts_by_tag` 冻结不动，`GET /api/notes?notebook=工作` 仍回 44，随时可查笔记本口径 |
| 6 | **R4 改文案打断 2 条既有 CDP 断言**（PRD 未识别） | 只按 PRD 改了 `FileExplorer.vue` 的菜单文案，没同步改 `test_responsive_cdp.py:1589/1684` | `uv run pytest -q` 从 321 passed 掉到 319 passed + 2 failed，且失败信息是"菜单里没有「移到回收站」"（看起来像逻辑坏了，实际只是文案） | §7.1 ③④ 的精确改法；T01 的验收命令就是全量 `uv run pytest -q`，**同一 turn 内改完文案 + 测试** |
| 7 | **`hw-3k9d` 属于空间 2 却挂在空间 1 的列表里**（`api/space.py:104-111` 的演示附加链接） | 用户在空间 1 点「编辑设置」改这条链接 | `PATCH` 走 `require_space(space_id=2)` → lin 不是空间 2 成员 → **404**，弹窗报错像 bug | `_link_payload` 加 `space_id`；`EditShareModal` 判 `link.space_id !== spaceId` → 只读并提示「这条链接属于其他空间（演示数据），只能查看」；同时 `PATCH` 的 404 在 `onSave` 里 `toast.error(message)`（不吞异常） |
| 8 | **`<div>` 换掉 `<button>` 丢焦点/键盘可达性** | 忘了 `tabindex="0"` 或 `role="treeitem"` | Tab 键再也进不了文件树（键盘用户彻底不可用），CDP 里量不出来，只能靠手测 | 行容器必须同时给 `role="treeitem" tabindex="0"`；`Enter`/`空格`/`Esc` 三个键在 §5.4 写清；`*:focus-visible` 已有全局描边，不要再用 `outline:none` 消掉 |
| 9 | **新建笔记不再归入笔记本 → `counts_by_tag` 与总数出现"缺口"** | Q4 让 `notebook_id=null`，新建的笔记只计入 `全部`，不计入工作/读书/生活 | 用户看到"全部 97，但 44+28+24=96"，怀疑少了一篇 | 已知且**刻意**：`counts_by_tag` 是笔记本口径（字段冻结），chips 已改读 `counts.tags`；`counts.untagged` 会把这类笔记明确归到「其他」，视觉上闭合 |

---

## 9. 给工程师的实施顺序建议

### 9.1 可以一个 turn 内批量写完的

| 批量 | 内容 | 前置 | 说明 |
|---|---|---|---|
| **批量 A** | T01 全部（R1 + R4 + R7 + 2 处 CDP 文案） | 无 | 4 个文件、改动都在"文案 + 一个布尔 + 一行 CSS"，一次 `npm run build` + 一次 `pytest -q` 就能验完。**必须同 turn 内一起改 `test_responsive_cdp.py:1589/1684`**，否则中间态是红的 |
| **批量 B** | T03 全部（后端标签域 + 18 条新测试） | 无 | 3 个文件（2 改 1 新）。后端改动**不影响任何前端**，写完 `pytest -q tests/test_notes_tag.py` 立刻自证；顺带跑 `test_api_contract.py`/`test_notes.py` 确认冻结字段没破 |
| **批量 C** | T05 的前端部分（`ShareLinkCard` + `EditShareModal` + `SpaceDetailView` + `api/spaces.js`） | 与 T05 后端同 turn | 分享域前后端耦合紧（字段名一个都不能差），分两个 turn 反而要多读一遍上下文。建议**一个 turn 从 `_link_payload` 写到弹窗**，最后一个 `pytest -q tests/test_spaces_share.py` |

### 9.2 必须分开提交（不同 commit / 不同 turn）的

| 必须拆开 | 理由 |
|---|---|
| **T02 单独一个 commit** | 它是本轮唯一"重写 DOM 结构 + 连带改 2 处既有测试"的任务。混在别的 commit 里，一旦 CDP 红了无法判断是行结构还是别的改动导致 |
| **T02 内部再拆两个 commit**：① 行结构 + 4 处测试改法（`npm run build` + CDP 全绿）② 查看器 `startEdit` + 工具栏 6 组 | ①改的是"能不能用"，②改的是"好不好用"。行结构一旦回归，工具栏的改动会被一起回滚，损失大 |
| **T04 单独一个 commit** | 依赖 T03 的真接口；且它是本轮唯一会"改用户数据的界面"（建标签、删标签），出问题要能一键 revert |
| **`docs/06-API.md` 最后单独提交** | 纯文档，出问题零风险，不该占代码 commit 的注意力；`ruff` / `pytest` 也不校验它 |

### 9.3 每个 wave 的收尾动作（不可省）

1. `cd frontend && npm run build`（**任何前端改动之后**，否则 CDP 量的是旧 dist）；
2. `uv run ruff check .`（全绿才算完）；
3. `uv run pytest -q`（passed 数只能增，不能减）；
4. 手测 PRD 对应条目的 ①②③ 三个验收点（自动化只能盖住 API 与 DOM，盖不住"点一下感觉对不对"）。

---

## 10. 未定/需澄清项（含本文档做出的假设）

| # | 问题 | 本文档的处理 | 需要谁确认 |
|---|---|---|---|
| **U1** | **PRD R2-④ 与种子数据矛盾**：要求删「设计」后「11 篇笔记变成「其他」」，但这 11 篇都还带「工作」标签（`seed.py:917-924` 只给工作笔记本额外加 `会议`/`设计`），删完仍归「工作」 | 接口回 `affected_notes`（11）+ `orphan_notes`（0）两个数，前端按 `orphan_notes` 分支文案：`>0` 才说"会变成「其他」" | 产品经理（Alice）—— 若坚持"必须变成其他"，那要同时删掉其他标签，显然不是本意，故按两数方案实现 |
| **U2** | **PRD §7 说"必改既有测试 1 处"，实测 4 处**（R5 两处 + R4 两处） | 已给出 4 处精确改法（§7.1） | 无需确认，按 4 处执行 |
| **U3** | `docs/11-NOTES-REDESIGN.md` §5.5 里 `counts` 的结构是 `{all,pinned,trash,by_tag:{},by_notebook:{}}`，PRD §9 写的是 `{all,untagged,tags[],notebooks[]}` | **以 PRD 为准**（数组形式，保序，chips 直接渲染）；`pinned/trash/by_*` 属重构轮，本轮不实现 | 无需确认（PRD 是本轮输入，11 已冻结） |
| **U4** | `docs/06-API.md` §4.3 写 `expires_in` 单位是**小时**，但代码 `services/share.py:187` 是 `timedelta(days=int(expires_in))`（**天**） | **以代码为准（天）**，`PATCH` 也用天，取值 `{0,1,7,30}`；顺带在 `docs/06-API.md` 收尾时把这句改对 | 工程师顺手改文档（零风险） |
| **U5** | R6 举例 `8GNCC4R7XB`（大写），而实际邀请码是小写 10 位（`abcdefghijkmnpqrstuvwxyz23456789`），且 `services/invite.py:104-109` 是**精确匹配** | **显示原样小写**（等宽 + `letter-spacing: 0.12em`），**绝不做 `text-transform: uppercase`** —— 否则复制出来的大写码贴回去查不到邀请 | 无需确认；若产品坚持大写展示，必须同时把后端查找改成大小写不敏感（超出本轮范围） |
| **U6** | R8 的"复制链接复制完整 URL"：`link.url` 是 `space.zhiyuan.dev/s/{code}`（**无 scheme**），粘到浏览器打不开 | 复制的就是卡片上显示的**全部文本**（不 truncate、不补 scheme）。理由：卡片文本与剪贴板内容必须一致，否则用户会看到两个不同的链接；`title` 已注明"演示域名不可解析，点击在站内打开" | 无需确认（Q3 已拍板） |
| **U7** | `PUT /api/notes/{id}` 的守卫从"两字段"放宽到"三字段" | 保留原 422 文案「没有需要保存的内容」，`tests/test_notes.py:63-66`（传 `{}`）仍 422 | 无需确认 |
| **U8** | 标签 `count=0` 的新标签要不要上 chips | **不上**：chips 只渲染 `count>0` 的标签（`全部` 永远在最前），标签管理弹窗里显示全部（含 0）。避免用户新建一个标签后页面多出一个「0」看不懂 | 产品经理如需"建完就出现在 chips 上"，改一行 filter 即可 |

### 10.1 已落定结论（第 6 轮收尾核对）

上面那张表记的是"设计当时还没定的"，下表记"实现完成后已经落定的"，两者不冲突：

| # | 落定结论 | 落地位置 |
|---|---|---|
| **U1** | **双计数字段方案已实现并验收**：`DELETE /api/tags/{id}` 同时回 `affected_notes` 与 `orphan_notes`，前端只在 `orphan_notes > 0` 时才说"会变成「其他」"。种子实测：删「设计」→ `11 / 0`（那 11 篇同时带「工作」），删「工作」→ `44 / 22`。产品未再提"必须变成其他" | `app/api/note.py` `delete_tag`、`TagManagerModal.vue`、`tests/test_notes_tag.py` |
| **U3** | `GET /api/tags` 顶层 key 定为 **`items`**（外加 `total`），与 §3.1 一致；`counts` 用 PRD 的**数组形态** `{all, untagged, tags[{name,count}], notebooks[{name,count}]}`，`pinned` / `trash` / `by_*` 本轮不做 | `app/api/note.py` `list_tags`、`services/note.py` `counts_summary`、`test_notes_tag.py` |
| **U4** | `expires_in` 单位统一为**天**（`POST /api/shares` 与 `PATCH /api/shares/{id}` 都是）；`docs/06-API.md` §4.3 原先写的"小时"已改对；`PATCH` 取值 `{0,1,7,30}`，`0` = 不限期、省略 = 保持原 `expires_at` 不动 | `services/share.py` `EXPIRY_OPTIONS` / `update_settings`、`docs/06-API.md` §4.3 |
| **U5** | 邀请码**原样小写**展示与复制（等宽 + `letter-spacing` 加重），**不做** `text-transform: uppercase`；后端 `invite.url` 字段保留不动（`tests/test_api_extra.py:413` 仍在断言它） | `InvitePanel.vue`、`SpaceDetailView.vue`（R6 两行文案） |

> **U6 / U7 / U8** 在设计阶段就已拍板并按原方案实现（`U6` 复制完整卡片文本、`U7` 三字段守卫、`U8` chips 滤掉 `count=0`），
> 无需再补结论。

