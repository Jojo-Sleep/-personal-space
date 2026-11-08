# 05 · QA 报告：SSR → Vue 3 SPA 全量回归

> 版本：v1.0 · 作者：QA 工程师 严过关
> 被测对象：`知远空间` B7 之后的状态（旧模板 / 岛屿脚本 / `web/` 页面路由已删除）
> **被测提交：`efe8f3e` "feat: 迁移到 Vue 3 SPA，删除 SSR 模板与原生 JS"**（工作树含工程师并行修复的 `seed.py` / `note.py`）
> 设计输入：`docs/04-VUE-MIGRATION.md` §9「测试策略调整」、`docs/01-PRD.md`（AC-01～AC-13）
> 改造前基线：`c1da9a3`（SSR + 原生 JS）；上一版报告：`docs/03-QA-REPORT.md`（133 条用例）
> 结论：**243 条用例全绿**，两轮连跑无 flaky。发现 2 个真实数据回归（已由工程师修复并复验）。

---

## 1. 一句话结论

SPA 改造没有削弱可验证性，只是把「断言页面里有没有某段文案」换成了**三层各司其职**的断言：

| 层 | 验证什么 | 用例数 | 结果 |
|---|---|---|---|
| A · API 契约 | 服务端算出来的数字、文案、权限位是否正确 | **131** | ✅ 131/131 |
| B · SPA 结构 | 页面路由是否统一返回空壳、产物/静态资源/fallback 白名单是否正确 | **106** | ✅ 106/106 |
| D · CDP 真实渲染 | Vue 是否真的挂载、DOM 数量对不对、有没有横向溢出、有无 console.error | **6**（含 17 路由 × 逐页断言） | ✅ 6/6 |
| **合计** | | **243** | **✅ 100%** |

改造前：`109 failed, 22 passed, 2 errors`（16.68s）——那 109 条几乎全在断言
「HTML 里含 328 / 含『通过并还原』」，SPA 之后 `httpx.ASGITransport` 拿到的是空壳，
**不是代码坏了，是断言落错了层**。

---

## 2. 环境

| 项 | 值 |
|---|---|
| OS | Windows 10（Git Bash） |
| Python | 3.12.13（`.venv`） |
| FastAPI / Starlette | 0.162.2 / 1.10.0 |
| SQLAlchemy / httpx | 2.1.8 / 0.28.1 |
| pytest / pytest-asyncio | 9.2.0 / asyncio_mode=auto |
| websockets（CDP 客户端） | 17.4 |
| 浏览器（CDP） | Microsoft Edge（headless=new，`--remote-debugging-port`） |
| Node / Vite 产物 | v22.22.2；`app/static/dist/assets/index-*.js`（带 hash） |
| 数据库 | **每个用例一份临时 SQLite**（`PS_DB_URL` 指向 `tmp_path`），绝不触碰 `data/app.db` |
| 站点进程（CDP） | 另起 `uvicorn`，**随机空闲端口**（不占 8000） |

隔离三层（沿用上一版设计，未改动）：导入前重定向 `PS_*` 环境变量 → 会话级种子模板库
`copyfile` 一份 → 每测试替换 `SessionLocal/engine` + storage 单例 + 清空限流缓存。

---

## 3. 断言分层：每条用例该落在哪一层

这是本轮最重要的一次判断。SPA 之后，同一个「行为」的可观测面变了：

| 改造前可观测 | 改造后去哪了 | 断言迁到 |
|---|---|---|
| Jinja 渲染出的 HTML 文本（328、12.4 GB、会员数 7） | `/api/dashboard` 等 JSON 字段 | A 层（`test_api_contract.py` 等） |
| 服务端 302 分流（未登录→/login、无权限→/space） | 前端路由守卫 + API 401/403 | A 层断 401/403 JSON；D 层断最终渲染页 |
| `?viewport=390` 让服务端注入 `data-vp` | `frontend/index.html` 内联脚本 | D 层在浏览器里断 `document.documentElement.dataset.vp` |
| 「未知路由 404 错误页」 | 服务端只给壳，404 由 `NotFoundView` 渲染 | B 层断 `/nope` → 200 壳；D 层断标题「页面不存在」 |
| `/s/*` POST 免 Origin 校验 | 写路由收进 `/api/share/*`，**豁免取消** | A 层断跨源 403 / 同源 200（见 §6.4） |

