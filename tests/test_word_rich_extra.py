"""Word 富文本里"手动包 span"那条路径的回归（字号）。

`test_responsive_cdp.py` 的 `test_word_rich_toolbar_and_bold_save` 覆盖的是
`execCommand('bold')`（浏览器自己产出 `<span style>`）；但**字号**走的是另一条路：
`execCommand('fontSize')` 只有 1-7 档、存到 docx 会丢，所以 `applyFontSize()` 改用
`range.extractContents()` + `span.style.fontSize` 手动包。选区被掏空、节点被替换，
一旦写错就是"字号点了没反应"或"整段文字消失"，前者测不出来、后者很致命。

为什么单独一个文件而不是塞进上面那条用例：一条用例里同时验两种命令，
失败时无法区分是工具栏整体坏了还是只有字号这条分支坏了。

为什么直接复用 `test_responsive_cdp` 里的夹具与辅助：`live_site`（起 uvicorn +
`static_host` 反代）和 `cdp_browser`（连本机 Edge/Chrome）是同一个模块级夹具，
复制一份只会让两边的启动参数慢慢走偏。代价是本模块会各自起一套服务（约 2 秒）。

除了 Word 字号，本模块还承载 Excel「点行号/列标选中整行整列」的浏览器回归
（同样需要真实鼠标语义与 Vue 异步渲染，纯接口测试覆盖不到）。
"""

from __future__ import annotations

import asyncio
import json

from test_responsive_cdp import (  # noqa: E402,F401
    RICH_WORD_PARA_1,
    RICH_WORD_PARA_2,
    SELECT_FIRST_BLOCK_JS,
    _cleanup_file,
    _click_in_actions_js,
    _click_in_viewer_js,
    _content_of,
    _create_rich_word,
    _open_page,
    _wait_until,
    cdp_browser,
    live_site,
)

# 字号下拉的 `change` 是唯一入口（模板里 `@change="onSizeChange($event)"`），
# 只赋值不派发事件的话 `v-model` 之外的监听收不到，字号不会生效。
SET_SIZE_JS = (
    "(() => {"
    "  const sel = document.querySelector('.viewer__tool-select--size');"
    "  if (!sel) return 'no-select';"
    "  sel.value = '24';"
    "  sel.dispatchEvent(new Event('change', { bubbles: true }));"
    "  return 'ok';"
    "})()"
)

# 浏览器序列化带不带空格两种都认（同 DOC_BOLDED_JS 的注释）
DOC_SIZED_JS = (
    "(() => {"
    "  const doc = document.querySelector('.viewer__doc');"
    "  if (!doc) return false;"
    "  const html = (doc.innerHTML || '').toLowerCase();"
    "  return html.indexOf('font-size: 24pt') >= 0 || html.indexOf('font-size:24pt') >= 0;"
    "})()"
)


