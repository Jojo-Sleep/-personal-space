# 备忘录 DELETE 404 根因报告

> 范围：纯诊断。**本次未修改任何源码、测试、数据、分支。**
> 验证手段：Read / Grep 读码 + `sqlite3` 只读连接（`file:data/app.db?mode=ro`）+ `uv run pytest --collect-only -q`（321 tests collected）。
> 复验命令（全部只读）见每节末尾 `REPRO`。

---

## 1. 一句话结论

**两次都 404，是因为「第一次删除其实成功了，但前端在 URL 不含 `?note=` 时没能自我刷新（`router.replace` 被判为重复导航，`watch(route.fullPath)` 不触发），于是 `active` 仍指向已经软删的笔记、列表卡片也还在；用户以为没反应又点了一次删除」，而后端 `soft_delete` 走 `get_note`，把「已软删」和「不存在」一起归一化成 `NotFoundError` → `404 NOT_FOUND`。前端在 404 分支只弹 toast、不清状态，所以可以无限重复 404。**

一句话分责：**后端 DELETE 不是幂等的（工程缺陷，P0 语义），前端删除成功后状态不复位（工程缺陷，P0 状态管理），两者叠加才出现「连点 N 次、N 次 404」；产品层面则暴露了「软删笔记只能删不能恢复、没有回收站」的设计缺口（产品缺陷）。**

---

## 2. 完整因果链（file:line 证据）

### 2.1 环节 A：用户看到这篇笔记（后端把它当"存在"发出去）

| 步骤 | 证据 |
| --- | --- |
| 列表只返回未删除的笔记，`?note=` 缺省时后端指定 `active_default_id` | `app/api/note.py:51-79`（`active_default_id` 计算在 `66-68`） |
| 详情接口对未删除笔记返回 `html / meta_line / word_count` | `app/api/note.py:82-103` |
| 过滤条件 `deleted_at IS NULL` | `app/services/note.py:108`（列表）、`app/services/note.py:130-138`（最近）、`app/services/note.py:141-148`（计数） |

### 2.2 环节 B：前端如何"选中"这篇笔记 —— 关键点：**URL 里可能没有 `?note=`**

`frontend/src/views/NotesView.vue:157-176`：

```js
const fallbackId = await refreshList()                                        // 164
const wanted = route.query.note ? Number(route.query.note)
                                : fallbackId || (items.value[0] && items.value[0].id)  // 165
if (wanted) {
  if (!active.value || active.value.id !== wanted) await openNote(wanted)      // 167
} else {
  clearEditor()                                                               // 169
}
```

- **`/notes`（干净 URL，无 query）时也会自动打开一篇笔记**（`fallbackId` = 服务端 `active_default_id`，来自 `app/api/note.py:77`），但 `active` 被赋值时 **URL 不会写入 `?note=`**。
- 因此「直接点侧边栏进入备忘录 → 自动打开一篇 → 点垃圾桶」这条**最常见的路径，URL 是干净的**。
- `active` 唯一的赋值点是 `openNote()`（`NotesView.vue:134-152`，赋值在 `138`），唯一清空点是 `clearEditor()`（`106-114`，赋值在 `107`）。**没有任何地方在 `refreshList()` 之后校验 `active` 是否还在列表里。**
- 删除按钮的存在条件是 `v-if="active"`（`NotesView.vue:437-445`）—— 也就是说 `active` 一旦"赖着不走"，垃圾桶就一直可点。

### 2.3 环节 C：前端发起 DELETE

`frontend/src/views/NotesView.vue:299-319`：

```js
async function deleteNote() {
  if (!active.value) return                                    // 301
  const target = active.value                                  // 302  ← 先快照
  const accepted = await ui.ask({ ... })                       // 303-309 全局确认框
  if (!accepted) return                                        // 309
  try {
    await notesApi.deleteNote(target.id)                       // 311  → DELETE /api/notes/{id}
    const query = { ...route.query }
    delete query.note                                          // 313  ← 只有在 URL 带 ?note= 时才真的"变化"
    await router.replace({ name: 'notes', query })              // 314
    toast.success('已删除笔记')                                 // 315
  } catch (error) {
    toast.error(error)                                         // 317  ← 404 分支：**只弹 toast，active/items 都不动**
  }
}
```

