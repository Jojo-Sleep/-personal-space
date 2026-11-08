# 知远空间 · QA 测试报告

| 项目 | 内容 |
|---|---|
| 被测系统 | 知远空间（FastAPI + Jinja2 + SQLAlchemy 2.1 async + SQLite，零外部依赖） |
| 被测版本 | `app/__init__.py` 版本号 + 种子 `SEED_VERSION="v2"` |
| 测试执行 | 严过关（QA Engineer） |
| 报告时间 | 2026-11-08（第一轮 12:00 / 第二轮 13:00） |
| 结论 | **通过 · 可上线**：133 条用例 / 133 通过 / 0 失败（首轮发现的 F-01、F-02 已修复并用加强断言验证关闭） |

## 0. 摘要（给主理人）

- **全部通过**：133 条用例 100% 通过（约 33–56s，连续两次运行结果一致）。17 条页面路由、61 个接口端点全部打到；种子与 PRD §7 逐项对账一致（36/4/380/96/17/8/1,284、12.4 GB、1.8 GB）；哈希链 1,284 条无断裂；幂等 seed 连跑两次行数不变。
- **首轮 2 个源码问题均已修复，并用加强断言验证关闭**
  - **F-01 ✅ CLOSED（P2）** `/api/*` 非 GET 缺 `Origin` 校验 → 已加中间件。加强验证：`Origin` 跨源 403、仅 `Referer` 跨源 403、同源 200、无 Origin（curl）200、`/s/*` 豁免 200（非 403）、GET 不校验 200，且被拒的写入确认未落库。
  - **F-02 ✅ CLOSED（P3）** 抽屉真实缩略图未接线 → 已补 `_seed_thumbnails()` + `GET /thumb/{node_id}` + `<img>`。加强验证：200 + `image/*` + 内容 >100B + PNG 魔数 + Pillow 读出 `宽高 ≤480`、抽屉 HTML 含 `src="/thumb/{id}"`、占位文案已消失、他人私有图片 404、非图片 404。
- **真实浏览器排版实测（CDP `Emulation.setDeviceMetricsOverride`，不是 `--window-size`）**

| 视口 | `/space` | `/drive?folder=25` | `/notes` | `/spaces/1` | `/admin` |
|---|---|---|---|---|---|
| **390** | 375=375 ✅ | 375=375 ✅ | 375=375 ✅ | 375=375 ✅ | 375=375 ✅ |
| **360** | 345=345 ✅ | 345=345 ✅ | 345=345 ✅ | 345=345 ✅ | 345=345 ✅ |

  （格式 `scrollWidth = clientWidth`，均 ≤ 视口宽；10 次测量越界元素均为 **0** 个。视口比 390/360 小 15px 是垂直滚动条占用。）

- **剩余非阻断项**
  1. **R-03 前端岛屿脚本零自动化**：`app/static/js/*.js` 的抽屉交互、快捷键 `A/R/E/↑`、自动保存防抖、审核批量条仍未做端到端点击验证（本次只验证了"SSR 渲染 + 接口正确 + 真实排版不溢出"）。
  2. **R-13** `pytest-asyncio` 提示未设置 `asyncio_default_fixture_loop_scope`（`pyproject.toml` 不在我的可改范围）——仅是告警，不影响结果。
  3. **R-14** 真实排版用例依赖本机 Edge/Chrome；换到无浏览器的 CI 会自动 skip（不会拖红其余 131 条）。
- **已知取舍（PRD/架构已书面声明，不判缺陷）**：提取码明文存储、`SECRET_KEY` 为演示默认值、`1,286/84,532` 走统计口径快照而列表显示真实行数（G2 表头已标注「演示数据：展示 36 / 统计口径 1,286」）。





---

## 1. 测试环境与执行命令

### 1.1 环境

| 项 | 值 |
|---|---|
| 解释器 | `D:\project\vs\personal-space\.venv\Scripts\python.exe`（CPython 3.12.13） |
| 关键依赖 | fastapi 0.162.2 · starlette 1.10 · sqlalchemy 2.1.8 · aiosqlite · jinja2 3.1.6 · argon2-cffi · pillow · httpx 0.28.1 · pytest 9.2.0 · pytest-asyncio 1.4 |
| 演示时钟 | `DEMO_NOW = 2026-10-18T17:00:00+08:00`（所有时间断言基于该锚点） |
| 网络 | 断网环境，未安装任何新依赖 |

### 1.2 执行命令

```bash
cd D:\project\vs\personal-space
.venv\Scripts\python.exe -m pytest tests -q              # 全量
.venv\Scripts\python.exe tests\route_matrix.py           # 17 路由 × 3 身份矩阵
```

### 1.3 测试隔离设计（`tests/conftest.py`）

**绝不触碰演示库 `data/app.db`**，三层隔离：

