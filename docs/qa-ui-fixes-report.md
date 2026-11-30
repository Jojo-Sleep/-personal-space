# 九项 UI 修正 · 独立 QA 验证报告

> 验证人：严过关（QA Engineer）　日期：2026-11-15
> 对象：`docs/12-UI-FIXES-PRD.md` 的 R1~R9（对照 `docs/13-UI-FIXES-DESIGN.md` 的实现口径）
> 基线：`351 passed, 1 failed`（已知数据 red：`tests/test_production_mode.py::test_real_demo_library_is_untouched`）
> 本轮产物：报告 1 份 + 新增用例 `tests/test_ui_fixes.py`（8 条，全 passed）；**未改动任何源码**
> **Round 2 复审（11-15 晚）**：工程师修完两个 P1，本报告已按复审结果更新——结论由「有条件通过」→ **通过**，详见 §9；team-lead 追加的 8 项复验（含"改回旧 CSS 必须变红"的判别性验证 D）见 **§10**；工程师反馈"行尾用例全量偶发红"后的复盘与加固见 **§11**（含一次 `frontend/dist` 产物漂移事故）。

---

## 1. 结论

**通过** —— R1~R9 九项全部达标。Round 1 拦下的两个 P1（R3b 删除线保存后丢失、R5 行尾空白误触即打开）已由工程师修复，本轮用**原始复现路径**重新验过：删除线落库为 `text-decoration:line-through` 且重开仍在；行尾空白命中元素从 `BUTTON.tree-row__name-btn` 变回 `DIV.tree-row`，点目录行尾 24→24 行（不再展开）。剩余问题只有 1 条已知数据 red（与代码无关）与 1 条 P2 数据建议。

一句话版本：**这一轮可以签字了——"看起来是功能、一点就露馅"的 9 处现在都是真功能，两条"看起来对、实际丢/误触"的硬伤也已闭环并有护栏。**

> 状态演变：Round 1 = 有条件通过（7 通过 / 1 部分 / 1 不通过，P1×2）→ Round 2 = **通过**（9/9，P0×0、P1×0）。

---

## 2. 验证方式（怎么验的，不是只跑测试）

1. **静态检查**：`uv run ruff check .` → `All checks passed!`
2. **全量回归**：Round 1 `1 failed, 358 passed, 1 xfailed` → Round 2 `1 failed, 361 passed`（362 collected；唯一红仍是那条已知数据问题）
3. **真实运行形态手测**（关键：不是 ASGI 直连，也不是复述别人的自测）
   - 另起一个 **真实 uvicorn**（`PS_DB_URL`/`PS_STORAGE_DIR`/`PS_THUMB_DIR`/`PS_EXPORT_DIR` 全部指向系统临时目录，启动时自建表 + 幂等 seed）；
   - 用 `tests/static_host.py` 把 `frontend/dist` 当静态站点发出去并把 `/api`、`/thumb` 反代到后端（= 生产分离部署形态，同源 Cookie 与 Origin 校验都成立）；
   - 用 **headless Edge + CDP** 真点：点击一律走 `Input.dispatchMouseEvent`（真实输入通道），键盘走 `Input.dispatchKeyEvent`，输入走 `Input.insertText`；
   - 每条验收都取**三类证据之一**：DOM 文本、几何数字（`getBoundingClientRect`）、接口 JSON。
4. **判别性验证**：临时把测试改成"错误实现"（或把 dist 里那一行 CSS 改回旧值），确认断言会红，再复原（第 5 节，共 4 条）。
5. 全程只读 `data/app.db`，**手测数据全部落在临时库**，跑完即删（第 6 节）。

> 踩过的坑（值得写进团队记忆）：`.tree-row__icon` 是 `<svg>`，`SVGElement` **没有 `click()` 方法**，脚本里 `icon.click()` 会抛 `icon.click is not a function`，现象是"点图标毫无反应"——第一版手测因此误判过一次，换成 `Input.dispatchMouseEvent` 后正常。**这是脚本 bug，不是页面 bug。**

---

## 3. 逐条验收表