调用链：`deleteNote()` → `notesApi.deleteNote(id)`（`frontend/src/api/notes.js:47-49`）→ `del('/api/notes/{id}')`（`frontend/src/api/http.js:185-187`）→ `request(..., {method:'DELETE'})`（`http.js:97-162`）。

**缺陷 1（P0）：删除成功后不复位状态。** `314` 之后没有任何 `clearEditor()` / `await refreshList()`，全部指望 `314` 的 `router.replace` 触发 `340-345` 的 `watch(() => route.fullPath)`。

**缺陷 2（P0）：URL 干净时 `router.replace` 是"重复导航"，watcher 压根不触发。**
- `route.fullPath` 在 `/notes` 时为 `/notes`；`delete query.note` 对空 query 是 no-op；解析出的新位置**完全相同**。
- vue-router `4.6.4`（`frontend/node_modules/vue-router/package.json`）在 `node_modules/vue-router/dist/vue-router.mjs:1297-1304`：`isSameRouteLocation(...)` 成立时直接 `return Promise.resolve(createRouterError(NAVIGATION_DUPLICATED, ...))`，**不会执行 `navigate()`**，`currentRoute` 不变 → 依赖 `route.fullPath` 的 watcher **零次触发** → `syncFromRoute()` 不跑 → `active` 还是那篇已删笔记、`items` 里卡片还在、`counts` 也没更新。
- 而且 `router.replace` 在重复导航时是 **resolve（非 reject）**，所以 `315` 的成功 toast 照样弹：「已删除笔记」出现在屏幕上，笔记却还在原位 → 用户必然再点一次。

**缺陷 3（P1）：404 分支是完全的状态黑洞。** `316-318` 只 `toast.error`。`active`、`items`、URL、`saveTimer` 一律不动 → **每一次点击都稳定复现同一个 404**，这就是日志里成对出现 404 的机制。

### 2.4 环节 D：后端把 DELETE 变成 404

| 步骤 | 证据 |
| --- | --- |
| 路由 | `app/api/note.py:154-162`，`await notesvc.soft_delete(db, user.id, note_id)` 在 `161` |
| 软删实现 | `app/services/note.py:353-364` |
| 先 `get_note` | `note.py:358` |
| `get_note` 的三个"None"来源被合并 | `app/services/note.py:90-95`：`note is None or note.user_id != user_id or note.deleted_at is not None → return None`（`93`） |
| 于是抛 `NotFoundError("笔记不存在")` | `app/services/note.py:359-360` |
| 异常 → 语义 | `app/errors.py:33-37`：`NotFoundError` → `AppError("NOT_FOUND", message, 404)` |
| 响应体 | `app/main.py:256-261`：`{"code": "NOT_FOUND", "data": null, "message": "笔记不存在"}`，HTTP 404 |
| 前端归一化 | `http.js:144-159`：`code = payload.code`（`NOT_FOUND`）、`message` 取服务端文案 → 抛 `ApiError{code:'NOT_FOUND', status:404, message:'笔记不存在'}`；`http.js:35` 的兜底文案「内容不存在或已被删除」因服务端 `message` 优先而**不会**出现（`152-158`：`message || messageOf(code)`） |

**所以用户实际看到的是 toast「笔记不存在」，而屏幕上那篇笔记正亮着。** 这是判断"前端状态错"最直接的证据。

### 2.5 数据库侧的铁证（只读查询）

```
$ python -c "import sqlite3; c=sqlite3.connect('file:data/app.db?mode=ro',uri=True); ..."
note 总数 105 · 存活 97 · 已软删 8
已软删 id: [1, 97, 98, 99, 100, 102, 103, 104]
id=1  '周会纪要 · 10月16日'  deleted_at='2026-10-18 09:00:00.000000'  word_count=328
id=102 '无标题笔记'          deleted_at='2026-10-18 09:00:00.000000'
id=101 '无标题笔记' 存活 / id=105 '完成ppt' 存活
```

两个重要推论：