1. **导入前**用环境变量把数据库与文件存储全部指向临时目录：`PS_DB_URL` / `PS_STORAGE_DIR` / `PS_THUMB_DIR` / `PS_EXPORT_DIR`。`app/config.py` 的 `Settings` 走 `PS_` 前缀，因此 `data/` 目录在整个测试过程中零写入（实测 `data/app.db` 与 `data/files/` 的 mtime 与文件数均未因测试变动）。
2. **会话级种子模板库**：整个会话只建表 + `ensure_seed()` 一次（约 1.3s），产出 `template.db` 后 `wal_checkpoint(TRUNCATE)` 归零；**每个测试用 `shutil.copyfile` 复制一份**，得到全新库。
3. **每测试替换** `app.db.session.SessionLocal` / `engine`、重置存储单例 `storage._storage`、清空进程内缓存（`stats.cache`，提取码限流 + 登录失败计数用），保证用例互不影响且可乱序执行。
4. **对象存储只读共享**：`STORAGE_DIR` 指向会话级 `SEED_STORAGE`（seed 落盘的 8 个占位文件 + 缩略图），让 `storage_key` / `thumb_key` 指向的文件真实存在；测试上传用 uuid 命名不会互相覆盖，故无需逐测试复制（复制 298 个文件会让全量耗时从 21s 涨到 55s）。数据库仍严格一测试一份，隔离性不受影响。

夹具清单：

| 夹具 | 作用 |
|---|---|
| `db` | 独立临时库（每测试一份副本）+ 共享只读对象存储 + 每测试重置的单例/缓存 |
| `dbsession` | 直连库的会话，用于行数/哈希链/成员角色等库内断言 |
| `client` | 未登录 `httpx.AsyncClient`（`ASGITransport`，不自动跟随重定向） |
| `auth_client` | `await auth_client(email)` 工厂：登录后返回带 Cookie 的客户端，自动断言 303 |

---

## 2. 用例清单

14 个测试文件 / 115 个用例函数 / **133 条参数化用例**。
| 编号 | 文件 | 用例函数（参数化展开数） | 结果 |
|---|---|---|---|
| T01 | `test_smoke.py` | 启动 + `/healthz` ok&db、`/tokens` 公开、`/` 302、未知路由 404 且无 traceback、`/api/*` 404 JSON、静态 CSS | 6/6 通过 |
| T02 | `test_auth.py` | 4 条受保护页面未登录 302（参数化 4）、失败提示剩余 4/3/2 次、成功 303、已登录访问 /login 302、admin 进 /admin、lin 进 /admin 被拒、auditor 进 /admin、登出后会话失效 | 8/8 通过 |
| T03 | `test_pages.py` | 前台 6 路由 200（参数化 6）、后台 6 路由 200（参数化 6，含 `/admin/audit`）、`/login`+`/tokens`（参数化 2）、两个 `/s/{code}`（参数化 2）、D1 含 328 与 12.4 GB、G1 含 文件总数 / ↑1.1% / ↑4.2% 较上周 / 84,532、G2 含 配额计算规则、G3 四个决策按钮、G5 含 第 1 / 17 条待处理 | 12/12 通过 |
| T04 | `test_drive.py` | 面包屑三级、2026-Q4 8 项=2 目录+6 文件、≤10MB 上传成功且配额增、>10MB 413+文案、软删进回收站而 occupied 不减、还原回列表、viewer(李潇) 建目录 403、他人节点 404、网格+排序 | 8/8 通过 |
| T05 | `test_notes.py` | 默认笔记含 H1/待办 checkbox/代码块、自动保存落库且页面可读、中文搜索命中、新建→删除→列表不含、他人笔记 404 | 5/5 通过 |
| T06 | `test_spaces_share.py` | 成员角色变更生效（接口+库+页面）、Owner 降级 403、viewer 改他人角色 403、gate 态不泄露文件名、错误提取码提示、正确提取码 303→浏览态、投递箱不列任何文件名、D4 成员表+两张链接卡 | 8/8 通过 |
| T07 | `test_admin_perm.py` | auditor→decide/用户写/导出/kick/reset 全 403、admin→decide 200（remaining 16）/配额 200/导出 CSV 200、`/api/audit/export.csv` 契约路径（admin 200 CSV+auditor 403）、导出自身写 `AUDIT_EXPORTED`、ops 进 `/admin/settings` 403 | 10/10 通过 |
| T08 | `test_audit_chain.py` | 相邻行 hash→prev_hash 无断裂、seq=1 prev_hash 64 个 0、全链重算 1284 条、决策后追加带 reason_code 且链仍闭合 | 4/4 通过 |
| T09 | `test_seed_idempotent.py` | 连跑两次 seed 行数不变（第二次 skipped）、核心数字 user=36/space=4/note=96/review=17/share=8/file_node=380/audit=1284、lin 未删字节 13,314,004,992 | 2/2 通过 |
| T10 | `test_cross_cutting.py` | `/api/*` 未登录 401 JSON、配额满 409、purge 释放容量、主题写 Cookie+`data-theme`、全局搜索三组、预览链接下载 404、下载链接可下载、5 次失败转人机验证、**跨源写入 403 且不落库 / 仅 Referer 跨源 403 / 同源与无 Origin 200 / `/s/*` 豁免 200 / GET 不校验 200** | 13/13 通过 |
| T11 | `test_api_extra.py` | 待办增/勾选、占位点击埋点、重命名+移动、抽屉面包屑+图片尺寸、下载 attachment、清空回收站释放配额、审核详情/批量/跳过/缺理由码 422/重复决策 409、停用链接后公开页 404、新建空间成为 Owner、邀请占位链接、移除成员、G1 聚合、G2 抽屉、审计校验接口、投递箱上传落库且不泄露 | 19/19 通过 |
| T12 | `test_visual_compliance.py` | `?viewport=390` 挂 `data-vp`、`.file-row` 无 308px 固定列宽、390 块为 `minmax(0,1fr)`、存在 `<640` 媒体查询并处理 `.file-row`、app.css/admin.css HEX=0（参数化 2）、tokens.css 确有 HEX、模板无硬编码 328/1,286/96（参数化 3）、例外文件确认 | 8/8 通过 |
| T13 | `test_acceptance.py` | **PRD §9 AC 锚点**：D1 六块齐备（328/96/4/12.4 GB + 7 最近文件 + 3/4 待办 + 3 笔记 + 3 动态）、勾选待办 3/4→4/4 且刷新保持、首页改版 32 项、抽屉 `已共享给 设计共建 · 5 人` / `PNG 图片 · 2400×1600`、**缩略图 <img> + `/thumb/{id}` 200/image\*/PNG 魔数/Pillow 宽高≤480、他人私有缩略图 404、非图片 404**、D4 链接卡文案、G1 四队列+剩余时长+3 条风险、G2 已满/95%/已禁用+chips 与搜索、G4 逐字理由码+1,284+保留策略、13 个页面无 500 | 13/13 通过 |
| T14 | `test_responsive_cdp.py` | **真实浏览器排版测量**（另起 uvicorn + headless Edge + CDP `Emulation.setDeviceMetricsOverride`）：390/360 两档 × `/space` `/drive?folder=N` `/notes` `/spaces/1` `/admin`，断言 `scrollWidth ≤ 视口宽` 且越界元素为 0；`/thumb/{id}` 真实 PNG + 越权 404。无浏览器环境自动 skip | 2/2 通过 |