| # | 需求 | 状态 | 实测证据 | 备注 |
|---|---|---|---|---|
| **R1** | 首页「新建共享空间」接真弹窗 | ✅ 通过 | 首页 `body.innerText` **不含**「演示版说明」；点按钮 → `.modal-card__title` = `新建共享空间`，字段 `[空间名称, 空间说明, 空间配额]`；名称留空点创建 → toast `请填写空间名称` 且无请求；填名创建 → `location.pathname = /spaces/5`，`document.title = QA临时空间-… · 知远空间`，`.nav-item--active` = `共享空间`，`GET /api/spaces` 卡片数 2→3 且新空间在列表里；`DELETE /api/spaces/5` → 200，卡片数回到 2，无残留 | 与 `/spaces` 页共用同一个 `NewSpaceModal`；跳转是 `router.push`（无整页刷新，`__APP_READY__` 未重新置位） |
| **R2** | 备忘录标签（chips / 增删改 / 新建时选标签 / 详情面板 / 「其他」兜底） | ✅ 通过 | chips = `全部96 / 工作44 / 生活29 / 读书28 / 会议14 / 设计11 / 灵感5`，**逐个点进去（含「加载更多」点到底：全部点 3 次、工作点 1 次）实际条数 96/44/29/28/14/11/5，7 个全部相等**；`untagged=0` 时**没有**「其他」chip，制造 1 篇无标签后 chips 立刻多出「其他」；新建笔记不选标签 → `GET /api/notes?untagged=1` 命中、`tags=[]`、`tag` 表仍 6 行（**没写「其他」这一行**）；弹窗里现场输入「QA探针」回车 → 已选 chip 出现，创建后 `GET /api/notes/98` 的 `tags=["QA探针"]`，页面 `?note=98`；改名「会议」→「例会」：`?tag=例会` 14 条且每条 `tags` 都含「例会」、`?tag=会议` 0 条，chips 同步变「例会」；改回「会议」后 14/0 复原；详情面板下拉加标签 → `PUT {tags}` → `tags=["QA探针","QA临时淘汰"]`；删「QA临时淘汰」→ 确认框 `删除标签「QA临时淘汰」？`（`okLabel=删除标签`，desc「该标签下有 1 篇笔记，删除后笔记本身不会丢…」）→ toast `已删除「QA临时淘汰」，1 篇笔记仍保留其他标签` → 笔记仍 200 存活、`tags=["QA探针"]`、`counts.all` 98 未变 | 后端 4 个接口 + `counts`/`untagged` 均已生效；`counts_by_tag` 仍是笔记本口径 `{96,44,28,24}`（冻结字段未被改坏）。删除确认框用的是「该标签下 N 篇」（`count`），与 `orphan_notes` 的分支文案在删完后由 toast 补，实测两处数字一致、不误导（见 §4 P2-3） |
| **R3a** | 云空间右栏「在线编辑」直达编辑态 | ✅ 通过 | 选中可编辑文件后右栏动作条 = `[在线编辑(btn btn--primary), 预览(btn btn--ghost), 重命名, 删除]`（主次关系符合设计：预览已降为 ghost）；点「在线编辑」→ 查看器打开且 `.viewer__title-row .badge` = `编辑中`、`.viewer__doc` 存在、工具栏存在 | ⚠️ 演示数据里**只有 `周会纪要.md` 可编辑**：`年度计划.docx` 是"文档已损坏"、`root_003.docx`/`root_017.docx` 是"演示占位文件"，`content.editable=false` 时按规则不显示按钮（正确行为，但演示观感受影响，见 §4 P2-1） |
| **R3b** | Word 工具栏 6 组 + 撤销/重做/删除线/字数 | ✅ **通过（Round 2 复验）** | 顺序对：`撤销 重做 / 字体 字号 / 加粗 斜体 下划线 删除线 / 左中右两端对齐 / 无序 有序 / 字体颜色 清除格式 / N 字 / 视图缩放`；撤销初始 `disabled=true`，输入「QA探针文字」后变可用、字数 `32 字 → 38 字`，点撤销回 `32 字` 且重做可用；`Ctrl+Z` → 35→32、`Ctrl+Shift+Z` → 32→35（键盘快捷键有效且未被浏览器默认行为吃掉）。**删除线（Round 2 重放原始路径）**：编辑器里 DOM 仍是 `<span style="text-decoration-line: line-through;">`（浏览器的产物没变），但 `保存` 后落库 = `<p><span style="text-decoration:line-through">新建文档</span></p><p><span style="text-decoration:line-through">这是…</span></p>`——**删除线在、别名 `text-decoration-line` 不再出现**；关窗重开只读视图里 2 个 span 的 computed `text-decoration-line` 均含 `line-through`（`struckSpans=2`）| Round 1 的根因（Chromium 产出 `text-decoration-line` 而白名单只认 `text-decoration`）已由服务层**归一**修掉（§9.1）；PRD §5.2"`<s>` 已在白名单"这句仍成立，只是线上落库的规范形式是 `span + text-decoration` |
| **R4** | 右键「移到回收站」→「删除」 | ✅ 通过 | 右键文件 → 菜单项 `[预览, 下载, 复制Ctrl C, 粘贴到同一目录, 重命名, 删除]`，`.context-menu` 全文**不含**「移到回收站」；点「删除」→ 确认框 `删除「周会纪要.md」？`，desc `文件仍占用配额，可在回收站里还原或彻底删除。`（含"还原"出口），随后取消未真删 | 目录菜单与文件菜单两处文案都改了；`test_responsive_cdp.py` 两条相关断言也已同步（工程师已改） |
| **R5** | 文件树资源管理器语义 | ✅ **通过（Round 2 复验）** | ① 点类型图标 → 该行高亮（`.tree-row--active`=1）、右栏出预览标题、**不开窗**（`.viewer`=0）✔；② 点行左内边距 → 只选中不开窗 ✔；③ 点文件名 → 开窗且标题=文件名 ✔；④ 关窗后 `Esc` → `.tree-row--active`=0、右栏回 `选择左侧的文件预览…` ✔；⑤ 键盘 `DIV[role=treeitem][tabindex=0]`：`空格`→只选中、`Enter`→开窗 ✔；⑥ 右键仍作用于该行 ✔。**行尾空白（Round 2）**：目录行 `rowW=248 / btnW=25 / btnRight=333 / rowRight=519`，`elementFromPoint(right-12)` = **`DIV.tree-row tree-row--dir`**（不再是 `BUTTON.tree-row__name-btn`）；点目录行尾 → 行数 26→26、`activeRows=1`、`viewer=0`、**未展开**；点文件行尾 → `viewer=0` 且右栏预览标题=该文件；点文件名仍开窗 ✔；长文件名（`nameScroll=738 > nameClient=205`）省略号照旧生效 ✔ | Round 1 的偏差（`.tree-row__name-btn{flex:1 1 auto}` 吃掉行尾）已改为 `flex:0 1 auto` + `max-width:100%`（§9.2）。**双击行打开**仍未单独实测（与"点文件名"共用 `onRowOpen`），列为覆盖缺口（§8-3） |
| **R6** | 邀请码（只显示码、复制码、不出现 `/join/`） | ✅ 通过 | 生成后 `.invite-fresh__url` = `j6gv2fgppd`（**10 位**，未做大写转换）；`document.body.innerText` 不含 `/join/`；**全文档任何属性值**也不含 `/join/`；副文案 `对方在「加入空间」里粘贴此码即可。`；点「复制邀请码」→ 拦截到 `navigator.clipboard.writeText` 的入参 = `j6gv2fgppd`（无域名、无斜杠）；列表每行 `.invite-item__code` 也是码；后端 `invite.url` 仍是 `/join/j6gv2fgppd`（硬约束保留） | 「把码粘进加入弹窗 → 加入成功」由既有 `tests/test_responsive_cdp.py::test_join_space_modal` 覆盖，本轮未重复手测 |
| **R7** | 「新建共享链接」靠右 | ✅ 通过 | `.space-links__head` 几何：`headLeft=264 / headRight=1416`，标题 `titleLeft=264`（贴左）、按钮 `btnRight=1416`（贴右），标题与按钮之间空隙 967px；`padding` 两边均为 0，说明是 `margin-left:auto` 生效而不是容器内边距造成的假象 | 390/360 换行仍右对齐未量测（既有 `test_responsive_cdp.py` 的 6 页不横向溢出用例覆盖全局溢出） |
| **R8** | 共享链接可点 + 显示提取码 + 公开页不泄露 | ✅ 通过 | 卡片链接是 `<a href="/s/design-a7f3" target="_blank">`（文本仍是品牌短链 `space.zhiyuan.dev/s/design-a7f3`）；`design-a7f3` 卡显示 `提取码 4826` + 「复制提取码」→ 剪贴板 = `4826`；「复制链接」→ 剪贴板 = `space.zhiyuan.dev/s/design-a7f3`；`hw-3k9d` 卡**无码区**；`GET /api/spaces/1` 里 `design-a7f3.access_code="4826" / space_id=1`、`hw-3k9d.access_code=null / space_id=2`；**匿名** `GET /api/share/design-a7f3` 原始响应 `"access_code"` 不出现、`"4826"` 不出现（`state=gate`）；刷新后码仍在（来自接口而非一次性 toast） | 安全边界成立：公开路由 `app/api/share.py` 未回传码 |
| **R9** | 「编辑分享设置」真弹窗 | ✅ 通过 | 点「编辑设置」→ 真弹窗（标题 `编辑分享设置`），回填 `mode=preview`、有效期 `keep`（默认不动）；改「访客权限」为 download → 保存 → **卡片文案即时变**（`仅预览不可下载` → `可下载`），`GET /api/spaces/1` 的 `mode=download`，**访客端** `GET /api/share/design-a7f3` 的 `link.mode=download / mode_text=可下载`；改回 preview → 卡片恢复原文案、接口 `mode=preview`、`access_code` 仍为 `4826`（未被顺手重置） | 有效期/提取码开关/重置提取码的 4 个分支由既有 `tests/test_spaces_share.py` 新增用例覆盖；本轮实测了"改权限→卡片即时变→改回原值"这条主链 |

**状态小计（Round 2）**：**9 项全部通过**（R1 / R2 / R3a / R3b / R4 / R5 / R6 / R7 / R8 / R9）。
Round 1 当时是「7 项通过 + R5 部分通过 + R3b 不通过」；两个 P1 修完后逐条复验均达标（证据见 R3b / R5 两行与 §9）。

---

## 4. 发现的问题

> Round 2 更新：**P1-1 / P1-2 / P2-2 已修复并由 QA 复验关闭**；P2-1 待 PM 拍板（数据问题），P2-3 按设计文档判定无需修。