1. **这 8 行的删除时间全是 `2026-10-18 09:00:00`，同一个值。** 因为 `PS_DEMO_MODE=true`（`app/config.py:63-64`，`.env` 未覆盖）、`app_time()` 在演示模式下返回固定锚点（`app/db/base.py:23-30`，`DEMO_NOW=2026-10-18T17:00:00+08:00` → naive UTC = `09:00:00`），而 `soft_delete` 写的正是 `app_time()`（`app/services/note.py:361`）。
2. **种子从不给笔记写 `deleted_at`**（`app/db/seed.py:898-913`，`906` 明确 `deleted_at=None`）。因此这 8 行**不可能是种子数据**，只能是**运行期通过 `DELETE /api/notes/{id}` 被软删掉的**。

> ⚠️ **附带 P0 数据事故：演示站的主角笔记 `id=1`（PRD 锚点「328 字」）已被软删。** 现在 `GET /api/notes/1` → 404，`/notes` 的 `active_default_id`（`app/api/note.py:24,66-68` 里硬编码 `PROTAGONIST_NOTE_ID = 1`）静默回落到 `items[0]`，D3 验收项 `tests/test_notes.py:19-30` 描述的那篇笔记在演示站上打不开了。**而且笔记没有恢复接口**（`app/api/note.py` 只有 GET/PUT/POST/DELETE，无 restore），一旦删掉只能进数据库改。这正是"能连点删除"最贵的代价。

REPRO：
```bash
cd /d/project/vs/personal-space
python -c "import sqlite3;c=sqlite3.connect('file:data/app.db?mode=ro',uri=True);print(c.execute('select id,title,deleted_at from note where deleted_at is not null').fetchall())"
```

---

## 3. 能触发 404 的全部场景

| # | 场景 | 触发条件 | 当前 UI 可达？ | 正确行为应该是 |
| --- | --- | --- | --- | --- |
| 1 | **已软删再删（同一用户）** | `active` 指向一篇 `deleted_at` 非空的自有笔记：① 干净 URL 下删除成功但状态未复位（第 2 节 C）；② 两个标签页各自持有同一篇；③ 上次删除 200 后浏览器前进/后退回到 `?note=` | **可达（当前报障就是它）** | **200 + `{"ok": true, "already_deleted": true}`（幂等）**，前端清状态 |
| 2 | 删他人笔记 | 会话用户 A 对 B 的 note id 发 DELETE | 不可达（列表已过滤 `user_id`，`app/services/note.py:108`） | 404（**必须保持 404，不泄露存在性**） |
| 3 | id 不存在 | 手工构造 `/api/notes/999999`、或 `?note=` 从旧链接/书签带进来 | 半可达（只有 URL 残留能带进），删除按钮此时不可见（`v-if="active"`） | 404（正确） |
| 4 | URL 残留 `?note=102` | 刷新 `/notes?note=102`（该 id 已删） | GET 可达 → 404 → **`active` 保持 `null`、URL 里的 `?note=` 也不清**（`NotesView.vue:171-172` catch 只 toast），编辑区显示 EmptyState 而左侧有笔记，`detailMode` 仍为 true | 404 后应 **清掉 URL 的 `?note=`** 并回落到 `active_default_id` |
| 5 | 双击 / 连点删除 | `deleteNote` 无 in-flight 守卫（`NotesView.vue:299-319` 无 `deleting` 标志），按钮也不禁用（`437-445` 无 `:disabled`）。第二次点击用同一个 `target.id` 再发一次 | **可达** | 只发 1 次请求（按钮置灰 + 标志位）；后端幂等兜底 |
| 6 | **删除后列表未刷新（干净 URL）** | 见第 2 节 C 缺陷 1/2 | **可达，且是最常见路径** | 删除成功后必须显式 `clearEditor()` + `await refreshList()`，不依赖 watcher |
| 7 | 并发两次请求（两标签页 / 双击真并发） | 两个请求同时进 `soft_delete`，都读到 `deleted_at IS NULL`，先后 commit。SQLite 串行化下第二个请求若在第一个 commit 之后读取 → 404；若都在之前读 → 两个都 200（后写覆盖前写时间戳） | 可达（多标签页） | 幂等 200；DB 层天然无副作用，无需 409 |
| 8 | 另一标签页已删除，本页仍显示 | 本页 `active` 是内存快照，从不重新校验 | 可达 | 详情 GET 404 时清 `active` + 提示"该笔记已被删除"，列表刷新 |
| 9 | 删除后自动保存定时器仍在跑 | `deleteNote` 不清 `saveTimer`（`NotesView.vue:51,221-227`；只有 `onBeforeUnmount:353` 清）→ 用户"先输入、1 秒内点删除"→ 定时器在删除后触发 `PUT /api/notes/102` → **也是 404**（`app/services/note.py:331-335`） | 可达 | 删除前 `window.clearTimeout(saveTimer)`；后端对已删笔记的 PUT 也应给出可判别语义 |
| 10 | 删完再点卡片（列表卡片已死） | 干净 URL 路径下 `items` 未刷新，卡片仍在，点它 → `?note=102` → GET 404（`NotesView.vue:137`），`active` 保持旧值 → 再删除 → 404 | 可达 | 列表刷新后卡片消失 |
| 11 | 非整数 id | `DELETE /api/notes/abc` | 不可达 | 422 `VALIDATION_ERROR`（`app/main.py:263-269`，与 404 无关，仅备注） |

