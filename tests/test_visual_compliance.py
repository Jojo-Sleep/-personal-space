"""视觉 / 设计合规抽查（不依赖截图，全在 CSS 与 Vue 源码层面断言）。
三条硬约束（架构 §8 / 迁移设计 §4.3、§9.2）：
1. 390 宽下 `.file-row` 不得有固定列宽，必须可收缩（否则移动端横向溢出）；
2. 除 `tokens.css` 外，样式表不得出现 HEX 色值（只能引用语义令牌）；
3. 前端源码不得硬编码业务数字（328 / 1,286 / 96），例外只有 T1 设计令牌展示页。

与 SSR 版的差别：
- 「`?viewport=390` 让服务端注入 `data-vp`」这条随 SSR 一起消失了 ——
  现在由 `frontend/index.html` 的内联脚本读 `location.search` 同步，
  真实效果改由 `test_responsive_cdp.py` 在浏览器里量（更可信）；
- 「模板不硬编码业务数字」的扫描目录从 `app/templates` 换成 `frontend/src`，
  且必须先剥掉注释（`SpaceView.vue` 的注释里就写着 328 作反例说明）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSS_DIR = PROJECT_ROOT / "frontend" / "public" / "css"
SRC_DIR = PROJECT_ROOT / "frontend" / "src"

HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b")

# T1 设计令牌页要展示具体色板 / 字号 / 组件样例，是唯一允许硬编码业务数字的文件
ALLOWED_HARDCODE_FILES = {"TokensView.vue"}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _strip_comments(text: str) -> str:
    """剥掉 HTML / 块 / 行注释，避免注释里的反例数字被当成硬编码。"""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(
        line for line in text.splitlines() if not line.strip().startswith(("//", "*"))
    )


# ---------------------------------------------------------------------------
# 1. 390 宽不横向溢出（CSS 层；真实排版见 CDP）
# ---------------------------------------------------------------------------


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

    mobile_blocks = re.findall(r"@media \(max-width: 639\.98px\) \{(.+?)\n\}", css, re.S)
    assert mobile_blocks, "缺少 max-width: 639.98px 媒体查询"
    assert any(".file-row" in block for block in mobile_blocks), "移动档未处理 .file-row"


def test_spa_stylesheet_does_not_override_design_system():
    """`spa.css` 只放 SPA 独有样式，**不得**重新定义 app.css 的组件类（§4.2）。"""
    spa_css = _read(SRC_DIR / "styles" / "spa.css")
    app_css = _read(CSS_DIR / "app.css")

    component_classes = re.findall(r"^\.([a-z][a-z0-9-]{3,})\s*\{", app_css, re.M)
    overridden = [
        name
        for name in set(component_classes)
        if re.search(rf"^\.{re.escape(name)}\s*\{{", spa_css, re.M)
    ]
    assert overridden == [], f"spa.css 覆盖了设计系统类：{overridden[:10]}"


def test_viewport_override_is_done_in_built_index():
    """`?viewport=390` 的同步逻辑必须留在 `frontend/index.html` 内联脚本里（挂 `<html>`）。"""
    html = _read(PROJECT_ROOT / "frontend" / "index.html")

    assert "viewport" in html and "dataset.vp" in html
    assert "documentElement" in html, "data-vp 必须挂 <html>，否则 app.css 的 390 覆盖不生效"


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
# 3. 前端源码不硬编码业务数字
# ---------------------------------------------------------------------------

HARDCODE_PATTERNS = (
    (re.compile(r"(?<![\d,])328(?![\d,])"), "328"),
    (re.compile(r"1,286|(?<![\d,])1286(?![\d,])"), "1,286"),
    # 96 是「共享文件数」的业务数字；`96px` 这类 CSS 长度不是业务数据，
    # 所以 lookahead 里额外排除长度单位（否则每加一处 96px 栅格都会误报）
    (re.compile(r"(?<![\d.])96(?![\d.%]|px|em|rem|vh|vw|deg)"), "96"),
)


def _source_files() -> list[Path]:
    return sorted(
        path for path in SRC_DIR.rglob("*") if path.suffix in {".vue", ".js"} and path.is_file()
    )


@pytest.mark.parametrize("pattern,label", HARDCODE_PATTERNS, ids=[p[1] for p in HARDCODE_PATTERNS])
def test_no_hardcoded_business_numbers(pattern: re.Pattern, label: str):
    """328 / 1,286 / 96 只能来自接口，Vue 组件不允许写死。"""
    offenders: list[str] = []
    for path in _source_files():
        if path.name in ALLOWED_HARDCODE_FILES:
            continue
        for line_no, line in enumerate(_strip_comments(_read(path)).splitlines(), start=1):
            if pattern.search(line):
                offenders.append(
                    f"{path.relative_to(PROJECT_ROOT)}:{line_no}: {line.strip()[:80]}"
                )

    assert offenders == [], f"前端源码硬编码了 {label}：\n" + "\n".join(offenders)


def test_tokens_view_is_the_documented_exception():
    """确认例外文件确实命中，避免上面的排除规则形同虚设。"""
    tokens_view = _read(SRC_DIR / "views" / "TokensView.vue")

    assert "1,286" in tokens_view or "96 MB" in tokens_view
    assert "token" in tokens_view.lower()


def test_no_legacy_template_or_island_references():
    """旧前端资源引用必须为 0（`/static/js/`、`macros.html`、`extends "base.html"`）。

    注释先剥掉：`frontend/src/utils/markdown.js` 的注释里写明了「从 app/static/js/notes.js
    搬来」，那是溯源说明，不是引用。本文件自身也排除（它要写出这些模式串）。
    """
    legacy = re.compile(r"/static/js/|macros\.html|extends \"base\.html\"")
    this_file = Path(__file__).resolve()
    offenders: list[str] = []
    for base in (PROJECT_ROOT / "app", PROJECT_ROOT / "frontend" / "src", PROJECT_ROOT / "tests"):
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in {".py", ".js", ".vue", ".html", ".css"}:
                continue
            if "node_modules" in path.parts or path.resolve() == this_file:
                continue
            for line_no, line in enumerate(_strip_comments(_read(path)).splitlines(), start=1):
                if legacy.search(line):
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)}:{line_no}")
    assert offenders == [], "仍有旧前端引用：\n" + "\n".join(offenders)