| # | 严重度 | 现象 | 复现步骤 | 涉及文件:行 | 状态 / 归属 |
|---|---|---|---|---|---|
| **P1-1** | P1（静默丢数据） | Word 里加删除线 → 保存 → **删除线消失**（DOM 可见 `text-decoration-line: line-through`，落库后 html 里没有） | ① 新建/打开可编辑 `.docx`（如 `POST /api/files/doc` 建的）；② 右栏「在线编辑」→ 全选 → 点工具栏「删除线」（`aria-pressed=true`）；③ 点「保存」；④ `GET /api/files/{id}/content` 看 `html`：`<p>新建文档</p>…` 无任何删除线标记；⑤ 关窗重开也看不到 | 后端白名单 `app/services/office.py:483-491`（`RICH_STYLE_PROPS` 只有 `text-decoration`，**没有** `text-decoration-line`）；前端触发点 `frontend/src/components/FileViewer.vue:995-1005`（`execCommand('strikeThrough')`） | **✅ 已修（Round 2 复验通过）**：`office.py:644-656` 新增 `_STYLE_PROP_ALIASES` 把 `text-decoration-line` 归一成 `text-decoration`，`_parse_style()` 过别名表 + `_merge_style()` 取并集。原复现路径现在落库 = `<p><span style="text-decoration:line-through">新建文档</span></p>`。回归用例 `tests/test_rich_text.py::test_text_decoration_line_alias_survives_docx_roundtrip`。Engineer 已闭环 |
| **P1-2** | P1（误触即打开） | 点文件/目录行的**行尾空白**会打开查看器 / 展开目录，而不是"只选中" | ① 打开 `/drive`；② 在目录行（如「备份」）右侧空白处单击（`row.getBoundingClientRect().right - 12`）；③ `.tree-row` 数量 24 → 82（展开了）；④ 同理点文件行行尾 → `.viewer` 出现 | `frontend/src/components/FileExplorer.vue:1485-1508`（`.tree-row__name-btn { flex: 1 1 auto }` 把行尾并进热区）+ 模板 `:1159` | **✅ 已修（Round 2 复验通过）**：改为 `flex: 0 1 auto` + `max-width: 100%`。复验：`btnW` 205→25、`btnRight` 513→333，`elementFromPoint(right-12)` = `DIV.tree-row`，点目录行尾 26→26 不展开。守卫用例 `tests/test_ui_fixes.py::test_tree_row_tail_blank_selects_without_expanding`（**硬断言，无 xfail**）。Engineer 已闭环 |
| **P2-1** | P2（演示数据） | 演示库里 **docx 全部不可在线编辑**：`年度计划.docx` = "文档已损坏"，`root_003.docx` / `root_017.docx` = "演示占位文件"，右栏因此没有「在线编辑」；演示时"Word 工具栏"这条要用户自己先新建一个 docx 才看得到 | 选中 `年度计划.docx` → 右栏动作条只有 `[预览, 重命名, 删除]`，`hint=文档已损坏，无法在线编辑，可下载查看` | 种子数据 `app/db/seed.py` / `seed_content.py`（非逻辑缺陷） | **待 PM 拍板**（建议留一个"有真实字节"的 docx 种子）；工程师明确不动 `data/app.db`（全组约定） |
| **P2-2** | P2（可读性） | `startRename()` 里两条语句挤在同一行（`function startRename(tag) {  error.value = ''`），格式化/阅读都别扭 | 代码走查 | `frontend/src/components/TagManagerModal.vue:134` | **✅ 已修**（工程师已拆行） |
| **P2-3** | P2（文案口径） | 删除标签的**确认框**用「该标签下有 N 篇」（= `count`），只有删完后的 toast 才用 `orphan_notes` 说"归入「其他」"。PRD R2-④ 原文希望确认前就说清"多少篇会变成「其他」"；设计文档 §5.2 已明确选了折中方案 | 标签管理 → 删除「QA临时淘汰」→ desc「该标签下有 1 篇笔记，删除后笔记本身不会丢，只是不再带这个标签。」→ 确认后 toast「1 篇笔记仍保留其他标签」 | `frontend/src/components/TagManagerModal.vue`（`remove()`）+ 设计文档 §5.2 | **无需修**（实测两处数字一致、不误导）；若产品坚持确认前给精确数，需后端先给 `orphan_count` 预查接口 |

> 已排除的"假 bug"（防止误报，写下来备查）：
> 1. 「点图标没反应」—— 是脚本对 `<svg>` 调 `.click()` 抛异常，页面行为正确（`Input.dispatchMouseEvent` 复核通过）。
> 2. 「右栏没有在线编辑」—— 第一次选中了 `年度计划.docx`（占位/损坏文件），换成真正可编辑的文件后按钮出现（行为符合规则，只是数据问题见 P2-1）。
> 3. 「点标签删除没反应」—— 页面上同时存在标签管理器与全局确认框两个 `.modal`，脚本点错了第一个的 foot 按钮；按"最后一个 modal"定位后删除链路完整通过。

---

## 5. 判别性验证记录（证明断言真的会红）

| # | 做了什么 | 红了什么 | 怎么复原 |
|---|---|---|---|
| **A** | 把 R5 用例里"点 `.tree-row__name-btn`（文件名）"改成"点行左内边距（行区域）"——模拟"点行就开窗"这个错误实现 | `tests/test_ui_fixes.py::test_tree_row_click_selects_but_name_click_opens` 红：<br>`> assert state["after_name"]["viewer"] > 0, "点文件名没有打开查看窗口"`<br>`E AssertionError: 点文件名没有打开查看窗口`<br>`E assert 0 > 0` | 用 `Edit` 把该行改回 `_click_element(cdp, f"({row}).querySelector('.tree-row__name-btn')")`，重跑通过 |
| **B** | 把「生活 == 29」改成「== 24」（等价于 chips 退回 `counts_by_tag` 笔记本口径的旧实现） | `tests/test_ui_fixes.py::test_chip_count_equals_life_total_29` 红：<br>`E AssertionError: 「生活」标签条数应为 24（笔记本口径），实际 29`<br>`E assert 29 == 24` | 改回 `29`，重跑通过 |
| **C**（Round 2） | 不动源码，只在页面里注入覆盖样式把 R5 的实现改回旧版：`.tree-row__name-btn{flex:1 1 auto !important;max-width:none !important}`，再量一次行尾热区并点一次目录行尾 | 覆盖后复现旧行为：`tailHit` = `BUTTON.tree-row__name-btn`、行数 `24 → 82`、`expanded=true` —— 这正好是 `test_tree_row_tail_blank_selects_without_expanding` 的两条硬断言（`name-btn not in hit` / `expanded is False`），**任一成立即红**；未覆盖时 `tailHit` = `DIV.tree-row tree-row--dir`、`24 → 24` | 只影响当前页面（`<style id="qa-mutation">`），测完 `document.getElementById('qa-mutation').remove()`；并复核 dist 未变（`git status` 无 `frontend/` 变更） |

| **D**（Round 2） | 把**构建产物** `frontend/dist/assets/index-DsYJzxZB.css` 里 `.tree-row__name-btn{…flex:0 auto…}` 单点改回 `flex:1 1 auto`（等价于撤销工程师的修复），再真跑 pytest；跑完 `npm run build` 还原并核对 sha256 | `tests/test_ui_fixes.py::test_tree_row_tail_blank_selects_without_expanding` **FAILED**：<br>`E AssertionError: 整棵树没有一条目录行留着行尾空白（btnRight ≈ rowRight）：要么实现退回 flex:1 1 auto…viewport=1440 rows=24 candidates=[{'name':'备份','rowW':263,'btnW':220,'btnRight':528,'gap':6,'hit':'BUTTON.tree-row__name-btn'}, …]` | `npm run build` 重建后 sha256 回到基线 `2cb8c55f…`、规则恢复 `flex:0 auto`，同一条用例 `1 passed in 8.80s`。`frontend/dist/` 在 `.gitignore:22`，`git status` 里无痕迹。**这条证明现在的硬断言真的守得住**（加固前后的两份报错文本见 §11.2） |

补充：A/B 都是**改我自己新增的测试文件**（不碰源码）；C 只在被测页面临时注入 `<style>`；D 改的是**已被 gitignore 的构建产物**（`frontend/dist`，改完按 sha256 校验还原），全程没碰 `app/`、`frontend/src/`、`frontend/public/`。四条做完都复核过 `git status --porcelain`（见 §6.2）。

---

## 6. 清理证据

### 6.1 手测数据全部落在临时库（不碰 `data/app.db`）

| 项 | 证据 |
|---|---|
| 临时栈 | 每次手测都 `PS_DB_URL/PS_STORAGE_DIR/PS_THUMB_DIR/PS_EXPORT_DIR` → `%TEMP%\qa-manual-*`、`qa-probe*`，进程退出即 `rmtree` |
| 开发库 | `data/app.db` = `1,077,248 B`，mtime `2026-11-28 11:06:21`（**早于**本次会话开始的 13:11），`data/` 下无新增文件 |
| 手测建的空间 | 建 → `/spaces/5`；`DELETE /api/spaces/5` → `200`；卡片数 `2 → 3 → 2`；`residue=[]` |
| 手测建的笔记 | `DELETE /api/notes/97` → 200、`DELETE /api/notes/98` → 200 |
| 手测建的标签 | `DELETE /api/tags/{QA探针}` → 200；最终 `tags_final = [工作, 生活, 读书, 会议, 设计, 灵感]`（= 种子 6 个） |
| 手测建的 docx | `DELETE /api/files/381` → 200；probe 里再建的 docx 也各自删掉 |
| 手测生成的邀请 | 演示环境无删除邀请接口，已 `POST /api/invites/1/status {status:disabled}` → 复核 `status=disabled` |
| 清理后计数 | `counts = {all:96, untagged:0, tags:[44/29/28/14/11/5], notebooks:[44/28/24]}` —— 与基线完全一致 |
| Round 2 手测数据 | 临时库里的 docx `DELETE /api/files/382` → 200、`DELETE /api/files/383` → 200（复审用的 `QA删除线复审` / `QA复审Word` / `QA超长文件名…` 全部清掉）；点完目录行尾后行数停在 26（与清理前一致） |
| Round 2 二次复验（本轮 8 项） | 新建的 7 个 docx（`QA-R2B-删除线 / 下划线 / 下划加删除 / 字形 / 居中 / 无序列表` + 112 字长名文件）全部 `DELETE /api/files/{id}` → **200**，逐个记在证据文件 `_cleanup.deleted` 里；整个临时库 + 临时存储随进程退出 `shutil.rmtree` 一次性删掉 |
| 脚本 | Round 1：`D:\tmp\qa-manual\{verify.py, probe.py, probe_sanitize.py, probe_tail.py, probe2.py, *.log, *.json, *.bak.py}` 已删除、`%TEMP%\qa-manual-evidence.json` 已删除；Round 2：`D:\tmp\qa-r2\{verify_r2.py, mutation_c.py, out.log}` 已删除；`%TEMP%\qa-manual-*`、`qa-probe*`、`qa-r2-*`、`qa-mut-c-*` 临时栈全部由进程退出时 `rmtree` |