REPRO（无需启动服务，纯静态可核）：
```bash
cd /d/project/vs/personal-space/frontend
grep -n "NAVIGATION_DUPLICATED" node_modules/vue-router/dist/vue-router.mjs | head -3   # 1297-1304
grep -n "router.replace\|watch(" src/views/NotesView.vue
```

---

## 4. 产品缺陷还是工程缺陷？

**两者都有，但主因是工程缺陷（两处），产品缺口是放大器。**

### 4.1 后端语义问题（工程）

| 问题 | 证据 | 判定 |
| --- | --- | --- |
| **DELETE 不幂等**：`soft_delete` 用「读未删视图」判断目标是否存在，导致"删两次"第二次 404 | `app/services/note.py:353-364` + `90-95` | 工程缺陷 **P0** |
| **三种语义被压成一个 `None`**：不存在 / 越权 / 已删除 → 同一个 404，服务层无法区分，调用方也无法区分 | `app/services/note.py:93` | 工程缺陷 **P1**（信息丢失，不是安全问题） |
| **软删不可逆**：笔记无回收站、无 restore、无 purge，`deleted_at` 只写不清，行永久堆积（现库已 8 行） | `app/api/note.py` 无 restore 路由；`app/services/note.py` 无 `restore_note` | 产品缺口 **P1**（对比云空间有完整回收站 `app/services/file.py:1076-1100`） |
| 硬编码 `PROTAGONIST_NOTE_ID = 1`，该笔记被删后静默回落，无任何日志 | `app/api/note.py:24,66-68` | 工程缺陷 **P2** |

### 4.2 前端状态管理问题（工程）

| 问题 | 证据 | 判定 |
| --- | --- | --- |
| 删除成功后不复位 `active` / `items` / `counts`，全靠 `router.replace` → watcher，而干净 URL 下是重复导航 → watcher 不触发 | `NotesView.vue:311-315` vs `340-345`、`1297-1304`（vue-router） | 工程缺陷 **P0** |
| 404 分支只 toast，不清 `active`、不清 URL → 状态黑洞，可无限重复 404 | `NotesView.vue:316-318` | 工程缺陷 **P0** |
| `openNote` 失败时 `active` 保留旧值（`138` 之前的旧对象），没有"失败即清空" | `NotesView.vue:134-152`、`167` | 工程缺陷 **P1** |
| `deleteNote` 无 in-flight 守卫、按钮不禁用、不清 `saveTimer` | `NotesView.vue:299-319`、`437-445`、`221-227` | 工程缺陷 **P1** |

### 4.3 直答：DELETE 对"已经不存在"返回 404 合适吗？

对**资源型删除**接口，业界主流是**幂等**：只要"删除后系统状态 == 客户端期望的状态"，就应返回成功，因为重试/重放不该失败。三种语义对比：

