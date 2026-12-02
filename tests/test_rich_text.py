"""Word 富文本（受限 HTML ⇄ docx）与 `/api/files/{id}/content` 的增量行为。

覆盖四层：
1. **消毒**（`sanitize_html`）：XSS 载荷、样式白名单与归一化、体积上限；
2. **往返**（`build_docx_from_html` ⇄ `extract_html_from_docx`）：一份含
   标题/列表/加粗/斜体/下划线/字体/字号/颜色/居中的样本必须逐字符等价；
3. **接口**（`PUT` / `GET /api/files/{id}/content`）：`html` 优先、老的 `text`
   路径不回归、非法入参 422、下载字节是**合法 docx**（能被 zipfile 打开）；
4. **兼容字段**：只改格式不改文字时 `text` 仍与原文一致，HTML 里的脚本既进不了
   `GET html` 也进不了 docx 的 `word/document.xml`。

关于字号换算：`18px` 走 CSS 的 96dpi 约定（1px = 0.75pt）→ `13.5pt`，
与 `office._clean_font_size` 的文档注释一致，**不是** `18pt`。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from app.errors import AppError
from app.models.file import FileNode
from app.services import office
from conftest import LIN_EMAIL, data_of, err_of

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

# 一份"什么都有"的富文本样本（往返测试的主力）
RICH_SAMPLE = (
    '<h1 style="text-align:center;color:#336699">季度总结</h1>'
    '<p style="font-family:Microsoft YaHei;font-size:16px">'
    "<b>加粗</b><i>斜体</i><u>下划线</u>普通文字</p>"
    '<p style="text-align:right">第二段 <span style="color:#ff0000">红色</span></p>'
    "<ul><li>要点一</li><li><b>要点二</b></li></ul>"
    "<ol><li>步骤一</li></ol>"
)

WHITELIST_RAW_STYLE = (
    "font-size:18PX;color:rgb(255,0,0);font-weight:700;"
    "text-align:center;position:fixed;background:url(javascript:1)"
)


async def _new_doc(http_client, kind: str, name: str) -> int:
    """用现成的 `/api/files/doc` 造一个节点，返回 `node_id`。"""
    created = data_of(
        await http_client.post(
            "/api/files/doc",
            json={"owner_type": "user", "kind": kind, "name": name},
        )
    )
    return int(created["node_id"])


async def _put_html(http_client, node_id: int, html: str):
    return await http_client.put(f"/api/files/{node_id}/content", json={"html": html})


async def _get_content(http_client, node_id: int) -> dict:
    return data_of(await http_client.get(f"/api/files/{node_id}/content"))


def _docx_xml(payload: bytes) -> str:
    """从下载字节里取出 `word/document.xml`（同时验证它真的是个 ZIP）。"""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert "word/document.xml" in archive.namelist(), (
            f"下载字节不是 docx：{archive.namelist()[:5]}"
        )
        return archive.read("word/document.xml").decode("utf-8")


# ---------------------------------------------------------------------------
# 1. 消毒
# ---------------------------------------------------------------------------


async def test_sanitize_drops_scripts_handlers_and_unknown_tags():
    """`script` 连内容丢、`onclick` 丢、`a`/`img` 只丢标签保留文字。"""
    out = office.sanitize_html('<script>alert(1)</script><p onclick="x()">文字</p>')
    assert "script" not in out.lower(), f"script 标签未被丢弃：{out}"
    assert "onclick" not in out.lower(), f"事件属性未被丢弃：{out}"
    assert "文字" in out, f"正文被误删：{out}"

    linked = office.sanitize_html('<a href="javascript:alert(1)">x</a>')
    assert "<a" not in linked.lower(), f"a 标签应被丢弃：{linked}"
    assert "javascript" not in linked.lower(), f"href 不应残留：{linked}"
    assert "x" in linked, f"a 里的文字应保留：{linked}"

    image = office.sanitize_html("<img src=x onerror=1>")
    assert "img" not in image.lower(), f"img 标签应被丢弃：{image}"
    assert "onerror" not in image.lower(), f"onerror 不应残留：{image}"

    assert office.sanitize_html("") == "", "空入参应返回空串"


async def test_style_whitelist_normalizes_and_drops_illegal_declarations():
    """白名单内的 4 条声明按 0.75 换算/归一，`position`/`background` 一律丢弃。"""
    out = office.sanitize_html(f'<p style="{WHITELIST_RAW_STYLE}">样式</p>')

    assert "text-align:center" in out, f"对齐（块级）未被保留：{out}"
    assert "font-size:13.5pt" in out, f"18px 应换算成 13.5pt（1px=0.75pt）：{out}"
    assert "color:#ff0000" in out, f"rgb() 应归一成 #rrggbb：{out}"
    assert "font-weight:bold" in out, f"700 应归一成 bold：{out}"
    for banned in ("position", "background", "url", "javascript"):
        assert banned not in out.lower(), f"非法声明 {banned} 未被丢弃：{out}"

    # 属性顺序由 STYLE_ORDER 固定：行内样式挂在 span 上，text-align 留在段落上
    assert out == (
        '<p style="text-align:center">'
        '<span style="font-size:13.5pt;font-weight:bold;color:#ff0000">样式</span>'
        "</p>"
    ), f"规范化结果与 STYLE_ORDER 约定不符：{out}"


async def test_text_decoration_line_alias_survives_docx_roundtrip():
    """删除线：浏览器产出的 `text-decoration-line` 必须归一成 `text-decoration` 并活过往返。

    Chromium / Edge 的 `document.execCommand('strikeThrough')` 落库的是
    `<span style="text-decoration-line: line-through">`，**不是** `<s>`。
    白名单一开始只认 `text-decoration`，于是"编辑器里有删除线 → 保存后消失"（QA P1-1）。
    """
    # ① 四种等价写法 + 两种浏览器实际形态，归一结果必须完全一致
    expected = '<p><span style="text-decoration:line-through">x</span></p>'
    for source in (
        "<p><s>x</s></p>",
        "<p><strike>x</strike></p>",
        '<p><span style="text-decoration: line-through">x</span></p>',
        '<p><span style="text-decoration-line: line-through">x</span></p>',
        '<p><span style="text-decoration-line: line-through;">x</span></p>',
    ):
        assert office.sanitize_html(source) == expected, f"{source!r} 未被归一"

    # ② 归一后的结果必须能活过 sanitize → build_docx → extract
    for source in (
        '<p><span style="text-decoration-line: line-through">删除线</span></p>',
        '<p><span style="text-decoration: underline; text-decoration-line: line-through">两者</span></p>',
    ):
        sanitized = office.sanitize_html(source)
        restored = office.extract_html_from_docx(office.build_docx_from_html(sanitized))
        assert restored == sanitized, (
            "删除线往返丢失\n"
            f"提交后规范化：{sanitized}\n读回后规范化：{restored}"
        )

    # 两种写法并存时取并集（与 `<u><s>` 叠加的合并规则一致），不能互相覆盖
    both = office.sanitize_html(
        '<p><span style="text-decoration: underline; text-decoration-line: line-through">x</span></p>'
    )
    assert "text-decoration:underline line-through" in both, f"下划线被覆盖掉了：{both}"

    # ③ `text-decoration-line: underline` 也要认（新版本 Chromium 的 `underline` 同样是这条属性）
    underlined = office.sanitize_html(
        '<p><span style="text-decoration-line: underline">下划线</span></p>'
    )
    assert "text-decoration:underline" in underlined, f"下划线未被保留：{underlined}"

    # ④ `none` 是"无装饰"，归一后不应该留下空声明
    assert office.sanitize_html(
        '<p><span style="text-decoration-line: none">x</span></p>'
    ) == "<p>x</p>", "`text-decoration-line: none` 应被丢弃"

    # ④b `none` 只能"不加装饰"，不能把已经存在的装饰擦掉：取并集的语义是"多不退少补"
    kept = office.sanitize_html(
        '<p><span style="text-decoration: underline; text-decoration-line: none">x</span></p>'
    )
    assert kept == '<p><span style="text-decoration:underline">x</span></p>', (
        f"`text-decoration-line: none` 擦掉了已有下划线：{kept}"
    )

    # ⑤ `text-decoration-style/-color/-thickness` 不在白名单里，必须丢弃（只留 line 语义）
    dropped = office.sanitize_html(
        '<p><span style="text-decoration-line: underline;text-decoration-style: wavy;'
        'text-decoration-color: #ff0000;text-decoration-thickness: 2px">x</span></p>'
    )
    assert dropped == '<p><span style="text-decoration:underline">x</span></p>', (
        f"装饰线的 style/color/thickness 未被丢弃：{dropped}"
    )


async def test_rich_html_survives_docx_roundtrip():
    """`sanitize → build_docx → extract` 必须与 `sanitize` 的结果逐字符相等。"""
    sanitized = office.sanitize_html(RICH_SAMPLE)
    # 样本本身要真的带上"多段 + 标题 + 列表 + 加粗/斜体/下划线 + 字体/字号/颜色/居中"
    for needle in (
        "<h1",
        "<ul><li>",
        "<ol><li>",
        "font-weight:bold",
        "font-style:italic",
        "text-decoration:underline",
        "font-family:Microsoft YaHei",
        "font-size:12pt",
        "color:#ff0000",
        "text-align:center",
        "text-align:right",
    ):
        assert needle in sanitized, f"样本未覆盖 {needle}：{sanitized}"

    restored = office.extract_html_from_docx(office.build_docx_from_html(RICH_SAMPLE))
    assert restored == sanitized, (
        "HTML → docx → HTML 往返不一致\n"
        f"提交后规范化：{sanitized}\n读回后规范化：{restored}"
    )

    # 二次往返必须稳定（不因一次次保存而漂移）
    again = office.extract_html_from_docx(office.build_docx_from_html(restored))
    assert again == restored, "二次往返发生漂移"


async def test_rich_html_rejects_oversize_payload():
    """超过 256KB 的 HTML 在服务层就被 `AppError(422)` 拦住。"""
    oversize = "<p>" + "x" * (office.RICH_MAX_BYTES + 1) + "</p>"
    with pytest.raises(AppError) as info:
        office.sanitize_html(oversize)
    assert info.value.code == "VALIDATION_ERROR"
    assert info.value.status_code == 422

    with pytest.raises(AppError):
        office.build_docx_from_html(oversize)


# ---------------------------------------------------------------------------
# 2. 接口往返
# ---------------------------------------------------------------------------


async def test_word_html_put_get_download_roundtrip(auth_client, dbsession):
    """PUT html → 200/kind=word/size>0 → GET html 语义一致 + text 非空 → 下载是合法 docx。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-rich-roundtrip")

    html = (
        '<h2 style="text-align:center">季度总结</h2>'
        "<p><b>加粗</b>与<u>下划线</u></p>"
        "<ul><li>要点一</li></ul>"
    )
    saved = data_of(await _put_html(client, node_id, html))
    assert saved["kind"] == "word", f"保存响应应回 kind=word：{saved}"
    assert saved["size"] > 0, f"保存后体积必须 > 0：{saved}"

    content = await _get_content(client, node_id)
    assert content["kind"] == "word"
    assert content["html"] == office.sanitize_html(html), (
        f"GET html 与提交内容的规范化结果不一致：{content['html']}"
    )
    assert content["text"].strip(), "兼容字段 text 不应为空"
    assert "季度总结" in content["text"], f"text 丢了标题：{content['text']!r}"

    # 元数据跟着落到库里（不是只改了内存对象）
    await dbsession.rollback()
    node = await dbsession.get(FileNode, node_id)
    assert node is not None
    assert int(node.size) == saved["size"], "落库体积与响应体积不一致"
    assert node.mime == office.spec_of("word")["mime"], f"mime 应回到 docx：{node.mime}"

    downloaded = await client.get(f"/api/files/{node_id}/download")
    assert downloaded.status_code == 200
    xml = _docx_xml(downloaded.content)
    assert "季度总结" in xml, "下载的 docx 正文里没有标题文字"