### 6.2 `git status --porcelain`（与开工前的 129 行基线逐行 diff）

```
$ git status --porcelain | wc -l
132                      # 开工前 129 行
$ git status --porcelain | grep -E "qa-ui-fixes-report|test_ui_fixes|memory"
 M .workbuddy/memory/2026-11-08.md          # 既有改动（非本轮）
?? .workbuddy/memory/2026-11-14.md          # 既有改动（非本轮）
?? .workbuddy/memory/2026-11-15.md          # 既有改动（非本轮）
?? .workbuddy/memory/2026-11-28.md          # 团队记忆文件（14:35 由他人写入，非本轮 QA 产物）
?? docs/qa-ui-fixes-report.md               # 我的报告
?? tests/test_ui_fixes.py                   # 我新增的测试文件
```

即：**129 行 → 132 行 = 我的报告 + 我的测试文件 + 1 个他人写入的 `memory/2026-11-28.md`**。`app/`、`frontend/src/`、`frontend/public/` 一行未动；`frontend/dist` 是 `.gitignore` 的产物，中途有一段时间等于旧实现（我的变异残留，见 §11.1），已用 `npm run build` 还原到与源码一致的字节（`sha256 2cb8c55f…`）；`data/` 在 `.gitignore` 里，且 `app.db` mtime/size 未变。

---

## 7. 新增自动化用例（`tests/test_ui_fixes.py`，8 条）

| # | 用例 | 类型 | 覆盖的验收点 |
|---|---|---|---|
| 1 | `test_chip_count_equals_tag_list_total` | 接口层（临时库） | R2-①「chip 数字 == 点进去的条数」（6 个标签 + 全部 + 其他，逐个翻页比对） |
| 2 | `test_chip_count_equals_life_total_29` | 接口层 | R2-①「生活=29 而非 24」+ `counts_by_tag` 冻结字段未被改坏 |
| 3 | `test_delete_tag_keeps_notes_and_reports_orphans` | 接口层 | R2-④「删标签不删笔记」+ `affected_notes`/`orphan_notes` 两条分支 + 「其他」不落表 |
| 4 | `test_public_share_never_leaks_access_code` | 接口层 | R8「公开页不泄露提取码」（全文扫描 + 字段扫描）+ 成员侧 `access_code`/`space_id` |
| 5 | `test_tree_row_click_selects_but_name_click_opens` | 真浏览器 | R5-①③④：点图标/点非名称区只选中不开窗、点文件名才开窗、Esc 清选中回空态 |
| 6 | `test_tree_row_tail_blank_selects_without_expanding` | 真浏览器（**硬断言**） | R5-①「行尾空白只选中、目录不展开」——Round 1 带 `xfail(strict=False)` 记录偏差，修好后已去掉标记（`strict=False` 下"修好→xpass、再坏→xfail"两态皆绿，等于没守卫）；判别性验证 C/D 证明它现在会红。**抗抖动加固见 §11.2**（等行数稳定 + 只在真有行尾空白的行上取点 + 用该行 `aria-expanded` 判展开） |
| 7 | `test_context_menu_says_delete_not_move_to_trash` | 真浏览器 | R4-①②：菜单文案「删除」、无「移到回收站」、确认框标题「删除「X」？」且描述含"还原" |
| 8 | `test_home_new_space_opens_real_modal_and_redirects` | 真浏览器 | R1-①④⑤：真弹窗三字段、无「演示版说明」、跳 `/spaces/{id}`、数据落库、用例内自己解散清理 |

设计取舍：接口层不启用浏览器（秒级、稳定）；DOM 层复用 `test_responsive_cdp.py` 的 `live_site`/`cdp_browser` 夹具（pytest 9 按模块属性名注册导入的夹具，故用"别名导入 + 同名夹具转接"两行代码复用，不复制那 80 行脚手架）。所有用例均不依赖 `data/app.db`。

---

## 8. 仍未解决的问题

| # | 内容 | 状态 |
|---|---|---|
| 1 | **已知数据 red**：`tests/test_production_mode.py::test_real_demo_library_is_untouched` 断言回收站 `1.8 GB`，实测 `0 B`（演示库被清空过）。全量回归里它是唯一 failed（`1 failed, 361 passed`，362 collected）。 | **非本轮代码问题**，按团队约定不修、不动 `data/app.db`。复述：`assert '0 B' == '1.8 GB'`（`tests/test_production_mode.py:862` 附近） |
| 2 | ~~P1-1 删除线不持久~~ | **已修并复验关闭**（§4 P1-1 / §9.1） |
| 3 | ~~P1-2 行尾空白是文件名热区~~ | **已修并复验关闭**（§4 P1-2 / §9.2） |
| 4 | **双击行打开**未单独实测 | 与"点文件名"共用 `onRowOpen`，且既有 CDP 用例覆盖展开语义；列为覆盖缺口，建议下一轮补一条 `dblclick` 用例 |
| 5 | **P2-1 演示数据里没有可编辑的 docx** | 需产品拍板是否补一个真实 docx 种子（影响"在线编辑"这条演示路径的说服力） |
| 6 | R7 的 390/360 换行右对齐 | 只做了 1440 几何量测；小屏由既有"6 页不横向溢出"用例兜底，未单独量按钮右对齐 |
| 7 | `data/` 目录 mtime 在 13:32 变过（`app.db` 本身未变） | 判断为既有测试套件启动期建目录所致（`PS_*` 未覆盖到的 `settings.data_dirs`），无文件残留；非本轮引入，仅记录 |

---

## 9. Round 2 复审记录（两个 P1 的闭环）

### 9.1 P1-1 删除线：服务层归一，复验通过

**改了什么**

| 位置 | 改动 |
|---|---|
| `app/services/office.py:644-656` | 新增 `_STYLE_PROP_ALIASES = {"text-decoration-line": "text-decoration"}`（注释里点了 QA P1-1） |
| `app/services/office.py:676-695` | `_parse_style()`：属性名先过别名表；写入改走 `_merge_style()`，两种写法并存时取**并集**而不是覆盖 |
| `tests/test_rich_text.py:122` | 新增 `test_text_decoration_line_alias_survives_docx_roundtrip`（8 种形态 + 两次往返稳定） |

选"归一"而不是"加白名单"的理由（工程师给、我认同）：内部只允许一种规范形式，`sanitize` 输出 ≡ `extract` 输出，往返字符串比对才稳定；加第二条等价属性会让 `_ordered_style` / `STYLE_ORDER` / docx 映射三处都要各认一遍。

**QA 独立复验（不复用他的用例）**

| 输入（`PUT /api/files/{id}/content`） | 落库（`GET .../content` 的 `html`） | 结论 |
|---|---|---|
| `<p><s>x</s></p>` | `<p><span style="text-decoration:line-through">x</span></p>` | ✅ |
| `<p><strike>x</strike></p>` | 同上 | ✅ |
| `<span style="text-decoration: line-through;">` | 同上 | ✅ |
| `<span style="text-decoration-line: line-through;">` | 同上（**Round 1 只剩纯文本**） | ✅ |
| `underline` + `text-decoration-line: line-through` 并存 | `<span style="text-decoration:underline line-through">` | ✅ 并集，下划线没被覆盖 |
| `text-decoration-line: underline` | `<span style="text-decoration:underline">` | ✅ |
| `text-decoration-line: none` | `<p>x</p>` | ✅ 不留空声明 |

全部 7 种写法里 `text-decoration-line` 均已**不再出现在落库结果**（`leaked_alias=false`）。

**端到端重放原始复现路径**（真浏览器）：`POST /api/files/doc` → `/drive` 选中 → 右栏「在线编辑」→ 全选 → 点「删除线」→ DOM 仍是 `text-decoration-line`（浏览器产物，正常）→ 保存 → `GET` 回来 `<p><span style="text-decoration:line-through">新建文档</span></p><p><span style="text-decoration:line-through">这是…</span></p>` → 关窗重开，只读视图里 **2 个 span 的 computed `text-decoration-line` 含 `line-through`（`struckSpans=2`）**。Round 1 的失败点（`has_line_through=false`）现在为 `true`。