---

## 4. 用例清单

| 文件 | 数量 | 职责 |
|---|---|---|
| `test_api_contract.py` | 23 | D1 四卡/7 文件/4 待办 · D3 96 篇+3 勾选框 · D4 4 卡+4 成员+2 链接 · G1/G2/G3/G4 聚合 · 分享四态 |
| `test_acceptance.py` | 14 | PRD §9 的 AC-02/03/04/06/07/08/10/13（全部下沉到 API） |
| `test_api_extra.py` | 17 | 待办增勾 · 占位埋点 · 改名/移动 · 清空回收站 · 审核批量/跳过/理由码/重复决策 · 建空间 · 后台详情 |
| `test_auth.py` | 16 | 失败计数递减 · 5 次 429 人机验证 · `next` 开放重定向防护 · 登出幂等 · bootstrap 主题/Cookie |
| `test_cross_cutting.py` | 16 | 401 · 配额上限 · purge 释放 · 主题 · 全局搜索 · 分享下载流 · CSRF 同源（含投递箱上传） |
| `test_drive.py` | 11 | 面包屑 3 级 · 2026-Q4 = 8 项 · 上传字节一致 · >10MB 413 · 软删/还原 · viewer 403 · 网格排序 |
| `test_spaces_share.py` | 11 | 角色变更 · Owner 不可降级 · viewer 403 · 移除成员 · gate/browse/deliver 三态 · 停用即失效 |
| `test_admin_perm.py` | 10 | 只读审计员决策/改用户/导出/踢人全 403 · 超管同操作 200 · 组管理员无 `settings:view` 能力位 |
| `test_audit_chain.py` | 4 | 哈希链相邻衔接 · 首行 64 个 0 · 全链 1,284 条 · 决策后新增带 `reason_code` 仍闭合 |
| `test_seed_idempotent.py` | 2 | 两次 seed 行数不变 · `user=36/file_node=380/note=96/review=17/audit=1284`、`live_bytes=13,314,004,992` |
| `test_pages.py` | 69 | **17 路由 × 3 身份** = 51 条壳断言（200 + `text/html` + `id="app"` + `#boot` + 3 份 CSS + 入口 JS + `no-cache`）+ 17 条「同一份 index.html」+ 1 条 title |
| `test_spa_build.py` | 18 | 产物存在/带 hash · 3 份 CSS link 顺序 · 无 `localhost:5173` · `/api/nope` 404 JSON · 缺失资源 404 · **dist 改名 → 503 `APP_NOT_BUILT`**（try/finally）· 非 GET 走 405 · 模板/岛屿目录已删 |
| `test_smoke.py` | 6 | `/healthz` · 根路径给壳不再 302 · 未知页给壳 · 静态 CSS · `/thumb` 未登录 401 · favicon 302 |
| `test_visual_compliance.py` | 13 | `.file-row` 无固定列宽 + 390 覆盖块 + <640 断点 · HEX 只允许在 `tokens.css` · **`frontend/src` 不硬编码 328/1,286/96**（剥注释，`TokensView.vue` 是唯一例外）· `spa.css` 不覆盖设计系统类 · 无旧 `/static/js/` 引用 |
| `test_responsive_cdp.py` | 6 | 见 §8 |

`tests/conftest.py` 的 `auth_client` 已改为：
`POST /api/auth/login`（JSON）→ 断言 `status==200` **且** `code=="OK"` **且** `data.ok is True`
（密码错时接口是 200 + `ok:false`，只看状态码会把失败登录当成功）。

---

## 5. 通过率

```
$ .venv\Scripts\python.exe -m pytest tests -q
........................................................................ [ 29%]
........................................................................ [ 59%]
........................................................................ [ 88%]
...........................                                              [100%]
243 passed in 55.75s
```

第二次连跑（防 flaky）：

```
243 passed in 60.55s (0:01:00)
```

- **通过率 243/243 = 100%**，两次结果一致，无 flaky、无 skip。
- 耗时约 56–61s（其中 CDP 用例约 35s，含起 uvicorn + 起 Edge）。
- 改造前基线：`109 failed, 22 passed, 2 errors`（133 条）→ 现在 243 条全绿，
  用例数 +110 条，新增覆盖面见 §7。

