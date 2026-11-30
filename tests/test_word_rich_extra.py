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
        await cdp.evaluate(_click_in_viewer_js("在线编辑"))
        await _wait_until(cdp, "document.querySelectorAll('.viewer__toolbar').length === 1")

        selected = await cdp.evaluate(SELECT_FIRST_BLOCK_JS)
        sized = await cdp.evaluate(SET_SIZE_JS)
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

    assert state["sized"] == "ok", f"工具栏里找不到字号下拉：{state['sized']}"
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