### 9.2 P1-2 行尾热区：CSS 一行，复验通过

**改了什么**：`frontend/src/components/FileExplorer.vue:1485-1508`，`.tree-row__name-btn` 从 `flex: 1 1 auto` → `flex: 0 1 auto` + `max-width: 100%`（`min-width:0` / `overflow:hidden` 保留），并把"为什么不能用 `1 1 auto`"写进注释。JS 未动（`onRowClick` / `onRowNameClick` 本来是对的）。

**QA 独立复验**

| 检查 | Round 1 | Round 2 |
|---|---|---|
| 目录行 `btnW` / `btnRight` / `rowRight` | 205 / 513 / 519 | **25 / 333 / 519** |
| `elementFromPoint(row.right-12)` | `BUTTON.tree-row__name-btn` | **`DIV.tree-row tree-row--dir`** |
| 点目录行尾后的行数 | 24 → 82（展开） | **26 → 26（不展开）** |
| 点文件行尾 | 弹查看器 | **不弹（`viewer=0`），右栏预览标题=该文件** |
| 点文件名 | 开窗 | 开窗（未回归） |
| 键盘 `空格` / `Enter` | 选中 / 开窗 | 选中 / 开窗（未回归） |
| 长文件名省略号 | — | `nameScroll=738 > nameClient=205`，`truncate` 仍生效（没为换热区牺牲裁切） |
| 长文件名行尾 | — | `tailHit` = `SPAN.tree-row__name truncate` —— 属**正常**：名字真的伸到了那里，不存在"空白" |

### 9.3 复审中发现的一个过程问题（测试文件被写坏过，已由我修正）

工程师把 `test_tree_row_tail_blank_selects_without_expanding` 的 `xfail` 标记去掉时，改动**没有真正落到文件里**（文件里仍是带 `@pytest.mark.xfail(strict=False)` 的旧版本），于是：
- `uv run pytest -q tests/test_ui_fixes.py` 报的是 `7 passed, 1 xpassed` 而不是 `8 passed`；
- 全量报 `1 failed, 359 passed, 1 xpassed`（361 collected 一致，所以只看条数发现不了）。

我按他的意图把标记去掉、换成三条硬断言（`hit` 不含 `name-btn`、`expanded is False`、`rowsAfter == rowsBefore`），并写清"为什么不能用 `strict=False`"的历史。复核：`grep @pytest.mark.xfail` 无命中 → `8 passed` → 全量 `1 failed, 360 passed`（0 xpass / 0 xfail）。**建议**：改别人文件后，除了看自己的命令输出，再 `grep` 一次关键标记确认落地（我这次踩的坑和它是同一类：工具重复执行导致写入没生效/重复写入）。

### 9.4 Round 2 结论

| 维度 | Round 1 | Round 2 |
|---|---|---|
| 验收 | 7 通过 / 1 部分 / 1 不通过 | **9 全通过** |
| P0 / P1 / P2 | 0 / 2 / 3 | **0 / 0 / 2**（P2-1 数据、P2-3 无需修） |
| 全量 | `1 failed, 358 passed, 1 xfailed` | `1 failed, 361 passed`（362 collected） |
| 新增用例 | 8（7 passed + 1 xfailed） | **8（全 passed，0 xfail）** |
| ruff | All checks passed | All checks passed |
| 源码改动 | — | 无（本轮我只改了报告与自己的测试文件） |

---

## 10. 第二轮回归（team-lead 指定的 8 项复验）

> 触发：工程师报「两个 P1 已修」。本节**不复用他的用例、不复述他的数字**：另起一套临时栈（真 uvicorn + `StaticHost` 反代 `frontend/dist` + headless Edge），把 Round 1 的原始复现路径重放一遍。
> 证据原始文件：`D:/tmp/qa-r2b/evidence.json`（跑完即删）、`full.log`、`mut_red.log`。

### 10.1 结论

**通过。** 两个 P1 都真的修好了，且我独立证明"修复被撤销时断言会红"。全量 `1 failed, 361 passed`（362 collected），唯一红仍是那条已知数据问题；`tests/test_ui_fixes.py` 8 passed / 0 xfailed / 0 skipped。

### 10.2 逐项实测证据

| # | team-lead 要求 | 我实测到的（原始数据） | 结论 |
|---|---|---|---|
| **1** | 删除线端到端：点删除线 → 保存 → 关窗重开 → 整页刷新，仍在；落库必须是 `text-decoration:line-through` 且**无** `text-decoration-line` | 编辑态 DOM（浏览器产物）：`<span style="text-decoration-line: line-through;">`；点保存后 `GET /api/files/{id}/content` = `<p><span style="text-decoration:line-through">新建文档</span></p><p><span style="text-decoration:line-through">这是 Word 文档 的初始内容…</span></p>`；关窗重开 `struck=2`（两个 span 的 computed `text-decoration-line` 都含 `line-through`）；整页刷新后重开仍 `struck=2` | ✅ |
| **2** | 下划线同路径 | 编辑态 `<span style="text-decoration-line: underline;">` → 落库 `<span style="text-decoration:underline">`；重开 `underlined=2`、`struck=0`；刷新后 `underlined=2` | ✅ 归一没把 underline 弄丢 |
| **3** | 下划线 + 删除线并存（并集不互相覆盖） | 依次点「下划线」再点「删除线」，编辑态 `text-decoration-line: underline line-through` → 落库 `text-decoration:underline line-through`；重开 **两个装饰都在**（`struck=2, underlined=2`，computed = `underline line-through`）；刷新后同 | ✅ `_merge_style` 取并集成立 |
| **4** | 其它格式回归：加粗 / 斜体 / 字号 / 颜色 / 对齐 / 列表 | 分三个文档各做一次（混在一次操作里对齐会被列表包裹吃掉，见 10.4）：<br>· 字形字号颜色 → 落库 `<span style="font-size:18pt;font-weight:bold;font-style:italic;color:#3d8a5a">`，重开 computed `weight=700 / fontStyle=italic / 24px(=18pt) / rgb(61,138,90)`，刷新后一致<br>· 居中 → 落库 `<p style="text-align:center">`，重开 computed `align=center`，刷新后一致<br>· 无序列表 → 落库 `<ul><li>…</li></ul>`，重开 `inLi=true`，刷新后一致 | ✅ 归一化没伤到别的属性 |
| **5** | 行尾热区：目录行尾只选中、子行数不变；文件行行尾不弹；点文件名弹 | 目录行（备份）：`rowW=263 / rowRight=534 / btnW=25 / btnRight=333`，`elementFromPoint(right-12)` = **`DIV.tree-row tree-row--dir`**；点行尾后 `rows 30 → 30`、`activeRows=1`、`viewer=0`（**没展开**）。文件行（周会纪要.md）：`btnW=73`、命中 **`DIV.tree-row`**，点行尾 `viewer=0` 且右栏预览标题=`周会纪要.md`；点文件名 `viewer=1`、标题=`周会纪要.md` | ✅ Round 1 的 `BUTTON.tree-row__name-btn`（btnW 205）已不复现 |
| **6** | 112 字长文件名仍省略号不撑破；390/360 无横向溢出 | 造了一个 112 字 docx：`nameScroll=1363` vs `nameClient=220(1440) / 301(390) / 271(360)` → 省略号生效；三档 `scrollWidth == clientWidth`（1440/390/360）、`offenders=[]`。另单跑 `test_no_horizontal_overflow_at_390_and_360` → **1 passed in 14.26s** | ✅ |
| **7** | 全量 + ruff | `uv run pytest -q` → **`1 failed, 361 passed in 188.29s`**（362 collected），唯一红 = `test_production_mode.py::test_real_demo_library_is_untouched`（`assert '0 B' == '1.8 GB'`）；`ruff check .` → **All checks passed!** | ✅ |
| **8** | `test_ui_fixes.py` 8 passed / 0 xfailed + 判别性验证（改回 `flex:1 1 auto` 必须变红） | 文件单跑 **`8 passed in 16.92s`**，`grep -c "@pytest.mark.xfail"` = **0**。判别性验证 D：把 dist 里该规则的 `flex:0 auto` 改回 `1 1 auto` → 该用例 **FAILED**，报错把候选行几何全列出来（`{'name':'备份','rowW':263,'btnW':220,'gap':6,'hit':'BUTTON.tree-row__name-btn'}`）→ `npm run build` 还原（sha256 回 `2cb8c55f…`）→ `1 passed in 8.80s`。加固后模块**连跑 6 次全绿**（8 passed ×6，见 §11.1） | ✅ 硬断言真的守得住，且不再抖 |
| **9** | `data/app.db` 未被改动；`git status` 无新增垃圾 | `data/app.db` = `1,077,248 B`，mtime `2026-11-28 11:06:21`（与 Round 1 记录逐位一致）；`git status --porcelain` 132 行 = 开工前 129 行 + 我的报告 + 我的测试文件 + 1 个他人写入的团队记忆文件（明细见 §6.2）；`frontend/dist/`、`data/` 都在 `.gitignore`（dist:22 行）。dist 中途有一段时间等于旧实现（我的变异残留，§11.1），已 `npm run build` 还原并核对 sha256 | ✅ |