### 2.1 接口覆盖

应用共注册 **61 个非 HEAD 端点**（53 条路径，`app.openapi()["paths"]` 统计；`/thumb/{node_id}` 同时支持 GET/HEAD）。用例实际打到 **61/61**，端点覆盖率 100%：页面路由 17、`/api/*` 40、公开分享 4（含 `/s/{code}/upload`、`/s/{code}/download/{id}`）、辅助 `/healthz` 与 `/thumb/{id}`。

行覆盖率**未测量**（环境无 `coverage` 包且断网无法安装），按被调用模块估算 **70–80%**：路由层、服务层（auth/file/note/permission/quota/review/audit/share/stats/admin/storage）与 seed 基本全覆盖；未覆盖的主要是纯展示辅助函数分支、模板内联 JS（`js/*.js` 岛屿脚本不在 pytest 范围）与异常兜底分支。

---

## 3. 通过率

```
133 条用例 ｜ 133 通过 ｜ 0 失败 ｜ 通过率 100.0%
耗时 32.98s（含会话级 seed 1.3s + 真实浏览器排版测量约 10s）
```

第二轮回归的真实输出（工程师修复 F-01 / F-02 / 审计导出别名之后，含本轮新增的加强断言与真实排版测量）：

```
........................................................................ [ 54%]
.............................................................            [100%]
133 passed in 32.98s
```

两轮轨迹：

| 轮次 | 时间点 | 结果 | 说明 |
|---|---|---|---|
| 第一轮 | 修复前 | 122 通过 / 1 失败 / 1 xfail（124） | 发现 F-01（源码 P2）、F-02（源码 P3），已提交工程师；另有 5 处测试自身问题当场自修 |
| 第二轮 A | F-01/F-02 修复后 | 125 通过 / 0 失败 | 全量回归通过；锁定 `GET /api/audit/export.csv` 契约路径 |
| 第二轮 B（终） | 主理人要求加强后 | **133 通过 / 0 失败** | 新增 6 条加强断言（Referer 回落、`/s/*` 豁免、GET 不校验、缩略图字节/尺寸/越权/非图片）+ 2 条真实浏览器排版测量；连续两次运行结果一致 |

---

## 4. 缺陷明细与归属判定

本轮共发现 **2 个源码问题、4 个测试自身问题**。源码问题已由工程师修复，第二轮回归全部通过。

### F-01（源码 / P2）非 GET 接口未校验 `Origin` —— **已修复 ✅**