---

## 6. 失败明细与归属判定

### 6.1 源码/数据问题（→ 工程师，均已修复并复验）

| # | 现象 | 根因（工程师定位） | 归属 | 状态 |
|---|---|---|---|---|
| S-1 | D1「最近文件」返回 `root_001.jpg / root_008.png / …` 且 `time_text` 全是「刚刚」，7 个具名演示文件被生成式占位文件顶掉 | `_seed_thumbnails()` 用 ORM 赋值写 `thumb_key`，触发 `TimestampMixin.updated_at` 的 `onupdate=app_time`，146 个图片节点的 `updated_at` 被冲成锚点 17:00 | **源码（seed）** | ✅ 已修（改用 `update()` 显式带回原 `updated_at` + 生成式文件 `updated_at` 封顶到「昨天 17:00」），用例转绿 |
| S-2 | `PUT /api/notes/1` 原样回写正文后 `word_count` 从 328 变 306，元信息行显示会跳变 | 种子里主角笔记的 328 是 PRD 锚点，而通用口径对同段正文算出 306；`save_note` 无条件重算 | **源码（note 服务）** | ✅ 已修（正文**未变**时不重算），用例转绿 |

> 这两条都是**断言正确、实现有问题**，按 Smart Routing 判给工程师；修复后我重跑复验。
> S-1 还额外解释了为什么改造前的 SSR 页面看起来"没问题"——旧用例只数了
> `class="file-row"` 出现 7 次，从不校验文件名。

### 6.2 测试自身问题（→ 我自己修，共 6 处，不计入源码缺陷）

| # | 用例 | 问题 | 修法 |
|---|---|---|---|
| T-1 | `test_absolute_css_paths_are_really_served` | 漏写 `async def` | 补上 |
| T-2 | `test_old_share_routes_are_gone` | 翻 `app.routes` 找路由，但本版 FastAPI 把 `include_router` 收成嵌套对象（顶层只有 5 项）→ 假阴性 | 改成**行为**断言：`GET /s/x/download/1` 拿到 HTML 壳、`POST /s/x/upload` 得 405 |
| T-3 | `test_soft_delete_…` | 硬编码 +1000，实际 `b"delete-me"*100` 是 900 字节 | 改用 `len(payload)` |
| T-4 | `test_share_correct_code_opens_browse` | 断言根目录里有「深色模式.png」，实际它在 `2026-Q4/` 子目录里 | 改断言 7 项 + 有目录 + 每项有 `size_text`/`icon` |
| T-5 | `test_css_design_system_is_untouched` | 用字节数阈值（78 KB < 100 KB）误判 | 改用行数（>3,000 行，改造前 4,328） |
| T-6 | `test_all_17_routes_render…` | `/spaces/1` 的 `document.title` 是动态的「设计共建」、`/s/:code` 是「分享链接」或「设计共建 · 只读分享」（有竞争） | 期望值改为可接受集合 |

---

## 7. 路由矩阵（17 条 × 3 身份）

`tests/route_matrix.py` 可直接重跑复现。**关键变化：页面路由一律 200 + 壳，不再有 302。**

### 7.1 页面路由

| # | 路径 | 说明 | anonymous | lin | admin |
|---|---|---|---|---|---|
| 1 | `/` | 站点根（守卫分流） | 200 壳 | 200 壳 | 200 壳 |
| 2 | `/login` | 登录页 | 200 壳 | 200 壳 | 200 壳 |
| 3 | `/space` | D1/M1 个人空间 | 200 壳 | 200 壳 | 200 壳 |
| 4 | `/drive` | D2 云空间 | 200 壳 | 200 壳 | 200 壳 |
| 5 | `/drive/trash` | 回收站 | 200 壳 | 200 壳 | 200 壳 |
| 6 | `/notes` | D3 备忘录 | 200 壳 | 200 壳 | 200 壳 |
| 7 | `/spaces` | 共享空间列表 | 200 壳 | 200 壳 | 200 壳 |
| 8 | `/spaces/1` | D4 设计共建 | 200 壳 | 200 壳 | 200 壳 |
| 9 | `/s/design-a7f3` | 公开分享（提取码） | 200 壳 | 200 壳 | 200 壳 |
| 10 | `/admin` | G1 运营总览 | 200 壳 | 200 壳 | 200 壳 |
| 11 | `/admin/users` | G2 用户与配额 | 200 壳 | 200 壳 | 200 壳 |
| 12 | `/admin/review` | G3 内容审核 | 200 壳 | 200 壳 | 200 壳 |
| 13 | `/admin/review/1` | G5 审核处理 | 200 壳 | 200 壳 | 200 壳 |
| 14 | `/admin/audit` | G4 审计日志 | 200 壳 | 200 壳 | 200 壳 |
| 15 | `/admin/settings` | 系统设置 | 200 壳 | 200 壳 | 200 壳 |
| 16 | `/tokens` | T1 设计令牌 | 200 壳 | 200 壳 | 200 壳 |
| 17 | `/no-such-page` | catch-all → NotFoundView | 200 壳 | 200 壳 | 200 壳 |