> 落库 html 的机器扫描（6 段 `persisted_html`）：含 `text-decoration-line` 的 **0 段**，含 `text-decoration:` 的 3 段（正是 T1/T2/T3）。即别名归一后**规范形式唯一**。

### 10.3 关于他删掉 `xfail(strict=False)` —— 这个判断成立

`strict=False` 的语义是"失败算 expected failure、通过算 xpass"，而两者都计入"非 failed"，于是：**修好 = xpass = 绿；再坏回去 = xfail = 绿**。这条用例在 `strict=False` 下对"修复被撤销"完全没有感知能力，等于没守卫。可选的两种正确写法只有——
1. **硬断言**（现状）：现在 + 判别性验证 D 已证明它会在实现退回时变红；
2. `strict=True`：更严格但会因为在"预期失败"期间把套件打红，对一个正在修 bug 的团队反而制造噪声。

所以"去掉标记 + 保留硬断言"是对的选择，我认同并把结论记进本报告（§7 第 6 行、§9.3、10.2 第 8 项）。

**但过程上有一个坑要记住**：他第一次"删掉标记"的改动**没真正落盘**（文件里仍是带装饰器的旧版本），表现为 `7 passed, 1 xpassed`——只看"没有 failed"是发现不了的，必须看 `xpassed` 计数或直接 `grep`。这次我在文件里 `grep -c "@pytest.mark.xfail"` = 0 才认账。

### 10.4 遗留与观察项（不阻塞验收）

| # | 内容 | 处理 |
|---|---|---|
| 1 | **已知数据 red** 仍在：`test_real_demo_library_is_untouched`（回收站 `1.8 GB` vs `0 B`） | 与代码无关，按团队约定不修、不动 `data/app.db` |
| 2 | 种子 docx 全部不可在线编辑（P2-1），演示时"Word 工具栏"要先自己新建一个 docx | 等 PM 拍板是否补一个真实 docx 种子 |
| 3 | **双击行打开**仍未单独实测 | 与"点文件名"共用 `onRowOpen`，列为覆盖缺口 |
| 4 | 观察项（**非本次改动引入**）：同一次选中里先「居中」再「无序列表」时，`text-align:center` 会被留在空 `<p>` 上、列表项丢对齐（Chromium `execCommand` 组合行为）；分开两次操作则都正常 | 记录备查，不计入验收；若产品在意，可在前端 `insertUnorderedList` 后补一次对齐回写 |
| 5 | 用例总数 362（不是 361）：工程师在发完消息后又补了一条 `tests/test_rich_text.py::test_strikethrough_survives_real_put_and_get`（PUT/GET 端到端），该文件现 13 条 | 已纳入本轮全量回归，绿 |

---

## 11. 全量偶发红复盘（工程师反馈后追加）

> 工程师反馈：我摘掉 `xfail` 之后那条行尾用例"全量偶发红（4 次全量跑红 1 次），单跑 6/6 绿"，失败点 `:414` 的 `hit` 断言。我独立复现并定位，结论是**两件事叠在一起**：一件是共享产物当时等于旧实现（我的变异残留跨命令未还原），一件是我的用例取点前提不够严。两件都已处理。

### 11.1 第一件事：`frontend/dist` 有一段时间等于**旧实现**（变异测试残留，已还原）

| 时间 | 事件 | 证据 |
|---|---|---|
| 14:57:01 | 我执行 `npm run build` | `index-DsYJzxZB.css` = **34,564 B**，`sha256 2cb8c55f…`，规则 `.tree-row__name-btn{…flex:0 auto…}` |
| 14:57:21 | 我的判别性验证脚本把它改成旧实现（`flex:1 1 auto`），**这份变异跨命令留在了产物里** | 34,567 B、`sha256 36a91629…`（多出的 1 字节是 `Path.write_text` 在 Windows 上把 EOF `\n` 写成 `\r\n`，正是这份脚本的写法签名） |
| 之后 | 在"产物 = 旧实现"的状态下又跑了几次采样/复跑 | `btnW=220 / btnRight=528 / gap=6`，`elementFromPoint(right-12)` = `BUTTON.tree-row__name-btn`（= 旧行为的正确表现，不是新 bug） |
| 收尾 | `npm run build` 还原 | 34,564 B，`sha256` 回到 `2cb8c55f…`（与源码字节一致）；`index.html` / JS 指纹同步核对 |

**结论一句话**：变异测试残留跨命令未还原，导致 dist 短暂等于旧实现；已 `npm run build` 还原，sha256 回 `2cb8c55f…`。这是一次**我自己的验证流程事故**，不是产品缺陷。

> 留给团队的两条（操作性）：
> 1. 构建产物不进 git ⇒ 出现"源码对、页面错"时，先核对 dist 的 mtime/sha256，再怀疑代码；
> 2. A/B 优先用**页面注入 `<style>` 覆盖**（零写入、零残留），这也是 §5-C 的做法。方法论层面的教训见 §11.2 末尾。

### 11.2 第二件事：我的用例取点前提不够严（已加固，只改测试文件）

原实现写死 `document.querySelector('.tree-row--dir')`（DOM 顺序第一条），然后固定取 `rect.right - 12`：

1. **若那一条目录行名字长**，名字本身真的伸到行尾（`btnW ≈ rowW`、`gap` 只剩几像素），`right-12` 落在按钮上是**正确行为**，断言前提不成立 → 假红。这与工程师"长文件名行尾命中 `SPAN.tree-row__name` 属正常"是同一件事；
2. **树是懒加载的**：`_prepare_drive` 只等 `.tree-row >= 3`，之后还会继续追加行；用"全局行数差"判"是否展开"会把后台追加读成"点开了"。

加固（`tests/test_ui_fixes.py`，未动源码/CSS）：

| 改动 | 说明 |
|---|---|
| `_wait_rows_stable()` | 行数连续 4 次采样（≈600ms）不变才测量，治懒加载竞态 |
| `TAIL_CANDIDATES_JS` + `_pick_tail_row()` | 把**每一条**目录行的 `rowW / btnW / gap(=rowRight-btnRight) / hit / aria-expanded` 都量出来，只在 `gap >= 12` 且按钮窄于半行的那条行上取点 |
| 判展开改用 `aria-expanded` | 只看**这一行自己**的状态（`false → false`），不再用全局行数差；行数相等仍保留为附加断言 |
| 找不到候选时**判红** | 旧 `flex:1 1 auto` 下所有行 `gap≈6`，正好落到这条断言上 —— 不会退化成 skip，判别性验证依旧有效 |

**加固后稳定性实测**

| 跑法 | 结果 |
|---|---|
| `tests/test_ui_fixes.py` 连跑 6 次 | `8 passed` ×6（16.26s / 16.33s / 16.55s / 16.75s / 16.95s / 15.38s） |
| 全量第 1 次 | `1 failed, 361 passed in 173.96s` —— 唯一红 = 已知数据问题 |
| 全量第 2 次 | `2 failed, 360 passed in 215.06s` —— 我的用例**绿**；多出的一条是既有用例 `test_responsive_cdp.py::test_all_17_routes_render_in_real_browser`：`/admin/users 未挂载完成：__APP_READY__ 未置位`。按 ≈0.9s/条 计算，`wait_ready` 的 12s 是 13 倍余量，所以这是**启动链卡住、不是慢**（结论与处置见 §11.3，已移交工程师）。单跑该用例 **3/3 绿**（15.18s / 15.28s / 15.88s） |
| 判别性验证 D（加固版重做） | dist 改回 `1 1 auto` → **FAILED**；`npm run build` → **1 passed** |