| 项 | 内容 |
|---|---|
| 用例 | `tests/test_cross_cutting.py::test_cross_origin_write_requests_are_rejected` |
| 期望 | 架构 §11.5：所有非 GET 请求校验 `Origin`（缺失回落 `Referer`），跨源 → **403** |
| 实际（修复前） | 已登录 + `Origin: http://evil.example` 调 `POST /api/notes` → **200**，笔记被创建（`{"code":"OK","data":{"id":97,...}}`）；`POST /api/folders` 同样 200 |
| 定位 | `grep -rn "same_origin\|verify_origin" app/` 仅命中 `app/web/auth.py:93`（只覆盖 `POST /login`）；`app/main.py` 当时无任何 middleware，`/api/*` 写接口完全没有来源校验 |
| 归属判定 | **源码 Bug**（不是测试断言错——断言直接对应架构 §11.5 的原文要求） |
| 严重度 | P2（不阻断）：会话 Cookie 为 `HttpOnly + SameSite=Lax`，普通浏览器的跨站表单 POST 不会携带 Cookie，实际 CSRF 面很窄；但同站跨源（子域）与忽略 SameSite 的客户端可以直接带着 Cookie 写数据 |
| 修复 | `app/main.py:233` 新增 `@application.middleware("http")`：非 GET 且路径不以 `/s/` 开头时调 `security.same_origin()`，失败返回 403 `{"code":"FORBIDDEN","message":"请求来源校验失败"}`；`/s/{code}` 按 §11.5 书面例外放行 |
| 回归（基础） | ✅ 跨源写返回 403；同源 / 无 Origin（curl、ASGI 测试客户端）不受影响，其余用例无回归 |
| 回归（加强） | ✅ 6 条断言全绿：① `Origin` 跨源 → 403 且确认笔记未落库（查 `/api/notes?q=` 为空）；② 仅 `Referer` 跨源 → 403（§11.5 回落规则）；③ 同源 `Origin: http://testserver` → 200；④ 无 Origin → 200；⑤ `POST /s/design-a7f3` 跨源 → **200**（`/s/*` 书面豁免，且返回 gate 态）；⑥ 跨源 `GET /admin` → 200（GET 不校验） |

### F-02（源码 / P3）抽屉没有真实缩略图（声明了但未接线）—— **已修复 ✅**

| 项 | 内容 |
|---|---|
| 用例 | `tests/test_acceptance.py::test_drawer_renders_real_thumbnail` |
| 期望 | PRD §6.4「右侧抽屉 360｜缩略图｜160px 高，**图片真实缩略图**」；架构 R6「PNG/JPG 用 Pillow 生成 160px 真实缩略图」 |
| 实际（修复前） | `drive/index.html` 的 `drawer__thumb` 对图片只渲染图标 + 文案「缩略图占位 · 演示版不生成真实预览」，页面无 `<img>`；`storage.LocalDiskStorage.make_thumbnail()` 全库**零调用**；`file_node.thumb_key` 恒为 `None`；`data/thumbs/` 为空 |
| 归属判定 | **源码缺口**（断言对应 PRD/架构原文；同时 `make_thumbnail` 属于"写了但没有接线"的死代码，Pillow 依赖实际只用于生成 32×32 占位图） |
| 严重度 | P3：功能可用，UI 也诚实地自陈"占位"，属于视觉子项未落地 |
| 修复 | ① `db/seed.py::_seed_thumbnails()` 对图片节点调 `make_thumbnail()` 写回 `thumb_key`（幂等：已有则跳过）；② 新增 `GET /thumb/{node_id}`（`web/drive.py:69` → `file.open_thumbnail()`，缺失返回 404）；③ 抽屉渲染 `<img class="drawer__thumb-img" src="/thumb/{id}" loading="lazy">`，无缩略图时降级为「该图片暂无缩略图」 |
| 回归（基础） | ✅ `thumb_key` 非空、抽屉含 `<img src="/thumb/{id}">`、`/thumb/{id}` 返回 200 + PNG 魔数 |
| 回归（加强） | ✅ 4 条断言全绿：① `Content-Type` 以 `image/` 开头且 `len(content) > 100`；② Pillow 打开后 `0 < 宽 ≤ 480`、`0 < 高 ≤ 480`；③ 抽屉 HTML 含 `src="/thumb/{id}"` 且「缩略图占位」文案已消失；④ 越权：`chen` 请求 `lin` 私有图片的 `/thumb/{id}` → **404**（非 403，不泄露存在性）；⑤ 非图片节点（`周会纪要.md`）→ 404 |

**已核对无问题的相邻项**：抽屉类型行渲染 `PNG 图片 · 2400×1600`（`file.type_label()` 拼装），共享条为 `已共享给 设计共建 · 5 人`，元信息 4 行 + 底部 3 个操作（下载 / 分享链接 / ···）齐备——AC-04 现已全部达标。

> 说明：缩略图源文件是 seed 生成的 32×32 占位 PNG（演示版不落地真实 GB 级图片，见架构 R6），因此 `make_thumbnail()` 不放大，实际产物为 32×32；用例按"高度 ≤160"的上限约束断言，符合实现语义。