async def test_strikethrough_survives_real_put_and_get(auth_client):
    """端到端：把浏览器产出的 `text-decoration-line` 真的 PUT 上去，再 GET 回来还在。

    这是 P1-1 的复现路径（编辑器 → `PUT /api/files/{id}/content` → 重新打开）：
    只看 `sanitize_html` 的单元断言不够，要证明落库字节（docx）里也保住了删除线。
    """
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-strike-e2e")

    # 完全照抄 Chromium `execCommand('strikeThrough')` 的产出形态
    html = (
        '<p><span style="text-decoration-line: line-through">这是新建文档</span></p>'
        "<p>第二段</p>"
    )
    saved = data_of(await _put_html(client, node_id, html))
    assert saved["size"] > 0, f"保存后体积必须 > 0：{saved}"

    content = await _get_content(client, node_id)
    assert content["html"] == (
        '<p><span style="text-decoration:line-through">这是新建文档</span></p><p>第二段</p>'
    ), f"GET html 丢了删除线：{content['html']}"

    # 落库的 docx 里必须有 strike 标记，否则重新下载/预览还是"没删除线"
    downloaded = await client.get(f"/api/files/{node_id}/download")
    assert downloaded.status_code == 200
    xml = _docx_xml(downloaded.content)
    assert "<w:strike" in xml, f"docx 的 document.xml 里没有 <w:strike>：{xml[:400]}"