async def _font_size_state(site: dict, browser: dict) -> dict:
    """深链开窗 → 在线编辑 → 选中首段 → 字号 24 → 保存 → 读回。"""
    node_id = await asyncio.to_thread(_create_rich_word, site)
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + f"/drive?panel={node_id}")
        assert await cdp.wait_ready(), "/drive 未就绪"
        await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.explorer__preview-actions button'))"
            ".some((btn) => btn.textContent.trim() === '预览')",
        )
        await cdp.evaluate(_click_in_actions_js("预览"))
        await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 1")
        # 动作条（在线编辑/保存）是预览内容加载完才渲染的；不等它出现就点，
        # 机器繁忙时会点空，随后等工具栏 12 秒超时 —— 这是本用例偶发失败的根因。
        await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.viewer__actions button'))"
            ".some((btn) => btn.textContent.trim() === '在线编辑')",
        )
        # 动作条渲染出来 ≠ 点击一定生效：全量套件并行负载高时，预览内容（docx 转 html）
        # 可能还没灌进查看器，此时 `startEdit` 不会产出工具栏。所以这里循环「点一次、
        # 等一小会儿」，直到 `.viewer__toolbar` 真的出现；编辑态下按钮会变成「保存」，
        # 重复点不会造成副作用。
        for _ in range(25):
            if await cdp.evaluate("document.querySelectorAll('.viewer__toolbar').length >= 1"):
                break
            await cdp.evaluate(_click_in_viewer_js("在线编辑"))
            await asyncio.sleep(0.8)

        selected = await cdp.evaluate(SELECT_FIRST_BLOCK_JS)
        sized = await cdp.evaluate(SET_SIZE_JS)
        if sized != "ok":
            # 失败现场：确认是没进编辑态、还是没有字号下拉
            diag = await cdp.evaluate(
                "JSON.stringify({"
                "  url: location.pathname + location.search,"
                "  viewer: document.querySelectorAll('.viewer').length,"
                "  toolbar: document.querySelectorAll('.viewer__toolbar').length,"
                "  select: document.querySelectorAll('.viewer__tool-select--size').length,"
                "  actions: Array.from(document.querySelectorAll('.viewer__actions button'))"
                "    .map((btn) => btn.textContent.trim()),"
                "  previewActions: Array.from(document.querySelectorAll('.explorer__preview-actions button'))"
                "    .map((btn) => btn.textContent.trim())"
                "})"
            )
        else:
            diag = None
        dom_sized = await _wait_until(cdp, DOC_SIZED_JS)
        after_dom = await cdp.evaluate(
            "JSON.stringify((document.querySelector('.viewer__doc') || {}).innerHTML)"
        )

        saved = await cdp.evaluate(_click_in_viewer_js("保存"))
        exited = False
        if saved == "ok":
            exited = await _wait_until(
                cdp, "document.querySelectorAll('.viewer__toolbar').length === 0", timeout=20
            )
        content = _content_of(site, node_id, site["tokens"]["lin"])
        errors = json.loads(await cdp.evaluate("JSON.stringify(window.__qaErrors || [])"))
        return {
            "nodeId": node_id,
            "selected": selected,
            "sized": sized,
            "diag": diag,
            "domSized": dom_sized,
            "afterDom": after_dom,
            "saved": saved,
            "exited": exited,
            "html": content.get("html", ""),
            "text": content.get("text", ""),
            "errors": errors,
        }
    finally:
        await ws.close()


# pytest 按参数名注入夹具，而上面为了在同一模块里可用又显式导入了 `live_site` /
# `cdp_browser`，ruff 会把这看成"重定义"。这是 pytest 的常规写法。
def test_word_font_size_applies_and_saves(live_site, cdp_browser):  # noqa: F811
    """选中首段设 24 号 → 保存 → 读回的 html 带 `font-size:24pt`，且两段文字都没丢。"""
    state = asyncio.run(_font_size_state(live_site, cdp_browser))
    _cleanup_file(live_site, state["nodeId"])

    print("\nWord 字号实测：" + json.dumps(state, ensure_ascii=False))

    assert state["sized"] == "ok", (
        f"工具栏里找不到字号下拉：{state['sized']}，现场={state['diag']}"
    )
    assert state["domSized"] is True, (
        f"选 24 号后编辑区没有 `font-size:24pt`（applyFontSize 没生效）：{state['afterDom']}"
    )
    assert state["saved"] == "ok", f"点不到「保存」：{state['saved']}"
    assert state["exited"] is True, "保存后没有退出编辑态"

    # 后端规范化会去掉空格，所以按去空格后的结果比对
    assert "font-size:24pt" in state["html"].replace(" ", ""), (
        f"保存后的 html 里没有字号：{state['html']}"
    )
    # 关键：手动包 span 用 `range.extractContents()`，写错会把选区里的文字吃掉
    assert RICH_WORD_PARA_1 in state["text"], f"首段文字丢了：{state['text']!r}"
    assert RICH_WORD_PARA_2 in state["text"], f"第二段文字丢了：{state['text']!r}"
    assert state["errors"] == [], f"/drive 有前端错误：{state['errors']}"