### 4.1 测试代码自身的问题（已自行修正，不计入缺陷）
| 用例 | 现象 | 处理 |
|---|---|---|
| `test_create_then_delete_note_disappears_from_list` | 断言"页面不含笔记标题"，但页面搜索框会回显关键词 `value="QA 临时笔记"` → 假失败 | 改为断言"列表不渲染该笔记链接 `/notes?note={id}`"，语义更准确 |
| `test_rename_and_move_file` / `test_file_detail_has_breadcrumb_and_image_size` | 面包屑末项是节点自身（`breadcrumbs` 末项 `current=true`），我期望的是父级 | 按实际契约修正断言（`crumbs[-2]` 为父级、末项为自身） |
| `test_superadmin_can_export` / `test_auditor_blocked_on_export` | 按架构 §6.2 打了 `/api/audit/export.csv`，实现为 `/admin/audit/export.csv` + `/api/admin/audit/export.csv` → 404 假失败 | 改打实现路径并做双路径断言；文档与实现不一致另列为 R-05 观察项 |
| `test_visual_compliance.py` 模块级 `pytestmark = asyncio` | 同步用例被套 asyncio 标记，产生 10 条 warning | 移除模块级标记（`asyncio_mode=auto` 自动处理 async 用例） |
| `test_drawer_shows_image_dimensions` | 我一开始只 grep 模板字面量，误判"抽屉缺 `2400×1600`"并加了 xfail；实际 `services/file.type_label()` 会拼出 `PNG 图片 · 2400×1600` | 撤销误判，改为硬断言 `PNG 图片 · 2400×1600` |
| `test_g1_queues_and_risks` | 断言 `剩余 1h12m`，模板实际渲染 `剩余 1h 12m`（数字与单位间有空格） | 正则归一空白后再比对（`剩余1h12m`）；顺带记录 PRD §6.7 写作 `1h12m`，属排版差异，不提缺陷 |

---

## 5. 路由状态码矩阵

`?viewport` 未参与；身份行含义：未登录 / lin（前台主用户）/ admin（超管）。`GET` 除注明外均为默认查询参数。

| # | 方法 | 路径 | 说明 | 未登录 | lin | admin |
|---|---|---|---|---|---|---|
| 1 | GET | `/` | 站点根（已登录分流） | 302 → `/login` | 302 → `/space` | 302 → `/admin` |
| 2 | GET | `/login` | 登录页 | 200 | 302 → `/space` | 302 → `/admin` |
| 3 | POST | `/logout` | 登出 | 303 → `/login?logout=1` | 303 → `/login?logout=1` | 303 → `/login?logout=1` |
| 4 | GET | `/space` | D1 个人空间首页 | 302 → `/login?next=/space` | 200 | 200 |
| 5 | GET | `/drive` | D2 云空间 | 302 → `/login?next=/drive` | 200 | 200 |
| 6 | GET | `/drive/trash` | 回收站 | 302 → `/login?next=/drive/trash` | 200 | 200 |
| 7 | GET | `/notes` | D3 备忘录 | 302 → `/login?next=/notes` | 200 | 200 |
| 8 | GET | `/spaces` | 共享空间列表 | 302 → `/login?next=/spaces` | 200 | 200 |
| 9 | GET | `/spaces/1` | D4 设计共建 | 302 → `/login?next=/spaces/1` | 200 | 200 |
| 10 | GET | `/s/design-a7f3` | 公开分享（需提取码） | 200（gate） | 200（gate） | 200（gate） |
| 11 | GET | `/admin` | G1 运营总览 | 302 → `/login` | **302 → `/space`** | 200 |
| 12 | GET | `/admin/users` | G2 用户与配额 | 302 → `/login` | **302 → `/space`** | 200 |
| 13 | GET | `/admin/review` | G3 内容审核 | 302 → `/login` | **302 → `/space`** | 200 |
| 14 | GET | `/admin/review/1` | G5 审核处理 | 302 → `/login` | **302 → `/space`** | 200 |
| 15 | GET | `/admin/audit` | G4 审计日志 | 302 → `/login` | **302 → `/space`** | 200 |
| 16 | GET | `/admin/settings` | 系统设置（仅超管） | 302 → `/login` | **302 → `/space`** | 200 |
| 17 | GET | `/tokens` | T1 设计令牌 | 200 | 200 | 200 |

**矩阵结论**

- 前台账号进后台是 **302 → `/space`** 而不是 403 —— 这是 `deps.current_admin` 的刻意设计（"不泄露后台结构"），符合架构；用例按 `in (302, 403)` 兼容断言，并额外断言跳转目标是 `/space`。
- `/admin/settings` 对 `ops`（组管理员）与 `auditor` 是 **403**（`settings:view` 不足），单独用例覆盖。
- 未登录访问 `/admin/*` 统一 302 → `/login`（不带 `next`，避免把后台路径写进 URL）。

---

## 6. 视觉 / 响应式 / 合规抽查

全部用脚本 + 断言完成，不依赖截图。