async def test_text_path_still_works_and_bad_payloads_are_422(auth_client):
    """老 `{"text}` 路径不回归；空 body / 非字符串 / 非 Word 收到 html 均为 422。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-rich-text-path")

    saved = data_of(
        await client.put(f"/api/files/{node_id}/content", json={"text": "第一行\n第二行"})
    )
    assert saved["kind"] == "word"
    content = await _get_content(client, node_id)
    assert content["text"].splitlines()[:2] == ["第一行", "第二行"], (
        f"纯文本路径内容不对：{content['text']!r}"
    )
    assert content["html"].startswith("<p>"), f"Word 仍应给出 html：{content['html']}"

    empty = await client.put(f"/api/files/{node_id}/content", json={})
    assert empty.status_code == 422, f"空 body 应 422，实际 {empty.status_code}"
    assert err_of(empty)["code"] == "VALIDATION_ERROR"

    not_string = await client.put(f"/api/files/{node_id}/content", json={"html": 1})
    assert not_string.status_code == 422, f"html 非字符串应 422，实际 {not_string.status_code}"

    # Excel 收到 html 且没有 text：没有可写的纯文本，按参数错误拒绝
    excel_id = await _new_doc(client, "excel", "qa-rich-excel")
    rejected = await _put_html(client, excel_id, "<p>x</p>")
    assert rejected.status_code == 422, (
        f"excel 只给 html 应 422，实际 {rejected.status_code}：{rejected.text[:200]}"
    )

    # 文件夹
    folder = data_of(
        await client.post(
            "/api/folders", json={"owner_type": "user", "name": "qa-rich-folder"}
        )
    )
    folder_put = await _put_html(client, int(folder["node_id"]), "<p>x</p>")
    assert folder_put.status_code == 422, (
        f"文件夹应 422，实际 {folder_put.status_code}：{folder_put.text[:200]}"
    )


async def test_empty_html_keeps_at_least_one_paragraph(auth_client):
    """空串 / 无标签 html 都不能 500，且读回来的 html 至少有一个段落。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-rich-empty")

    empty = await _put_html(client, node_id, "")
    assert empty.status_code == 200, f"空内容不应失败：{empty.text[:300]}"
    blank = await _get_content(client, node_id)
    assert blank["html"].startswith("<p>"), f"空文档应回一个空段落：{blank['html']!r}"
    assert blank["text"] == "", f"空文档的 text 应为空串：{blank['text']!r}"

    plain = await _put_html(client, node_id, "无标签的纯文本")
    assert plain.status_code == 200
    wrapped = await _get_content(client, node_id)
    assert wrapped["html"] == "<p>无标签的纯文本</p>", (
        f"无标签内容应被包成段落：{wrapped['html']!r}"
    )