### 7.2 接口路由（关键 13 条）

| 路径 | anonymous | lin | admin | 符合预期 |
|---|---|---|---|---|
| `/healthz` | 200 | 200 | 200 | ✅ |
| `/api/bootstrap` | 200 | 200 | 200 | ✅ |
| `/api/dashboard` | 401 | 200 | 200 | ✅ |
| `/api/files` | 401 | 200 | 200 | ✅ |
| `/api/notes` | 401 | 200 | 200 | ✅ |
| `/api/spaces` | 401 | 200 | 200 | ✅ |
| `/api/spaces/1` | 401 | 200 | 200 | ✅ |
| `/api/share/design-a7f3` | 200 | 200 | 200 | ✅ |
| `/api/admin/stats` | 401 | **403** | 200 | ✅ |
| `/api/admin/users` | 401 | 403 | 200 | ✅ |
| `/api/review` | 401 | 403 | 200 | ✅ |
| `/api/audit` | 401 | 403 | 200 | ✅ |
| `/api/does-not-exist` | 404 | 404 | 404 | ✅ |

> `lin` 在后台接口上从「302 跳 /space」变成 **403 JSON**：这是 SPA 必需的语义
> （`fetch` 跟着 302 走会拿到 HTML，前端只能白屏）。前端据此 `router.replace('/space')`。

---

## 8. CDP 真实渲染结果

真实 `uvicorn`（随机端口）+ headless Edge + WebSocket CDP。
`httpx.ASGITransport` 不执行 JS，所以**只有这一层能证明页面真的能用**。

### 8.1 排版：390 / 360 两档不横向溢出

```
 390px  /space          viewport=390  scrollWidth=390  offenders=[]
 390px  /drive          viewport=390  scrollWidth=390  offenders=[]
 390px  /notes          viewport=390  scrollWidth=390  offenders=[]
 390px  /spaces/1       viewport=390  scrollWidth=390  offenders=[]
 390px  /s/design-a7f3  viewport=390  scrollWidth=390  offenders=[]
 390px  /admin          viewport=390  scrollWidth=390  offenders=[]
 360px  （同上 6 页）    viewport=360  scrollWidth=360  offenders=[]
```

反面校验（防「CDP 没生效导致假绿」）：`viewport <= 设定宽度` 全部成立
（Windows 上 `--window-size` 会把窗口钳到 481px，那样量出来的"不溢出"是假的）。

### 8.2 17 条路由逐页渲染

| 路径 | `__APP_READY__` | `#app` innerHTML 长度 | `document.title` | console.error |
|---|---|---|---|---|
| `/space` | ✅ | 24,465 | 我的空间 · 知远空间 | 0 |
| `/login` | ✅ | 4,858 | 登录 · 知远空间 | 0 |
| `/drive` | ✅ | 42,546 | 云空间 · 知远空间 | 0 |
| `/drive/trash` | ✅ | 23,511 | 回收站 · 知远空间 | 0 |
| `/notes` | ✅ | 24,833 | 备忘录 · 知远空间 | 0 |
| `/spaces` | ✅ | 14,273 | 共享空间 · 知远空间 | 0 |
| `/spaces/1` | ✅ | 20,389 | 设计共建 · 知远空间 | 0 |
| `/s/design-a7f3` | ✅ | 2,062 | 分享链接 / 设计共建 · 只读分享 | 0 |
| `/admin` | ✅ | 10,114 | 运营总览 · 知远空间 | 0 |
| `/admin/users` | ✅ | 30,612 | 用户与配额 · 知远空间 | 0 |
| `/admin/review` | ✅ | 18,081 | 内容审核 · 知远空间 | 0 |
| `/admin/review/1` | ✅ | 7,208 | 审核处理 · 知远空间 | 0 |
| `/admin/audit` | ✅ | 104,455 | 审计日志 · 知远空间 | 0 |
| `/admin/settings` | ✅ | 5,553 | 系统设置 · 知远空间 | 0 |
| `/tokens` | ✅ | 13,955 | 设计令牌 · 知远空间 | 0 |
| `/no-such-page` | ✅ | 547 | 页面不存在 · 知远空间 | 0 |