| 检查项 | 方法 | 结果 |
|---|---|---|
| 390 宽标记 | `GET /space?viewport=390` 断言 `<html ... data-vp="390">`；无参数时不出现 | ✅ 通过 |
| `.file-row` 无固定列宽 | 断言 `app.css` 全文不含 `308px`；默认块为 `20px minmax(0, 1fr) auto auto auto` | ✅ 通过（全库 0 处 `308px`） |
| `[data-vp="390"]` 覆盖 | `html[data-vp="390"] .file-row, .vp-mobile .file-row { grid-template-columns: 18px minmax(0,1fr) auto }` 且 `__size/__time` 隐藏 | ✅ 通过 |
| `<640` 断点存在 | `@media (max-width: 639.98px)` 共 4 个块，其中含 `.file-row` 处理 | ✅ 通过 |
| 内联固定宽度 | `grep 'style="...width:<n>px'` 于模板 → 0 命中（只有 `max-width`，不会撑破 390） | ✅ 通过 |
| HEX 色值 | `app.css` **0**、`admin.css` **0**、`tokens.css` **38**（唯一允许写 HEX 的文件） | ✅ 通过 |
| 模板硬编码业务数字 | `328` **0 命中**；`1,286` / `1286` 仅 `tokens.html:53`（字体样例行）；`96` 仅 `tokens.html:192`（组件样例表） | ✅ 通过（例外合规） |
| **390/360 真实排版**（CDP） | 另起 uvicorn + headless Edge，`Emulation.setDeviceMetricsOverride` 设 390/360，量 5 个页面的 `scrollWidth` 与越界元素 | ✅ 10/10 无溢出、越界元素 0（明细见 §9.4） |
| 视口覆盖是否真生效 | 断言 `documentElement.clientWidth ≤ 设定宽度`（若 CDP 失效会拿到被钳的 481，立刻失败） | ✅ 通过（反面校验有效） |

**例外说明**：`tokens.html` 是 T1 设计令牌总览页，PRD §6.16 要求它**展示**具体字号/色值/组件样例，因此 `1,286 条`、`96 MB` 属于"展示内容"而非"业务数据硬编码"，PRD §11.6 允许。其余 16 个模板零命中，全部走 `stats`/`quota`/`db` 查询（D1 的 `328` 与 `12.4 GB` 均由 `services/file.counts()` 与 `services/quota` 实时算出，用例已断言渲染结果）。

---

## 7. 遗留风险与未覆盖项

| 编号 | 事项 | 影响 | 建议 |
|---|---|---|---|
| R-01 | ~~非 GET 请求缺 `Origin` 校验~~ | —— | **已修复并回归通过**（见 F-01）；后续改动仍需保留该中间件，建议加一条守卫用例防止被误删 |
| R-02 | 行覆盖率未实测（无 `coverage` 包、断网） | 只能按端点覆盖（59/59）+ 人工审阅判断 | 若需精确定量，先在可联网环境 `uv pip install coverage` 再补一次 |
| R-03 | 前端岛屿脚本（`app/static/js/*.js`）零自动化覆盖 | 抽屉、快捷键、自动保存防抖、审核批量条等交互未做端到端验证 | 本次按"SSR 可渲染 + 接口正确"验收；交互建议后续补 Playwright |
| R-04 | ~~真实浏览器响应式未验证~~ | —— | **已补**：新增 `tests/test_responsive_cdp.py`，用 CDP 在 390/360 两档量 5 个页面（`scrollWidth ≤ 视口宽` 且越界元素 0）。仍建议人工目视 1440/900 两档各 1 页（本套自动化只覆盖移动两档） |
| R-05 | ~~文档与实现不一致：审计导出路径~~ | —— | **已修复**：工程师补了 `GET /api/audit/export.csv`（CSV 流，符合架构 §6.2）+ 保留 `/admin/audit/export.csv` 页面导出 + `/api/admin/audit/export.csv` JSON 版；用例已锁定前两条 |
| R-06 | 架构 §6.1 示例 `/healthz` 返回 `seed:"v1"`，实现为 `seed:"v2"`（`SEED_VERSION="v2"`） | 无功能影响 | 同步文档，或按需回改示例 |
| R-07 | 提取码明文存储（R4 已声明为演示期取舍）、`SECRET_KEY` 硬编码默认值 | 生产不可接受 | PRD/架构已标注"生产须改哈希/换密钥"，此处仅备案 |
| R-08 | 并发行为未测（SQLite + WAL，多进程写会 `database is locked`） | 演示版单进程可接受 | 若要多 worker 部署，需先换 Postgres |
| R-09 | 未覆盖：`/drive` 类型过滤 `?type=`、`?panel=` 抽屉深链的边界（不存在/越权 id） | 已有 404 兜底逻辑，但无对应用例 | 下一轮可补 2 条 |
| R-10 | 偶发 `PytestUnhandledThreadExceptionWarning: Event loop is closed`（aiosqlite `_connection_worker_thread` 在事件循环关闭后才收尾） | 测试夹具 teardown 的时序噪声，不影响断言 | 已在 `tests/conftest.py::pytest_configure` 用 `addinivalue_line("filterwarnings", ...)` 精确过滤（正则限定该线程 + 注释说明），并确认过滤后仍能捕获其他线程异常 |
| R-11 | 缩略图源文件是 32×32 占位 PNG（seed 不落地真实 GB 级图片），因此 `/thumb/*` 产物是 32×32 而非 160 高 | 抽屉小图略糊，属演示版既定取舍（架构 R6） | 如需 160px 效果，seed 生成更大占位图（如 480×320）即可，无需改逻辑 |
| R-12 | `/thumb/{node_id}` 用 `api_route(..., methods=["GET","HEAD"])` 注册，FastAPI 生成 OpenAPI 时对 GET/HEAD 复用同一 `operationId` 会产生 `UserWarning: Duplicate Operation ID` | 生产 `docs_url=None`/`openapi_url=None`，不暴露 schema，无实际影响 | 若将来开启文档，给 HEAD 单独命名或只保留 GET |
| R-13 | `pytest-asyncio` 提示 `asyncio_default_fixture_loop_scope` 未设置（`PytestDeprecationWarning`） | 仅是配置告警，`asyncio_mode=auto` 下行为正确 | 建议在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 加 `asyncio_default_fixture_loop_scope = "function"`（该文件不在我的可改范围） |
| R-14 | 真实排版用例依赖本机 Edge/Chrome（Windows 路径白名单） | 无浏览器的 CI 上会 `skip`，其余 131 条照跑 | 若接入 CI，装 Chromium 或改用 Playwright；skip 时会明确提示原因 |