# ---------------------------------------------------------------------------
# 表格：点行号 / 列标选中整行整列，并让「删除行列」作用于选区
# ---------------------------------------------------------------------------

SHEET_NAME = "QA-行列选择.xlsx"
SHEET_TEXT = "苹果\t3\n香蕉\t5"


def _create_sheet(site: dict) -> int:
    """用接口造一份两行两列的 Excel，返回 `node_id`。"""
    import httpx

    with httpx.Client(
        base_url=site["base_url"], cookies=site["tokens"]["lin"], timeout=15, trust_env=False
    ) as client:
        created = client.post(
            "/api/files/doc",
            json={"owner_type": "user", "kind": "excel", "name": SHEET_NAME},
        )
        assert created.status_code == 200, f"新建 excel 失败：{created.text[:300]}"
        node_id = int(created.json()["data"]["node_id"])
        saved = client.put(
            f"/api/files/{node_id}/content", json={"text": SHEET_TEXT}
        )
        assert saved.status_code == 200, f"写入表格内容失败：{saved.text[:300]}"
    return node_id


async def _sheet_selection_state(site: dict, browser: dict) -> dict:
    """深链开窗 → 在线编辑 → 点列标 → 点行号 → 删除整行 → 保存 → 读回。"""
    node_id = await asyncio.to_thread(_create_sheet, site)
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + f"/drive?panel={node_id}")
        assert await cdp.wait_ready(), "/drive 未就绪"
        await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.explorer__preview-actions button'))"
            ".some((btn) => btn.textContent.trim() === '预览')",
        )
        await cdp.evaluate(_click_in_actions_js("预览"))
        await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 1")
        await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.viewer__actions button'))"
            ".some((btn) => btn.textContent.trim() === '在线编辑')",
        )
        await cdp.evaluate(_click_in_viewer_js("在线编辑"))
        if not await _wait_until(
            cdp, "document.querySelectorAll('.viewer__sheet').length === 1", timeout=6
        ):
            await cdp.evaluate(_click_in_viewer_js("在线编辑"))
            await _wait_until(cdp, "document.querySelectorAll('.viewer__sheet').length === 1")

        # ① 点 B 列表头：期望"一个表头高亮"且 B1 单元格进入选区。
        #    Vue 的状态更新是异步批处理的，点击后必须等一帧再读 DOM。
        clicked_col = await cdp.evaluate(
            "(() => {"
            "  const th = document.querySelectorAll('.viewer__sheet .viewer__sheet-col')[1];"
            "  if (!th) return 'no-col';"
            "  th.click();"
            "  return 'ok';"
            "})()"
        )
        col_ok = await _wait_until(
            cdp,
            "(() => {"
            "  if (document.querySelectorAll('.viewer__sheet .viewer__sheet-head--selected').length !== 1) return false;"
            "  const cell = document.querySelectorAll('.viewer__sheet tbody tr:first-child td')[1];"
            "  return !!(cell && cell.classList.contains('viewer__sheet-cell--selected'));"
            "})()",
            timeout=4,
        )
        col_state = await cdp.evaluate(
            "(() => {"
            "  const heads = document.querySelectorAll('.viewer__sheet .viewer__sheet-head--selected').length;"
            "  const selected = document.querySelectorAll('.viewer__sheet .viewer__sheet-cell--selected').length;"
            "  const cell = document.querySelectorAll('.viewer__sheet tbody tr:first-child td')[1];"
            "  return JSON.stringify({"
            "    heads,"
            "    selected,"
            "    cellSelected: !!(cell && cell.classList.contains('viewer__sheet-cell--selected')),"
            "  });"
            "})()"
        )

        # ② 点第 1 行行号 → 删除行：期望删掉"苹果 3"，只剩"香蕉 5"
        clicked_row = await cdp.evaluate(
            "(() => {"
            "  const th = document.querySelectorAll('.viewer__sheet .viewer__sheet-rowno')[0];"
            "  if (!th) return 'no-row';"
            "  th.click();"
            "  return 'ok';"
            "})()"
        )
        row_ok = await _wait_until(
            cdp,
            "document.querySelectorAll('.viewer__sheet .viewer__sheet-head--selected').length === 1",
            timeout=4,
        )
        row_state = await cdp.evaluate(
            "JSON.stringify({"
            "  heads: document.querySelectorAll('.viewer__sheet .viewer__sheet-head--selected').length"
            "})"
        )
        delete_click = await cdp.evaluate(
            "(() => {"
            "  const del = Array.from(document.querySelectorAll('.btn'))"
            "  .find((btn) => btn.textContent.trim() === '删除行');"
            "  if (!del) return 'no-del';"
            "  del.click();"
            "  return 'ok';"
            "})()"
        )
        row_deleted = await _wait_until(
            cdp,
            "(() => {"
            "  const input = document.querySelector('.viewer__sheet tbody tr:first-child td input');"
            "  return !!input && input.value === '香蕉';"
            "})()",
            timeout=4,
        )

        saved = await cdp.evaluate(_click_in_viewer_js("保存"))
        exited = False
        if saved == "ok":
            exited = await _wait_until(
                cdp, "document.querySelectorAll('.viewer__sheet').length === 0", timeout=20
            )
        content = _content_of(site, node_id, site["tokens"]["lin"])
        errors = json.loads(await cdp.evaluate("JSON.stringify(window.__qaErrors || [])"))
        return {
            "nodeId": node_id,
            "clickedCol": clicked_col,
            "colOk": col_ok,
            "colState": col_state,
            "clickedRow": clicked_row,
            "rowOk": row_ok,
            "rowState": row_state,
            "deleteClick": delete_click,
            "rowDeleted": row_deleted,
            "saved": saved,
            "exited": exited,
            "text": content.get("text", ""),
            "errors": errors,
        }
    finally:
        await ws.close()