首屏 loading `#boot` 在 17 页全部被移除；未捕获异常 / 未处理 Promise rejection 均为 0
（用 `Page.addScriptToEvaluateOnNewDocument` 注入收集器，跨导航累计）。

### 8.3 关键页 DOM 计数

```json
{"/space":        {"stat_card": 4, "file_row": 7, "nav_item": 5, "tab_item": 4, "todo": 4},
 "/admin":        {"kpi": 4, "bar": 7, "risk": 3},
 "/admin/review": {"chip": 5, "decision": 4}}
```

### 8.4 浏览器内登录

在 `/login` 页面内执行
`fetch('/api/auth/login', {method:'POST', …})` → 返回 `ok:true`、`next:'/space'`、
`displayName:'林知远'`，且浏览器 Cookie 里出现 `zsid`。
这条同时验证了三件事：同源 `fetch` 能过 `verify_write_origin` 中间件、Cookie 正确回写、
登录分流路径正确。

---

## 9. 与改造前的覆盖对比

### 9.1 失去覆盖的能力（及补偿方式）

| 失去的覆盖 | 为什么失去 | 补偿 |
|---|---|---|
| Jinja 模板插值 / 宏 / `ctx()` 组装正确性 | 整层被删除 | A 层直接断言 `services` 算出的值；D 层断言 DOM 数量与标题 |
| 页面级 302 分流（未登录、无后台身份） | 服务端不再跳转 | A 层断 `401/403` JSON；D 层断三种身份下的最终渲染结果 |
| 「HTML 里有某段文案」（如「配额计算规则」「演示数据：展示」） | 文案进了 `.vue` | 文案改为**接口下发**的字段（`quota_rules` 4 条、`retention_note`、`sample_note`），A 层断言这些字段；静态文案由 B 层源码扫描兜底 |
| 服务端 404 错误页（「页面不存在」+ 无 traceback） | 改为前端 `NotFoundView` | B 层断「未知路径返回壳」；D 层断标题与 `#app` 内容 |
| SSR 下的 `data-vp="390"` 注入 | 改为内联脚本 | D 层在浏览器里断 `dataset.vp == '390'`（比字符串匹配强） |
| 表单 POST（`/login`、`/s/{code}`）语义 | 改为 JSON | A 层 `test_auth.py` 覆盖 200/429/422 与 `next` 消毒；D 层覆盖浏览器内 `fetch` 登录 |

### 9.2 新增覆盖（改造前没有）

1. **SPA fallback 白名单**：`/api/*` 打错字必须 404 JSON（而不是 200 的 index.html），
   带扩展名路径不得被 catch-all 吞掉，非 GET 未知路径 405。
2. **产物健康度**：入口 JS 必须带 hash、三份设计系统 CSS 必须是绝对路径且顺序固定、
   全部产物里不得出现 `localhost:5173`、`/static/css/*` 必须真的能 200。
3. **未构建兜底**：`dist/` 缺失时 `GET /` 返回 **503 + `APP_NOT_BUILT`**（try/finally 恢复目录）。
4. **同一份 index.html**：17 条路由响应体逐字节相同 → 禁止任何人偷偷加回 SSR 分支。
5. **安全姿态变化**：`/s/*` 的 Origin 豁免已取消，投递箱上传现在受同源校验
   （跨源 → 403 且不落库、同源 → 200）。改造前这条是"豁免生效"，语义正好相反。
6. **前端不硬编码业务数字**：扫描 `frontend/src`（剥注释）确认 328 / 1,286 / 96 只出现在
   `TokensView.vue`（设计令牌页，允许）。
