"""视觉 / 响应式 / 设计合规抽查（不依赖截图，全在 HTML 与 CSS 层面断言）。

三条硬约束（架构 §8）：
1. 390 宽（`?viewport=390`）下 `.file-row` 不得有固定列宽，必须可收缩；
2. 除 `tokens.css` 外，样式表不得出现 HEX 色值（只能引用语义令牌）；
3. 模板不得硬编码业务数字（328 / 1,286 / 96），例外只有 T1 设计令牌展示页。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

# 本文件多数用例是纯文本/文件断言（同步），故不设模块级 asyncio 标记；
# asyncio_mode=auto 会自动把 async 用例当协程执行。

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSS_DIR = PROJECT_ROOT / "app" / "static" / "css"
TEMPLATE_DIR = PROJECT_ROOT / "app" / "templates"

HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. 390 宽不横向溢出
# ---------------------------------------------------------------------------


async def test_force_mobile_sets_data_vp(auth_client):
    """`?viewport=390` 让 <html> 挂上 data-vp="390"，供 CSS 精确命中。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    forced = await http_client.get("/space", params={"viewport": "390"})
    normal = await http_client.get("/space")

    assert forced.status_code == 200
    assert 'data-vp="390"' in forced.text
    assert 'data-vp="390"' not in normal.text


def test_file_row_has_no_fixed_column_width():
    """`.file-row` 不含 308px 之类的固定列宽（会导致 390 宽横向溢出）。"""
    css = _read(CSS_DIR / "app.css")

    assert "308px" not in css, "app.css 仍存在 308px 固定列宽"

    default_block = re.search(r"\.file-row \{(.+?)\}", css, re.S)
    assert default_block, "找不到 .file-row 默认样式"
    assert "minmax(0, 1fr)" in default_block.group(1)


def test_390_block_overrides_file_row_to_flexible():
    """`[data-vp="390"]` 块把 .file-row 收敛成 3 列且首列可伸缩。"""
    css = _read(CSS_DIR / "app.css")

    block = re.search(r'html\[data-vp="390"\] \.file-row,(.+?)\}', css, re.S)
    assert block, '缺少 html[data-vp="390"] .file-row 的响应式覆盖'
    chunk = block.group(0)
    assert "minmax(0, 1fr)" in chunk, "390 宽下 .file-row 未使用 minmax(0, 1fr)"
    assert re.search(r"grid-template-columns:\s*18px\s+minmax\(0, 1fr\)\s+auto", chunk)


def test_mobile_media_query_exists_below_640():
    """三档断点中的移动档（<640）存在，并在其中处理 .file-row。"""
    css = _read(CSS_DIR / "app.css")

    mobile_blocks = [
        block
        for block in re.findall(r"@media \(max-width: 639\.98px\) \{(.+?)\n\}", css, re.S)
    ]
    assert mobile_blocks, "缺少 max-width: 639.98px 媒体查询"
    assert any(".file-row" in block for block in mobile_blocks), (
        "移动档未处理 .file-row"
    )


# ---------------------------------------------------------------------------
# 2. HEX 色值只允许出现在 tokens.css
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("filename", ("app.css", "admin.css"))
def test_no_hex_colors_outside_tokens(filename):
    """app.css / admin.css 中出现 HEX 色值即为违规（必须走 var(--color-*)）。"""
    css = _read(CSS_DIR / filename)

    hits = HEX_RE.findall(css)

    assert hits == [], f"{filename} 出现 HEX 色值：{hits[:10]}"


def test_tokens_css_is_the_only_hex_owner():
    """反向确认：tokens.css 里确实定义了原始色板（否则上一条断言可能是空跑）。"""
    css = _read(CSS_DIR / "tokens.css")

    assert len(HEX_RE.findall(css)) >= 10


# ---------------------------------------------------------------------------
# 3. 模板不硬编码业务数字
# ---------------------------------------------------------------------------

ALLOWED_HARDCODE_FILES = {"tokens.html"}  # T1 设计令牌页：色板/字号/组件样例本身要展示具体值


def _template_files() -> list[Path]:
    return sorted(TEMPLATE_DIR.rglob("*.html"))


@pytest.mark.parametrize(
    "pattern,label",
    (
        (re.compile(r"(?<![\d,])328(?![\d,])"), "328"),
        (re.compile(r"1,286|(?<![\d,])1286(?![\d,])"), "1,286"),
        (re.compile(r"(?<![\d.])96(?![\d.%])"), "96"),
    ),
)
def test_no_hardcoded_business_numbers(pattern: re.Pattern, label: str):
    """328 / 1,286 / 96 只能来自查询，模板不允许写死。"""
    offenders: list[str] = []
    for path in _template_files():
        if path.name in ALLOWED_HARDCODE_FILES:
            continue
        for line_no, line in enumerate(_read(path).splitlines(), start=1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(PROJECT_ROOT)}:{line_no}: {line.strip()[:80]}")

    assert offenders == [], f"模板硬编码了 {label}：\n" + "\n".join(offenders)


def test_tokens_page_is_the_documented_exception():
    """确认例外文件确实命中，避免上面的排除规则形同虚设。"""
    tokens_css_like = _read(TEMPLATE_DIR / "tokens.html")

    assert "1,286" in tokens_css_like or "96 MB" in tokens_css_like