**方法论教训（这条比本节任何结论都值钱）——变异测试必须成对且原子：**

| 要求 | 具体做法 |
|---|---|
| **成对** | 每一次"改坏"都必须有一个配对的"复原"，并且在**同一条命令**里执行完，不能靠"下一条命令我再改回来" |
| **原子 + 兜底** | 用 `trap` 保证异常退出也会复原，例如：<br>`bash -c 'trap "npm --prefix frontend run build >/dev/null 2>&1" EXIT; <改坏> ; pytest ...; '`<br>或 `{ <改坏>; pytest ...; } ; npm --prefix frontend run build`（后者失败不兜底） |
| **能不动共享产物就别动** | 首选**页面注入 `<style>` 覆盖**（§5-C：零写入、零残留、不影响任何并发会话）；必须在产物层面变异时，**先把 `dist` 复制到临时目录**再对副本施变 |
| **改完必须核对指纹** | 还原后立刻 `sha256sum` 比对基线（`index-DsYJzxZB.css` = `2cb8c55f…`），而不是"看起来恢复了" |
| **变异期间不跑其他采样** | 改坏的窗口里跑任何别的用例/采样，得到的都是旧实现下的结论，且极易被误当成"实现退回了"或"用例抖了" |

今天的实际代价：这份残留让工程师把"1/4 全量偶发红"一度归到一个**不存在的外部原因**上，也让我在报告里写出过一条错误的归因。§12 的 dist 守卫（会话启动用哈希比对判定"产物 ≡ 源码"）现在能从机制上兜住这类残留——但**不能替代**"变异成对且原子"这条纪律。

### 11.3 结论与建议

- **我的用例不再抖**：6 次模块重跑 + 2 次全量（外加 team-lead 的 5 次单测 + 1 次全量）里它全绿；实现退回时仍确定性变红（D）。
- **`test_all_17_routes_render_in_real_browser` 的偶发红不是"慢"，是"卡住"** —— 这条结论已更正：17 条路由串行实测 15.18~15.88s ≈ **0.9s/条**，`wait_ready` 的 12s 是 **13 倍余量**，所以超时那一刻不是"顶到线"，而是启动链真的停住了。**放宽超时（12s → 20s/25s）只会让同样的红来得更慢、信息量仍是零，不采纳。** 该用例已**移交工程师**并按「诊断 + 留痕重试」实现：失败快照抓 `#boot` 文字 / `__qaErrors` / `location.pathname` 与耗时，首次不就绪重试一次，重试成功用 `RuntimeWarning` 留痕、两次都失败才判红并列出两次诊断。我复核：代码在位（`_snapshot` / `_format_attempt` / `_visit` / `:547 RuntimeWarning`），单跑 `1 passed in 16.39s`、**0 warning**（说明这次没撞上卡顿）。
- **流程**：A/B 验证不要在共享 `frontend/dist` 上做（gitignore 的产物，漂移不可见）；"跑全量前核对 dist"这件事**已经自动化**（§12），不再依赖人工约定。

### 11.4 标准动作：CDP 读数异常先查产物

**以后凡 CDP 用例读数异常（`__APP_READY__` 未置位、元素找不到、样式与源码对不上），第一步固定是"确认 dist 是不是当轮源码产物"，再谈实现问题**——不是"可选参考"，是标准动作。核查方式（§12 的守卫已把它自动化，人工只需看日志）：

1. 看本轮日志里的 `[dist-guard]` 首行：`源码未变，沿用现有产物` / `已按源码构建前端产物` = 可信；出现 `unavailable`/`broken` = 本轮产物不可信，结论作废；
2. 看收尾行与首行的指纹是否一致：不一致 = 跑动期间 dist 被改（并发构建/手改），CDP 结论要重跑；
3. 只有前两步都过，才继续怀疑页面/实现——今天那次「P1-B 看起来又退回了」正是产物问题，不是代码问题。

### 11.5 team-lead 的独立复核（与我的结论一致）

team-lead 未采信我的自测，独立复核了这条用例并给出结论「验收通过」：连续 5 次单测 + 1 次全量全绿（全量 `361 passed / 1 failed`，唯一红是 `test_real_demo_library_is_untouched` 的演示库回收站数据）；判别性验证由他把 `FileExplorer.vue` 里 `.tree-row__name-btn` 临时改回 `flex:1 1 auto` **并重建 dist**，用例确定性报红，报错正是目标断言「整棵树没有一条目录行留着行尾空白」、候选 `rowW=263 / btnW=220 / gap=6 / hit=BUTTON.tree-row__name-btn`；复原后连续 2 次绿；`grep -n xfail tests/test_ui_fixes.py` 只剩 docstring 说明文字、无装饰器；`npm run build` 前后 `index-DsYJzxZB.css` 的 sha256 恒为 `2cb8c55f…`（无手改漂移）。

补充（我在收到复核结论后的小改动，已复跑确认）：候选行排序改为**优先取名字最短的那条**（`usable.sort(key=len(name))`），让"行尾空白"这个前提最大化成立；改后单跑 3/3 绿（10.30s / 10.62s / 10.30s），`ruff` 通过，dist 哈希仍为基线 `2cb8c55f…`。

---

## 12. dist 守卫（自动化，替代"人工核对 sha256"）

### 12.1 为什么必须自动

三条都成立才动手：① `frontend/dist/` 在 `.gitignore:22`，任何手改/半途构建在 `git status` 里**完全不可见**；② **mtime 比对抓不到最常见的那种漂移**——手改 dist 之后 dist 一定比源码新，按 mtime 判断反而认为它"最新"（今天就踩了这个坑，§11.1）；③ 人工约定必然失效。构建成本 1.5~2.7s，一轮会话付一次，换来"会话启动瞬间 dist ≡ 源码"。

**实现落在 `tests/conftest.py`（会话级钩子，不碰产品代码）**：

| 环节 | 行为 |
|---|---|
| `pytest_sessionstart` | 调 `_ensure_dist()`：先比对**源码 mtime + 产物哈希**双条件，都成立就**一个字节都不动产物**（避免两个 pytest 会话并行时互相 `emptyOutDir` 把对方正在读的页面打成 404）；不成立才 `npm run build` |
| 构建戳 | 写 `frontend/node_modules/.dist-guard.json`（`{src_mtime, dist, stamp_mtime}`）——放 `node_modules/` 里是因为它在 gitignore 内、且 `vite build` 不会清空（放 `dist/` 会被清掉） |
| 构建失败重试 | 最多 3 次、间隔 2s：并发会话正在 `emptyOutDir` 时第一次很可能撞死 |
| 环境缺能力 | 缺 `node_modules`/`npm` → `unavailable`，只**跳过**依赖产物的 3 个模块（`test_responsive_cdp` / `test_spa_build` / `test_ui_fixes`），并给出明确 skip 理由 |
| 构建坏了 | `broken` → **判红，不许 skip**：整模块 skip 会让几十条 CDP 用例静默消失、汇总行仍是绿的（green by skipping），等于把守卫关掉 |
| 日志 | 开头一行 `[dist-guard] …`、收尾一行 `[dist-guard] 收尾复核一致：<指纹>`（指纹含 `index.html` + JS + CSS 的 sha256 前 12 位）；两行不一致 → 打印"跑动期间 dist 变了"告警 |

> 过程记录（如实，归属已更正）：我先实现了"会话启动无条件构建"的版本；写的过程中 **team-lead 也落了另一版**（构建戳 + 源码 mtime/产物 sha256 双条件 + 失败重试 + `broken` 判红 + `atexit` 回收），他落之前还先指出了"无条件重建会把 CDP 用例静默 skip、并发会话会互相 `emptyOutDir` 撞死"这两个问题。**落盘的是他那版，比我的更严**（我的版本把构建失败降级成 skip，正好是上面说的 green-by-skipping 风险），我复核后保留了他的实现，并在本节记录我的验证。报告早期版本把这一版记在工程师名下，**这个归属是错的**（工程师本轮只改了 `tests/test_responsive_cdp.py`），已更正。
> 教训：**共享脚手架文件（`conftest.py` 这类）改之前先认领**——这次同一个文件上先后落了两版实现，如果不是内容相近，很容易留下一份"半成品"。

### 12.2 守卫有效性验证（数字）