| 语义 | 表达 | 优点 | 缺点 | 对本项目 |
| --- | --- | --- | --- | --- |
| **404 Not Found**（现状） | 「没有这个资源」 | 简单；天然掩盖"他人笔记"存在性 | 把「已删」误报为「失败」，客户端无法区分"我该刷新"还是"我该重试"；重试/多端并发必踩；正是本 bug 的直接原因 | ❌ 不推荐用于"已删"分支 |
| **200 幂等**（推荐） | `200 {"ok": true, "already_deleted": true}` | 与「删除」的意图语义一致；前端所有重试路径天然安全；`already_deleted` 给前端一个"该刷新了"的信号；测试只需断言 `ok is True`（`tests/test_notes.py:101-102` 已如此） | 需要服务层能区分"已删/不存在/他人"，即要绕开 `get_note` 的合并判断 | ✅ **推荐** |
| **410 Gone** | 「曾经存在，现在永久没了」 | 语义最精确；可让前端做"这篇已删"的专门 UI | 需要新增 `GoneError` + 前端 `CODE_MESSAGES` 映射 + 新测试；对外仍泄露"该 id 曾经存在"；多一层语义客户端也不一定用得上 | ⚠️ 可选（若产品要做"该笔记已删除"专门提示） |

**推荐落地语义**：

- `DELETE /api/notes/{id}`：
  - id 属于当前用户且已软删 → **200 `{"ok": true, "already_deleted": true}`**（幂等，不重复写 `deleted_at`）；
  - id 属于当前用户且未删 → 200 `{"ok": true, "already_deleted": false}` + 写 `deleted_at`（现行为）；
  - id 不存在，或属于他人 → **404 `NOT_FOUND`（保持不变，不泄露存在性）**。
- `GET/PUT /api/notes/{id}` 对已软删保持 404（读语义上它确实不可见），但前端必须对它做"清状态 + 刷列表"的处理。

---

## 5. 修复选项与代价（只评估，未实施）

| 选项 | 改动文件 | 影响面 | 是否需改测试 | 回归风险 |
| --- | --- | --- | --- | --- |
| **A. 后端 DELETE 幂等**（推荐必做） | `app/services/note.py`（`soft_delete` 改为 `db.get` + 区分 已删/他人/不存在，新增返回 `already_deleted`）、`app/api/note.py:154-162`（把返回值透出） | 仅笔记删除路径；`save_note` 的 404 语义不变 | **不需要改现有测试**：`tests/test_notes.py:101-102` 断言 `deleted["ok"] is True` 仍成立；建议新增 1 条「二次删除 200」用例 | 低。唯一注意点：不能把"他人笔记"也改成 200（会泄露/误删），必须保留 404 分支 |
| **B. 前端删除后强制复位**（推荐必做） | `frontend/src/views/NotesView.vue`（`deleteNote`：`clearTimeout(saveTimer)`、成功后 `clearEditor()` + `await refreshList()`、用 `router.push` 到干净 URL 或对 404 走同一复位分支；删除中置 `deleting` 标志 + 按钮 `:disabled`） | 备忘录一页；不动其它视图 | 前端无自动化测试（`frontend/package.json` 无 `test` 脚本）→ **无测试回归，也无测试保护**，需手工验 | 低–中：`clearEditor()` 会同时清空 DOM，注意 `nextTick` 后再操作 `titleNode/bodyNode`（`applyNote` 已在 `139` 用了同样的 `nextTick` 模式） |
| **C. 前端 404 回退**（建议与 B 合并） | `NotesView.vue:syncFromRoute`（`171-172` catch：`NOT_FOUND` 时 `clearEditor()` + 移除 `?note=` 并 `replace`；`openNote` 失败不保留旧 `active`） | 解决"URL 残留 `?note=`"与"他端已删"两类场景 | 否 | 低。注意别对 `NETWORK_ERROR` 也清状态（会把用户正在编辑的内容吞掉） |
| **D. 410 Gone 专门语义** | 新增 `GoneError`（`app/errors.py`）、`soft_delete`/`api` 分支、`frontend/src/api/http.js:32-44` 增加映射、`NotesView` 处理 | 全链路 | 需新增测试 | 中：多一处状态码约定，收益主要在"提示更准"，若无产品需求不建议先做 |
| **E. 数据修复（演示站当前已坏）** | `data/app.db`：把 `id=1`（及其它 7 行误删的无标题笔记）`deleted_at` 置 NULL；或从 `data_bak_20261108/`、`data_bak_note97/` 备份恢复 | 仅演示数据，不动代码 | 否（测试用独立临时库，`tests/conftest.py:4-7,41,179-181`，`data/app.db` 的脏数据**不影响** 321 个测试） | 低，但**必须做**：否则 D3 验收项在演示站上跑不出来 |