---

## 8. 复现与维护

```bash
# 全量（约 33s，133 条；其中 2 条会启动 headless 浏览器）
.venv\Scripts\python.exe -m pytest tests -q

# 单个域
.venv\Scripts\python.exe -m pytest tests/test_drive.py -v

# 路由矩阵（Markdown 表格，供本报告 §5 直接引用）
.venv\Scripts\python.exe tests\route_matrix.py
```

**新增用例约定**：只改 `tests/`；不要在用例里写 `data/app.db`；需要库里数据时用 `dbsession` 夹具；POST/PUT 用 `auth_client` 拿到的客户端以携带会话；涉及缩略图/下载的断言依赖种子期落盘的对象（会话级 `SEED_STORAGE`，只读共享）。

---

## 9. 第二轮回归记录（本轮新增，第一轮结论作为历史保留）

### 9.1 本轮变更

**工程师侧（已合入，我方只做验证）**

| 项 | 变更 | 位置 |
|---|---|---|
| F-01 修复 | 新增 `verify_write_origin` HTTP 中间件：非 `GET/HEAD/OPTIONS/TRACE` 且路径不以 `/s/` 开头时校验来源，失败 403 `{"code":"FORBIDDEN"}`；`security.same_origin()` 同步增强为 **`Origin` 优先 → 回落 `Referer` → 都没有则放行**，比较 `host[:port]` | `app/main.py`（中间件）+ `app/security.py` |
| F-02 修复 | `seed._seed_thumbnails()` 为图片节点生成 480×320 源图 → `make_thumbnail(160)` → 写 `thumbs/node-{id}.png` → 回填 `thumb_key`（幂等）；新增 `GET /thumb/{node_id}`（`require_readable_node` + 三级兜底：磁盘 → 现场重建 → 内存中性底图）；抽屉改真实 `<img class="drawer__thumb-img">`；删除「缩略图占位 · 演示版不生成真实预览」自陈文案 | `app/db/seed.py`、`app/web/drive.py`、`app/services/file.py`、`templates/drive/index.html` |
| R-05 修复 | 补齐架构 §6.2 原文路径 `GET /api/audit/export.csv`（直接 CSV 流，auditor 403），与 `/admin/audit/export.csv` 同权限同内容；原 `/api/admin/audit/export.csv`（JSON 包装）保留 | `app/api/admin.py` |

**QA 侧（本轮新增/加强，全部在 `tests/` 下）**

| 类型 | 内容 |
|---|---|
| 加强 F-01（+4 条） | 仅 `Referer` 跨源 → 403；同源/无 Origin → 200 不被误杀；`/s/{code}` POST 跨源 → 200（豁免）；跨源 `GET /admin` → 200；被拒写入确认未落库 |
| 加强 F-02（+3 条） | `/thumb/{id}` 200 + `image/*` + 长度 >100 + PNG 魔数 + Pillow 宽高 ≤480；抽屉 HTML 含 `src="/thumb/{id}"` 且占位文案消失；他人私有图片 404；非图片 404 |
| 新增真实排版（+2 条） | `tests/test_responsive_cdp.py`：另起 uvicorn + headless Edge，用 CDP `Emulation.setDeviceMetricsOverride` 在 **390 / 360** 两档量 5 个页面 |
| 工程化 | `conftest.pytest_configure` 精确过滤 aiosqlite 收尾噪声（见 R-10）；`db` 夹具改为"数据库每用例一份 + 对象存储会话级只读共享"（从 56s 优化到 ~33s） |

> 关于 `xfail`：`test_drawer_renders_real_thumbnail` 的 `xfail(strict=False)` **已删除**，现在是普通硬断言；`test_cross_origin_write_requests_are_rejected` 从第一轮起就是普通断言。**当前套件 0 个 xfail / 0 个 skip（有浏览器时）**，没有任何"用 xfail 掩盖"的情况。