def test_sheet_row_column_selection_and_delete(live_site, cdp_browser):  # noqa: F811
    """点列标选中整列、点行号选中整行；整行删除后保存只剩另一行。"""
    state = asyncio.run(_sheet_selection_state(live_site, cdp_browser))
    _cleanup_file(live_site, state["nodeId"])

    print("\n表格行列选择实测：" + json.dumps(state, ensure_ascii=False))

    assert state["clickedCol"] == "ok", f"点不到列标：{state['clickedCol']}"
    assert state["colOk"] is True, f"点列标后没有整列选中：{state['colState']}"
    column = json.loads(state["colState"])
    assert column["heads"] == 1, f"点列标后应只有 1 个表头高亮：{state['colState']}"
    assert column["selected"] > 1, f"整列选择只覆盖到一个格子：{state['colState']}"
    assert column["cellSelected"] is True, f"整列选择没有覆盖到单元格：{state['colState']}"

    assert state["clickedRow"] == "ok", f"点不到行号：{state['clickedRow']}"
    assert state["rowOk"] is True, f"点行号后没有整行选中：{state['rowState']}"
    row = json.loads(state["rowState"])
    assert row["heads"] == 1, f"点行号后应只有 1 个行号高亮：{state['rowState']}"

    assert state["deleteClick"] == "ok", f"点不到「删除行」：{state['deleteClick']}"
    assert state["rowDeleted"] is True, f"整行删除没有生效：{state['text']!r}"
    assert state["saved"] == "ok", f"点不到「保存」：{state['saved']}"
    assert state["exited"] is True, "保存后没有退出编辑态"
    assert state["text"] == "香蕉\t5", f"整行删除结果不对：{state['text']!r}"
    assert state["errors"] == [], f"/drive 有前端错误：{state['errors']}"