# ---------------------------------------------------------------------------
# 3. 独立探索（XSS 全链路、兼容字段、html 优先、0 段落 docx）
# ---------------------------------------------------------------------------


async def test_xss_payload_never_reaches_html_or_docx(auth_client):
    """脚本走完整 API：GET html 与下载的 docx 正文里都不能有脚本残留。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-rich-xss")

    payload = (
        "<p>安全正文</p>"
        '<script>alert("xss")</script>'
        '<img src=x onerror="alert(2)">'
        '<a href="javascript:alert(3)">链接文字</a>'
        '<p onclick="alert(4)">带事件</p>'
    )
    assert (await _put_html(client, node_id, payload)).status_code == 200

    html = (await _get_content(client, node_id))["html"]
    for banned in ("<script", "alert(", "onerror", "javascript", "onclick"):
        assert banned not in html.lower(), f"GET html 残留 {banned}：{html}"
    assert "安全正文" in html, f"正文被误删：{html}"

    xml = _docx_xml((await client.get(f"/api/files/{node_id}/download")).content).lower()
    for banned in ("alert(", "onerror", "javascript", "<script"):
        assert banned not in xml, f"docx 正文残留 {banned}"
    assert "安全正文" in xml


async def test_formatting_only_change_keeps_text_field(auth_client):
    """只改标题格式、不改文字：兼容字段 `text` 必须与原文逐行一致。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-rich-text-compat")

    plain = "标题\n正文一段\n正文二段"
    assert (
        await client.put(f"/api/files/{node_id}/content", json={"text": plain})
    ).status_code == 200
    before = (await _get_content(client, node_id))["text"]
    assert before == plain, f"纯文本写入后读回不一致：{before!r}"

    restyled = (
        '<h1 style="text-align:center;color:#c00">标题</h1>'
        "<p>正文一段</p><p>正文二段</p>"
    )
    assert (await _put_html(client, node_id, restyled)).status_code == 200

    content = await _get_content(client, node_id)
    assert content["text"] == before, (
        f"只改格式却改了 text：期望 {before!r}，实际 {content['text']!r}"
    )
    assert "<h1" in content["html"] and "text-align:center" in content["html"], (
        f"格式没存下来：{content['html']}"
    )