| 验证 | 命令 | 结果 |
|---|---|---|
| 会话内**不重复构建** | `uv run pytest -q tests/test_spa_build.py` | `14 passed in 4.08s`，`[dist-guard]` 只有 1 次构建记录；`test_spa_build.py` 自身不做构建（它只断言产物存在），所以一轮会话 = **1 次构建** |
| **漂移检测**（今天那个场景） | 给 `dist/assets/index-DsYJzxZB.css` 追加 1 字节 → `uv run pytest -q tests/test_spa_build.py` | `[dist-guard] 已按源码构建前端产物（2.28s，第 1 次成功）`，跑完 sha256 回到基线 `2cb8c55f…` —— **手改产物会被自动纠正，不再需要人工核对** |
| 无漂移时不动产物 | 全量 ×3 | 三次都是 `[dist-guard] 源码未变，沿用现有产物：index.html=f83c1da78d7e index-Dh8oxaNx.js=04954523906e index-DsYJzxZB.css=2cb8c55f1d99`，收尾复核同值 |

### 12.3 三次全量（验收数字）

| 跑次 | 结果 | 失败项 | 跑后 `sha256sum frontend/dist/assets/*.css` |
|---|---|---|---|
| run1 | `1 failed, 361 passed in 208.82s` | 仅 `test_real_demo_library_is_untouched` | `2cb8c55f1d999d5495690663f59883f54f87ba956190d24684cab99ecfb9f2d3` |
| run2 | `1 failed, 361 passed in 204.75s` | 仅 `test_real_demo_library_is_untouched` | 同上（三次逐位相同） |
| run3 | `2 failed, 360 passed in 208.27s` | `test_real_demo_library_is_untouched` **+ `test_upload_beyond_one_gb_quota_is_rejected`** | 同上 |

**run3 多出来的那条不是代码回归，是机器盘满**：该用例上传 500，`{"code":"INTERNAL_ERROR"}`；`df -h /c` = **253G/253G，仅剩 399 MB（100%）**。它要用 8×120 MiB 把 1 GB 配额填满，磁盘写不进去就 500。三次全量的 `dist` 指纹始终是同一个值，说明守卫本身工作正常；腾出空间后单跑该用例 `1 passed in 3.24s`，确认 500 消失（**环境问题，非本轮改动引入**）。工程师在另一次全量里还见过同一用例的**另一种**症状（`assert filled["used"] == 8 * chunk` 得到 `8 MiB vs 960 MiB`），根因是**测试文件被并发编辑、import 到了中间态**（team-lead 已确认，与磁盘/夹具无关），两种症状一并记在 §13。

### 12.4 守卫的残余风险（写清楚，别当它万能）

1. **源码"变了但 mtime 没变"**（例如 `git checkout` 恢复出更旧时间戳的文件）不会被 `_src_latest_mtime()` 发现——戳里存的是源码 mtime，不是源码内容哈希。想彻底免疫就得把源码树也做内容哈希（成本：几千个文件的 sha256，约 0.1~0.3s，可接受，但本轮未做）。
2. **两个 pytest 会话并行仍可能互相踩**：一方 `vite build` 的 `emptyOutDir` 窗口里，另一方正在导航的页面会 404。"源码未变就沿用产物"+3 次重试已经把概率压到很低，但不能归零。
3. **`broken` 判红会让整轮变红**——这是刻意的（宁红不绿），但也意味着 `npm` 坏掉时全量结论整体作废，需要人看日志。
4. 守卫只保证"产物 ≡ 源码"，**不保证源码是对的**：实现缺陷仍要靠用例（见 §10 的判别性验证）。

---

## 13. 已知偶发红（均非本轮改动引入，未修，仅留线索）

汇总本轮（Round 2 及之后）观察到的**三条**与代码改动无关的噪声源。写在这里的目的是：**下次判断"全量是否通过"请看失败项的集合，不要看条数**——这三条中的任意一条都可能让"1 failed"变成"2 failed"，从而掩盖真正的回归。

| 用例 | 现象（原始报错） | 触发条件 / 复现线索 | 单跑结果 | 归属 |
|---|---|---|---|---|
| `test_responsive_cdp.py::test_join_space_modal` | `AssertionError: 无效邀请码没能触发查询：no-bar`，现场 `{"badClicked":"no-bar","badError":"","badPath":"/login"}` —— 点「加入」后没等到 toast，页面已经跳到 `/login` | 工程师模块级连跑 10 次红 1 次；像是**未登录态在点击后被重定向**，`fetch` 还没发出就换了页 | 未单跑复现（1/10，低概率） | `test_responsive_cdp.py`（工程师） |
| `test_production_mode.py::test_upload_beyond_one_gb_quota_is_rejected` | 两种症状都出现过：<br>① 我的 run3：`/api/files/upload` → **500 `INTERNAL_ERROR`**；<br>② 工程师全量 1/4：`assert filled["used"] == 8 * chunk` 实际 `8 MiB vs 960 MiB` | ① 当时 `C:` **100% 满（剩 399 MB）**，该用例要写 8×120 MiB 填满 1 GB 配额，写不进去就 500 —— **环境问题（磁盘）**；② **测试文件被并发编辑，import 到了自相矛盾的中间态**：team-lead 分三次 `Edit` 该用例，中间存在「`chunk_mb` 已改成 1（`chunk = 1 MiB`）但断言那行仍是 `== 960 * MB`」的瞬时态，工程师某次全量正好 import 了这个中间态。**除该中间态外没有其它路径能得到这组数字**（新用例全程最多写 9 MiB，960 只作为没改干净的常量存在）；`LiveServer` 每个实例用独立 `workdir` + 独立 `PS_DB_URL`，隔离本身没问题，**不是 `quota_usage` 跨 owner 串库，也不是夹具隔离缺陷** | 腾出空间后单跑 `1 passed in 3.24s`（我）；工程师 3/3 绿（3.62/3.53/3.77s）。该用例其后已被 team-lead 改写成 **9 MiB 等价版**（不再写 8×120 MiB，全量因此快 ~25s）；本节保留原始症状，是因为它解释过一轮「多出来的红」 | **编辑并发**（team-lead 编辑测试文件时工程师正在跑全量），非夹具问题 |
| `test_responsive_cdp.py::test_all_17_routes_render_in_real_browser` | `/admin/users 未挂载完成：__APP_READY__ 未置位`（12s 内没置位） | 启动链偶发卡住；结论与处置见 §11.3（**放宽超时不解决问题**） | 已按「诊断 + 留痕重试」实现后，单跑 `1 passed in 16.39s`、0 warning | `test_responsive_cdp.py`（工程师，已实现） |

**方法论教训（比上面三条结论都值钱）——共享测试文件不能在测试运行期间编辑：**

| 要求 | 说明 |
|---|---|
| **改共享测试文件前先确认没有测试会话在跑** | 反之亦然：**别人在跑的时候不要启动编辑**。Python 在 collection 阶段 import 测试模块，编辑器里"改了一半"的文件会被真实执行到 |
| **多步编辑会产生自相矛盾的瞬时态** | 本次就是典型：`chunk_mb=1` 与 `== 960 * MB` 同时存在，语法合法、语义荒谬，**测试跑起来才会报**。改常量与改断言必须在**同一次编辑**里落地，或先 `git stash` 整文件替换 |
| **瞬时态的报错会长得像"业务 bug"** | `8 MiB vs 960 MiB` 看起来像串库/隔离缺陷，实际是常量没改干净。**先问"这组数字在当前代码里还有哪条路径能产出"**，能排除就排除，别让它变成下一轮的悬案 |
| **归因错了比不写更糟** | 把原因写成"夹具隔离策略重构"，会让下一位去翻根本不坏的代码——这也是本轮我犯过的同类错误（§11.1） |

**给下一位接手者的判据**：
1. 全量失败项里**只有** `test_real_demo_library_is_untouched` → 正常（已知数据红灯）；
2. 多出上表三条中的任意一条 → 先按"偶发 + 环境/并发"方向排查（磁盘余量、是否有会话在并发跑/并发编辑），不要直接当成回归；
3. 多出**其它**任何一条 → 才是需要立刻查的回归，直接找对应 owner。

> 本轮没有修这三条：`test_responsive_cdp.py` 已明确归工程师（team-lead 指定）；`test_production_mode.py` 那条的根因是**编辑并发**（team-lead 已确认），不存在需要修的夹具缺陷；`test_join_space_modal` 概率 1/10、线索已留存，留待下一轮复现后再定。