**最小可交付组合：A + B + C + E。** 321 个测试保持不变（`uv run pytest --collect-only -q` → `321 tests collected`）；A 单独上线即可让日志里的成对 404 消失，B 才能让用户"看得见删除生效"。

---

## 6. 备忘录功能的代码级缺陷清单（10 条以内）

| # | 严重度 | 缺陷 | 位置 |
| --- | --- | --- | --- |
| 1 | **P0** | `soft_delete` 非幂等：已软删 → 抛 404，重复删除/多端删除必然失败 | `app/services/note.py:353-364`（`358-360`） |
| 2 | **P0** | 删除成功后前端不复位状态，依赖 `router.replace`→watcher；干净 URL 下是重复导航，watcher 不触发 → 卡片与编辑器都留在已删笔记上 | `frontend/src/views/NotesView.vue:311-315`、`340-345` |
| 3 | **P0** | 删除 404 分支只 toast，`active`/URL/`saveTimer` 全不动 → 状态黑洞，可无限重复 404 | `NotesView.vue:316-318` |
| 4 | **P0** | 演示数据已被此 bug 破坏：主角笔记 `id=1` 软删，`GET /api/notes/1` 404，`active_default_id` 静默回落；无恢复接口 | `app/api/note.py:24,66-68`；数据 `note.id=1` |
| 5 | **P1** | `get_note` 把「不存在 / 越权 / 已删除」压成同一个 `None`，服务层无从区分，调用方也无法给出正确语义 | `app/services/note.py:90-95`（`93`） |
| 6 | **P1** | 笔记没有回收站/恢复/彻底删除，`deleted_at` 只写不清；确认框文案「可联系管理员从数据库恢复」实为无接口可做 | `app/api/note.py`（无 restore 路由）、`app/services/note.py`；文案 `NotesView.vue:305` |
| 7 | **P1** | `openNote` 失败（404）时保留旧 `active`，`syncFromRoute` 也不清 URL 的 `?note=` → `detailMode` 恒为 true，刷新后反复 404 | `NotesView.vue:134-152`、`165-176`（`171-172`）、`66` |
| 8 | **P1** | `deleteNote` 无 in-flight 守卫、按钮不禁用、不清 `saveTimer` → 连点重复 DELETE；先输入后删除会触发对已删笔记的 `PUT` 404 | `NotesView.vue:299-319`、`437-445`、`221-227` vs `353` |
| 9 | **P2** | 演示时钟冻结使 `created_at/updated_at` 全等于 `09:00:00`，`order_by(updated_at desc)` 在新建笔记之间不确定；`items[0]` 兜底（删除后回落到哪篇）不可预测 | `app/services/note.py:125`、`app/api/note.py:67-68`、`app/db/base.py:23-30` |
| 10 | **P2** | 列表 `per_page=30` 固定且前端不传 `page`、无分页 UI：97 篇存活时只能看到 30 篇，删除后"笔记去哪了"的困惑会放大 | `app/services/note.py:98-127`（`105,125`）、`frontend/src/api/notes.js:10-12` |

> 补充（不计入 10 条）：`app/services/note.py:109-121` 的 `tag` 参数同时承担"笔记本名"与"标签名"两种语义，而 `counts_by_tag`（`151-168`）只统计笔记本 —— chips 的计数与筛选口径存在漂移风险，属既有设计妥协，与本 bug 无关。

---

## 7. 给产品的决策点（一句话各一条）

1. 删除笔记后要不要给「撤销 / 回收站」？（涉及新增接口，非本 bug 必需，但能一次性消掉"误删就找不回"的投诉）
2. 「已删除的笔记再点删除」用户应该看到什么：静默成功（推荐）还是"该笔记已被删除"提示？
3. 演示站主角笔记已被删，是否需要我（或运维）先把 `id=1` 的 `deleted_at` 复位，再做代码修复？