7. **真实渲染**：`__APP_READY__`、`#app` 长度、`document.title`、console.error 四道闸。

---

## 10. 遗留风险

| # | 风险 | 等级 | 说明 / 建议 |
|---|---|---|---|
| R-1 | 分享页 `document.title` 存在竞争 | **中** | `router.afterEach`（meta.title='分享链接'）与 `ShareView` 自己写标题（'设计共建 · 只读分享'）先后不定：两次连跑分别得到两种结果。对外分享是核心场景，建议统一到 `afterEach` 或 `watchEffect` 单点设置 |
| R-2 | `index.html` 缺 OG / description meta | **中** | 分享链接发到微信/钉钉/邮件时没有标题摘要，社交预览为空白卡片 |
| R-3 | 无 JS / 爬虫环境下全站无内容（软 404） | **中** | `noscript` 只有一句说明；分享页 `/s/{code}` 对外部访客是「必须开 JS」才能看到文件。若要 SEO 或微信预览，需对 `/s/*` 做 prerender 或服务端快照 |
| R-4 | 前端组件层 0 单测 | 中 | 19 个组件 + 自动保存防抖 + `markdown.js` 的 `htmlToMarkdown` 只有黑盒（CDP）与手工覆盖；建议补 vitest 单测（纯函数优先：`format.js`、`markdown.js`、`brand.js`） |
| R-5 | 无视觉回归基线（pixel diff） | 中 | CSS 只靠 5 条结构断言（`.file-row` 无固定列宽、HEX 白名单等），颜色/间距/字号回归抓不到 |
| R-6 | 仅 Edge 一种引擎 | 低 | Firefox / Safari 未验证；Windows 上无 Safari。至少补一次 Firefox headless 冒烟 |
| R-7 | 三份审计导出实现并存 | 低 | `GET /admin/audit/export.csv`（媒体路由）、`GET /api/admin/audit/export.csv`（JSON）、`GET /api/audit/export.csv`（别名）逻辑重复，后续易漂移；建议合并为一份 `_export_response()` |
| R-8 | `pytest-asyncio` 配置未显式化 | 低 | `asyncio_default_fixture_loop_scope` 未设，升级后 fixture 作用域默认值会变；建议在 `pyproject.toml` 里钉死 `function` |
| R-9 | 加载态依赖 JS 计时 | 低 | `#boot` 依赖 `main.js` 移除；若 JS 404（构建产物与 HTML 不一致）用户会永久停在 loading。本次已用「hash 一致性 + 产物存在」两条断言降低概率 |
| R-10 | aiosqlite 线程警告 | 低 | 事件循环关闭后 `call_soon_threadsafe` 的已知噪声，已在 `conftest.pytest_configure` 精确过滤到该线程，不掩盖其他线程异常 |

---

## 11. 上线前必修（Top 3）

1. **R-1 + R-2：分享页对外可用性**——`document.title` 竞争收敛到单点，并补
   `og:title` / `og:description` / `description`。分享是 D4 的核心场景，
   标题抖动 + 无摘要卡是**用户可见**的问题，且改造成本极低。
2. **R-3：无 JS / 爬虫时全站空白**——至少对 `/s/:code` 做 prerender 或服务端快照。
   现在外部访客如果 JS 被拦（企业内网策略、邮件预览、微信内置浏览器旧版）
   完全看不到文件，等于分享功能对一半外部场景失效。
3. **R-4 + R-5：前端测试与视觉回归**——19 个组件、自动保存防抖、Markdown 双向转换
   目前只有黑盒覆盖；再叠加没有截图基线，样式回退只能靠人眼。建议先补
   `format.js` / `markdown.js` 的 vitest 单测（纯函数、当天可完成），再挑 5 个关键页做
   Playwright 截图基线。

---

## 12. 复现命令

```bash
# 全量回归（临时库，不碰 data/app.db）
.venv/Scripts/python.exe -m pytest tests -q

# 只跑真实浏览器（无 Edge 会自动 skip）
.venv/Scripts/python.exe -m pytest tests/test_responsive_cdp.py -q -s

# 路由矩阵（打印 Markdown，可直接贴报告）
.venv/Scripts/python.exe tests/route_matrix.py
```