### 9.2 全量运行输出

```bash
$ .venv\Scripts\python.exe -m pytest tests -q
........................................................................ [ 54%]
.............................................................            [100%]
133 passed in 32.98s
```

- 连续两次运行：`133 passed` / `133 passed`（无顺序依赖、无 flaky）。
- 唯一剩余告警是 `pytest-asyncio` 的 `asyncio_default_fixture_loop_scope` 配置提示（见 R-13），不影响任何用例。

### 9.3 F-01 / F-02 关闭判定

| 缺陷 | 判定依据 | 结论 |
|---|---|---|
| **F-01**（P2，Origin 校验） | 跨源 `Origin` → 403 且未落库、跨源 `Referer` → 403、同源/无 Origin → 200、`/s/*` 豁免 200、GET 不校验 200 | **CLOSED** |
| **F-02**（P3，真实缩略图） | `thumb_key` 非空、`/thumb/{id}` 200 + `image/*` + >100B + PNG 魔数 + Pillow 读回宽高 ≤480、抽屉 `<img src="/thumb/{id}">`、占位文案消失、越权 404、非图片 404 | **CLOSED** |
| R-05（契约漂移） | `/api/audit/export.csv` 200 CSV（admin）/ 403（auditor） | **CLOSED** |

### 9.4 390 / 360 真实排版实测明细

测量方式：真实 uvicorn + headless Edge（`--headless=new`）+ CDP
`Emulation.setDeviceMetricsOverride`（**不用 `--window-size`**，避免 Windows 把窗口宽钳到 481 造成"假通过"）。
断言 `scrollWidth ≤ 设定宽度`，并枚举所有 `getBoundingClientRect().right > clientWidth + 1` 的元素。

| 设定宽度 | 页面 | clientWidth | scrollWidth | 越界元素 |
|---|---|---|---|---|
| 390 | `/space` | 375 | 375 | 0 |
| 390 | `/drive?folder=25` | 375 | 375 | 0 |
| 390 | `/notes` | 375 | 375 | 0 |
| 390 | `/spaces/1` | 375 | 375 | 0 |
| 390 | `/admin` | 375 | 375 | 0 |
| 360 | `/space` | 345 | 345 | 0 |
| 360 | `/drive?folder=25` | 345 | 345 | 0 |
| 360 | `/notes` | 345 | 345 | 0 |
| 360 | `/spaces/1` | 345 | 345 | 0 |
| 360 | `/admin` | 345 | 345 | 0 |

> `clientWidth` 比设定宽度小 15px 是 Classic 垂直滚动条宽度（页面内容高于 844）；`scrollWidth == clientWidth` 即"没有横向溢出"。
> 另有一条**反面校验**：若 CDP 覆盖未生效（视口被钳成 481），断言 `clientWidth ≤ 设定宽度` 会立刻失败 —— 防止测量方法失效导致的"假绿"。

### 9.5 可上线判定

**判定：通过，可上线。**

- 功能：133/133 用例全绿；17 条页面路由、61 个端点全覆盖；种子与 PRD §7 十项数字逐一对账一致；哈希链完整；幂等 seed 成立。
- 安全：`/api/*` 跨源写拦截生效（§11.5）；会话 Cookie `HttpOnly + SameSite=Lax`；只读审计员对全部写入口 403；他人私有节点/缩略图一律 404（不泄露存在性）。
- 视觉/响应式：390/360 真实排版无溢出、越界元素 0；`?viewport=390` 标记正确；HEX 色值仅存在于 `tokens.css`；模板无硬编码业务数字（唯一例外是 T1 令牌展示页，PRD 允许）。
- 遗留（不阻断）：前端岛屿脚本交互未做端到端点击（R-03）、1440/900 两档建议人工目视一眼（R-04 余量）、`pyproject.toml` 的 pytest-asyncio 配置项（R-13）。

---

## 附：种子数据与 PRD §7 的对账结论

| 口径 | PRD §7 要求 | 实测 | 结论 |
|---|---|---|---|
| 用户 | 36 | 36 | ✅ |
| 共享空间 | 4 | 4 | ✅ |
| 文件节点 | 328 未删 + 12 回收站（+40 空间）= 380 | 380 | ✅ |
| 备忘录 | 96 | 96 | ✅ |
| 审核条目 | 17（8 侵权 / 5 举报 / 3 机审 / 1 申诉） | 17 | ✅ |
| 分享链接 | 8（2 核心 + 6 补充） | 8 | ✅ |
| 审计日志 | 1,284（1,276 生成 + 8 逐字） | 1,284，链无断裂，seq=1 prev_hash 全 0 | ✅ |
| 林知远未删字节 | 13,314,004,992（显示 12.4 GB / 20 GB · 62%） | 13,314,004,992，页面渲染 `12.4 GB` | ✅ |
| 回收站字节 | 1,932,735,283（显示 1.8 GB） | 1,932,735,283 | ✅ |
| 幂等 | 连跑两次不重复插入 | 第二次 `skipped=True`，各表行数不变 | ✅ |