async def test_html_wins_when_both_html_and_text_given(auth_client):
    """同时给 html 与 text 时以 html 为准（Word 编辑器只会给 html）。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-rich-priority")

    saved = data_of(
        await client.put(
            f"/api/files/{node_id}/content",
            json={"html": "<p>富文本内容</p>", "text": "纯文本旧值"},
        )
    )
    assert saved["kind"] == "word"

    content = await _get_content(client, node_id)
    assert content["text"] == "富文本内容", f"应取 html 的文字：{content['text']!r}"
    assert "纯文本旧值" not in content["html"], (
        f"html 未优先：{content['html']!r}"
    )


async def test_zero_paragraph_docx_reads_without_error(auth_client):
    """0 段落的 docx（Word 允许但 python-docx 默认不会生成）读取不应 500。"""
    from docx import Document

    document = Document()
    for paragraph in list(document.paragraphs):
        paragraph._element.getparent().remove(paragraph._element)
    buffer = io.BytesIO()
    document.save(buffer)

    client = await auth_client(LIN_EMAIL)
    uploaded = data_of(
        await client.post(
            "/api/files/upload",
            files={
                "file": (
                    "qa-empty.docx",
                    buffer.getvalue(),
                    office.spec_of("word")["mime"],
                )
            },
            data={"owner_type": "user"},
        )
    )
    node_id = int(uploaded["node_id"])

    response = await client.get(f"/api/files/{node_id}/content")
    assert response.status_code == 200, (
        f"0 段落 docx 读取不应 500：{response.status_code} {response.text[:300]}"
    )
    content = data_of(response)
    assert content["kind"] == "word"
    assert content["text"] == "", f"0 段落 docx 的 text 应为空：{content['text']!r}"
    assert isinstance(content["html"], str), "html 字段必须是字符串"

    # 空文档仍可写入（不因为"源文件没段落"而拒绝）
    assert (await _put_html(client, node_id, "<p>写入第一段</p>")).status_code == 200
    assert (await _get_content(client, node_id))["text"] == "写入第一段"


# ---------------------------------------------------------------------------
# 5. 上下标（`vertical-align`）
# ---------------------------------------------------------------------------


async def test_superscript_subscript_survive_docx_roundtrip():
    """`vertical-align:super/sub` 必须活过 sanitize → docx → extract，且非法值被丢弃。"""
    source = (
        "<p>质能方程 E=mc"
        '<span style="vertical-align:super">2</span>'
        "，水分子 H"
        '<span style="vertical-align:sub">2</span>O</p>'
    )
    sanitized = office.sanitize_html(source)

    assert "vertical-align:super" in sanitized, f"上标未被保留：{sanitized}"
    assert "vertical-align:sub" in sanitized, f"下标未被保留：{sanitized}"

    restored = office.extract_html_from_docx(office.build_docx_from_html(sanitized))
    assert restored == sanitized, (
        "上下标往返不一致\n"
        f"提交后规范化：{sanitized}\n读回后规范化：{restored}"
    )

    # 二次往返必须稳定
    again = office.extract_html_from_docx(office.build_docx_from_html(restored))
    assert again == restored, "上下标二次往返发生漂移"

    # 白名单之外的对齐值（top/middle/baseline）一律丢弃
    dropped = office.sanitize_html(
        '<p><span style="vertical-align:middle">x</span></p>'
    )
    assert dropped == "<p>x</p>", f"非法 vertical-align 未被丢弃：{dropped}"


async def test_superscript_survives_real_put_and_get(auth_client):
    """端到端：PUT 带上标 HTML，GET 回来还在，落库 docx 里必须有 vertAlign。"""
    client = await auth_client(LIN_EMAIL)
    node_id = await _new_doc(client, "word", "qa-superscript-e2e")

    html = (
        "<p>平方：x"
        '<span style="vertical-align:super">2</span>'
        "，下标：H"
        '<span style="vertical-align:sub">2</span>O</p>'
    )
    saved = data_of(await _put_html(client, node_id, html))
    assert saved["size"] > 0, f"保存后体积必须 > 0：{saved}"

    content = await _get_content(client, node_id)
    assert content["html"] == office.sanitize_html(html), (
        f"GET html 丢了上下标：{content['html']}"
    )

    downloaded = await client.get(f"/api/files/{node_id}/download")
    assert downloaded.status_code == 200
    xml = _docx_xml(downloaded.content)
    assert 'w:val="superscript"' in xml, f"docx 里没有上标标记：{xml[:400]}"
    assert 'w:val="subscript"' in xml, f"docx 里没有下标标记：{xml[:400]}"


# ---------------------------------------------------------------------------
# 6. 段落缩进 / 行距 / 文字高亮（本次新增的富文本能力）
# ---------------------------------------------------------------------------


async def test_indent_line_height_and_highlight_survive_docx_roundtrip():
    """`margin-left` / `line-height`（块级）与 `background-color`（run 级）必须能往返。"""
    source = (
        '<p style="margin-left:24pt;line-height:1.5">'
        '<span style="background-color:#ffff00">高亮</span>正文</p>'
        '<h2 style="margin-left:48px">缩进标题</h2>'
    )
    sanitized = office.sanitize_html(source)

    assert "margin-left:24pt" in sanitized, f"段落缩进未保留：{sanitized}"
    assert "line-height:1.5" in sanitized, f"行距未保留：{sanitized}"
    assert "background-color:#ffff00" in sanitized, f"文字高亮未保留：{sanitized}"
    assert "margin-left:36pt" in sanitized, f"48px 应换算成 36pt：{sanitized}"

    restored = office.extract_html_from_docx(office.build_docx_from_html(sanitized))
    assert restored == sanitized, (
        "缩进/行距/高亮往返不一致\n"
        f"提交后规范化：{sanitized}\n读回后规范化：{restored}"
    )

    # 非法值一律丢弃：行距超范围、缩进用 em、背景只给 url 写法
    dirty = office.sanitize_html(
        '<p style="line-height:5;margin-left:2em">x</p>'
        '<p><span style="background:url(javascript:1)">y</span></p>'
    )
    assert "line-height" not in dirty, f"超范围行距未被丢弃：{dirty}"
    assert "margin-left" not in dirty, f"非法单位缩进未被丢弃：{dirty}"
    assert "background" not in dirty.lower(), f"非白名单背景写法未被丢弃：{dirty}"


async def test_excel_formula_with_commas_is_not_split_into_cells():
    """以 `=` 开头的公式按整格保存：`=SUM(A1,A2)` 的逗号是参数分隔符，不是列分隔符。"""
    row = '=SUM(A1,A2)\t=IF(B1>0,"是","否")'
    data = office.build_bytes(office.KIND_EXCEL, row)
    assert office.extract_text(office.KIND_EXCEL, data) == row, "多列公式往返丢字符"

    single = "=SUM(A1:A5)"
    data = office.build_bytes(office.KIND_EXCEL, single)
    assert office.extract_text(office.KIND_EXCEL, data) == single, (
        "单列公式被逗号拆成两格（或保存后公式丢失）"
    )
