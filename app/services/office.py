"""Office 文档服务：`kind` ↔ 扩展名/MIME ↔ 字节 ↔ 纯文本 的纯函数集合。

本模块**不碰数据库、不碰存储**，只做「文本 ⇄ 二进制」的转换，因此可以被
API 层、服务层、测试、脚本任意复用，也不会有事务边界的问题。

设计取舍（重要，先读再改）：
    在线编辑的模型是**纯文本**，不是富文本/单元格/幻灯片对象树。
    用户打开编辑器看到的是 `extract_text()` 抽出来的一段文本，保存时
    `build_bytes()` 用它**整份重写**文件。

    为什么这么设计：
    1. 前端只需要一个 `<textarea>`，不需要引入富文本编辑器、也不需要
       在浏览器里解析 OOXML；
    2. 转换逻辑集中在本模块，编辑一次 = 一次完整重建，不会产生
       「增量修改把文件改坏」的中间态；
    3. 代价是**格式保真度有限**：Word 里原有的字体/图片/样式、Excel 里的
       公式与图表、PPT 里的版式与图片，在被编辑并保存后会丢失（只剩文本）。
       对演示版（PRD 定位是「能打开、能看到内容、能改字」）这是可接受的，
       对生产环境应替换成「浏览器端 OOXML 增量编辑 + 服务端只做校验」。

    正因为是整份重写，往返（round-trip）语义被刻意收敛为：
        extract_text(kind, build_bytes(kind, t)) ≈ t（允许尾部空行差异）
    归一化差异只有一个已知点：Excel 的行内分隔符统一为 `\\t`
    （见 `build_bytes` 的 excel 分支说明）。
"""

from __future__ import annotations

import html as html_lib
import io
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from app.errors import AppError

# ---- 可在线编辑的文档类型 ----
KIND_WORD = "word"
KIND_EXCEL = "excel"
KIND_PPT = "ppt"
KIND_TEXT = "text"

DOC_KINDS: tuple[str, ...] = (KIND_WORD, KIND_EXCEL, KIND_PPT, KIND_TEXT)

# 明确表示「认不出 / 不支持在线编辑」，与 DOC_KINDS 互斥，调用方用它做分支
KIND_UNSUPPORTED = "unsupported"

# PPT 分页符：单独一行 `---`。选它是因为 Markdown 用户已经习惯，且不会
# 和正文里的普通破折号冲突（要求整行恰好是三个短横）。
PPT_PAGE_SEPARATOR = "---"

# Excel 单元格写入的默认工作表名
SHEET_TITLE = "Sheet1"

_SPECS: dict[str, dict[str, str]] = {
    KIND_WORD: {
        "ext": ".docx",
        "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "default_name": "新建文档.docx",
        "label": "Word 文档",
    },
    KIND_EXCEL: {
        "ext": ".xlsx",
        "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "default_name": "新建表格.xlsx",
        "label": "Excel 表格",
    },
    KIND_PPT: {
        "ext": ".pptx",
        "mime": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "default_name": "新建演示.pptx",
        "label": "PPT 演示",
    },
    KIND_TEXT: {
        "ext": ".txt",
        "mime": "text/plain",
        "default_name": "新建文本.txt",
        "label": "文本文档",
    },
}

# 扩展名 → kind。**扩展名优先于 MIME**：上传件的 MIME 经常是
# `application/octet-stream`（浏览器不肯猜），而扩展名才是用户意图。
_EXT_KINDS: dict[str, str] = {
    # Word
    "docx": KIND_WORD,
    "doc": KIND_WORD,
    # Excel：csv 归到表格，因为按行列编辑才是它的自然形态
    "xlsx": KIND_EXCEL,
    "xls": KIND_EXCEL,
    "csv": KIND_EXCEL,
    # PPT
    "pptx": KIND_PPT,
    "ppt": KIND_PPT,
    # 纯文本（代码/配置也按文本处理，能看能改就行）
    "txt": KIND_TEXT,
    "text": KIND_TEXT,
    "md": KIND_TEXT,
    "markdown": KIND_TEXT,
    "log": KIND_TEXT,
    "json": KIND_TEXT,
    "yml": KIND_TEXT,
    "yaml": KIND_TEXT,
    "toml": KIND_TEXT,
    "ini": KIND_TEXT,
    "conf": KIND_TEXT,
    "cfg": KIND_TEXT,
    "py": KIND_TEXT,
    "js": KIND_TEXT,
    "ts": KIND_TEXT,
    "vue": KIND_TEXT,
    "css": KIND_TEXT,
    "scss": KIND_TEXT,
    "html": KIND_TEXT,
    "htm": KIND_TEXT,
    "xml": KIND_TEXT,
    "sql": KIND_TEXT,
    "sh": KIND_TEXT,
}

# MIME 兜底（扩展名认不出时才看）
_MIME_KINDS: dict[str, str] = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": KIND_WORD,
    "application/msword": KIND_WORD,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": KIND_EXCEL,
    "application/vnd.ms-excel": KIND_EXCEL,
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": KIND_PPT,
    "application/vnd.ms-powerpoint": KIND_PPT,
    "application/json": KIND_TEXT,
    "application/xml": KIND_TEXT,
    "application/javascript": KIND_TEXT,
    "application/sql": KIND_TEXT,
    "application/x-sh": KIND_TEXT,
    "application/x-yaml": KIND_TEXT,
    "application/yaml": KIND_TEXT,
}


# ---------------------------------------------------------------------------
# 元信息
# ---------------------------------------------------------------------------


def spec_of(kind: str) -> dict[str, str]:
    """返回某个 kind 的 `{ext, mime, default_name, label}`。

    为什么不直接暴露 `_SPECS` 的字典本身：调用方拿到的是副本，
    避免有人 `spec["ext"] = "..."` 就地改坏全局常量（这类 bug 极难定位）。

    Raises:
        AppError: kind 不是 DOC_KINDS 之一时抛 422，让非法枚举在入口就被拒绝。
    """
    spec = _SPECS.get(kind or "")
    if spec is None:
        raise AppError("VALIDATION_ERROR", f"不支持的文档类型：{kind}", 422)
    return dict(spec)


def is_doc_kind(kind: str | None) -> bool:
    """kind 是否属于可在线编辑的四种类型。"""
    return (kind or "") in DOC_KINDS


def detect_kind(node_name: str, mime: str | None = None) -> str | None:
    """按文件名扩展名优先、MIME 兜底推断 kind；认不出返回 `None`。

    扩展名优先是刻意的：`.zip` 这类压缩包的 MIME 是 `application/zip`，
    但很多 `.docx` 上传件的 MIME 是 `application/octet-stream`；
    反过来以扩展名为准，用户「把 xlsx 改名成 .txt」也能按文本打开。

    Args:
        node_name: 文件名（可带路径，只看最后一段的扩展名）。
        mime: 可选的 MIME，扩展名认不出时用。

    Returns:
        `word` / `excel` / `ppt` / `text`，或 `None`。
    """
    name = (node_name or "").strip().lower()
    if "." in name:
        ext = name.rsplit(".", 1)[-1].strip()
        kind = _EXT_KINDS.get(ext)
        if kind:
            return kind

    clean_mime = (mime or "").split(";")[0].strip().lower()
    if clean_mime:
        kind = _MIME_KINDS.get(clean_mime)
        if kind:
            return kind
        if clean_mime.startswith("text/"):
            return KIND_TEXT
    return None


def template_text(kind: str) -> str:
    """新建文档时的初始内容（务必非空：`file.upload()` 会拒绝空文件）。

    每个模板都只有一两行「引导语」，用户删掉它开始写就行；
    Excel 直接给一行表头 + 一行示例，因为空表格对用户没有任何提示价值。

    Raises:
        AppError: kind 非法（422）。
    """
    spec = spec_of(kind)
    if kind == KIND_WORD:
        return f"新建文档\n这是 {spec['label']} 的初始内容，直接替换成你自己的文字即可。\n"
    if kind == KIND_EXCEL:
        # 用逗号分隔——纯文本里打逗号比打 Tab 自然，`build_bytes` 会把逗号拆成列
        return "项目,数量\n示例,1\n"
    if kind == KIND_PPT:
        return (
            "第 1 页标题\n第一条要点\n第二条要点\n"
            f"{PPT_PAGE_SEPARATOR}\n"
            "第 2 页标题\n单独一行 --- 用于分页\n"
        )
    return "（新文本文件，直接在这里开始输入）\n"


# ---------------------------------------------------------------------------
# 生成：纯文本 → 真实可打开的 Office 文件
# ---------------------------------------------------------------------------


def build_bytes(kind: str, text: str) -> bytes:
    """把纯文本渲染成对应格式的**真实文件字节**。

    四种格式的文本映射规则：
      - word：一行 → 一个段落（空行也保留成空段落，这样用户的空行不会丢）；
      - excel：一行 → 一行单元格；行内优先按 `\\t` 拆列，没有 `\\t` 时按 `,` 拆列；
      - ppt：单独一行的 `---` 分页，每页第一行是标题，其余行是要点；
      - text：直接 UTF-8 编码。

    Args:
        kind: DOC_KINDS 之一。
        text: 编辑框里的纯文本（`\\n` 换行）。

    Returns:
        文件字节（可被 Word / Excel / PowerPoint 直接打开）。

    Raises:
        AppError: kind 非法（422）。
    """
    spec = spec_of(kind)
    payload = _normalize_newlines(text or "")
    if kind == KIND_TEXT:
        return payload.encode("utf-8")
    if kind == KIND_WORD:
        return _build_docx(payload)
    if kind == KIND_EXCEL:
        return _build_xlsx(payload)
    return _build_pptx(payload, spec["label"])


def _build_docx(text: str) -> bytes:
    """逐行写入段落（`python-docx` 的默认模板自带 Normal 样式，够用）。"""
    from docx import Document

    document = Document()
    for line in text.split("\n"):
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _split_cells(line: str) -> list[str]:
    """一行 → 单元格列表：优先 Tab（复制粘贴表格的天然分隔符），其次逗号。

    这里也是**唯一**会让往返不完全等价的点：输入 `a,b` 会变成两列，
    再读出来是 `a\\tb`。这是功能而不是 bug——用户打逗号的意图就是分成两列。

    例外：以 `=` 开头的一行按整格处理，不再按逗号拆。Excel 公式里
    `=SUM(A1,A2)` / `=IF(A1>0,"是","否")` 的逗号是参数分隔符，拆开就会
    把一条公式切成两个坏单元格（单列公式保存后再打开必然出错）。
    """
    if line.startswith("="):
        return [line]
    if "\t" in line:
        return line.split("\t")
    if "," in line:
        return line.split(",")
    return [line]


def _cell_value(cell: str) -> Any:
    """空串写成真正的空单元格（而不是空字符串），否则 Excel 里会看到一堆空文本。"""
    return cell if cell != "" else None


def _build_xlsx(text: str) -> bytes:
    """逐行写入活动工作表，从 A1 起。"""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_TITLE
    for row_index, line in enumerate(text.split("\n"), start=1):
        for column_index, cell in enumerate(_split_cells(line), start=1):
            value = _cell_value(cell)
            if value is None:
                continue
            sheet.cell(row=row_index, column=column_index, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _split_pages(text: str) -> list[list[str]]:
    """按「整行恰好是 `---`」切页；至少返回一页。"""
    pages: list[list[str]] = []
    current: list[str] = []
    for line in text.split("\n"):
        if line.strip() == PPT_PAGE_SEPARATOR:
            pages.append(current)
            current = []
            continue
        current.append(line)
    pages.append(current)
    return pages


def _build_pptx(text: str, label: str) -> bytes:
    """每页用「标题 + 内容」版式（layout[1]），标题占位符放第一行。"""
    from pptx import Presentation

    presentation = Presentation()
    layout = presentation.slide_layouts[1]  # 1 = Title and Content
    for lines in _split_pages(text):
        slide = presentation.slides.add_slide(layout)
        bullets = list(lines)
        title = bullets.pop(0) if bullets else ""
        title_shape = slide.shapes.title
        if title_shape is not None:
            title_shape.text = title
        body_shape = slide.placeholders[1]
        frame = body_shape.text_frame
        # 清掉占位符自带的空段落，否则会多出一行空要点
        frame.clear()
        for index, line in enumerate(bullets):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.text = line
        if not bullets:
            # 一页只有标题时保留一个空段落，避免 `frame.clear()` 后段落为空列表
            frame.paragraphs[0].text = ""
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# 抽取：真实文件字节 → 纯文本（必须与 build_bytes 可往返）
# ---------------------------------------------------------------------------


def extract_text(kind: str, data: bytes) -> str:
    """从文件字节里抽出纯文本，规则与 `build_bytes` 严格对称。

    Args:
        kind: DOC_KINDS 之一。
        data: 文件字节（可能是用户上传的真实文件）。

    Returns:
        纯文本（`\\n` 换行）。

    Raises:
        AppError: kind 非法，或字节无法解析（`VALIDATION_ERROR` 422）。
            非 AppError 一律在这里被捕获转成 422，**绝不让底层库异常冒到 500**
            ——损坏文件是用户输入问题，不是服务端故障。
    """
    spec = spec_of(kind)
    payload = data or b""
    if kind == KIND_TEXT:
        # 容错解码：老文件可能是 GBK，替换字符比 500 好得多
        return payload.decode("utf-8", errors="replace")
    if kind == KIND_WORD:
        return _guard(label=spec["label"], parser=_extract_docx, data=payload)
    if kind == KIND_EXCEL:
        return _guard(label=spec["label"], parser=_extract_xlsx, data=payload)
    return _guard(label=spec["label"], parser=_extract_pptx, data=payload)


def _guard(label: str, parser, data: bytes) -> str:  # noqa: ANN001 - 内部工具
    """统一的解析异常兜底。"""
    try:
        return parser(data)
    except AppError:
        raise
    except Exception as error:  # noqa: BLE001 - 任何库异常都视为「文件损坏」
        raise AppError(
            "VALIDATION_ERROR", f"文档已损坏或不是有效的 {label}", 422
        ) from error


def _extract_docx(data: bytes) -> str:
    """所有段落文本按行拼接（与 `_build_docx` 的一行一段对称）。"""
    from docx import Document

    document = Document(io.BytesIO(data))
    return "\n".join(paragraph.text for paragraph in document.paragraphs)


def _cell_text(value: Any) -> str:
    """单元格值 → 文本（整数值的 float 不打 `.0`，避免 1 → "1.0"）。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _extract_xlsx(data: bytes) -> str:
    """逐行把单元格用 `\\t` 拼起来；整行全空输出空行，末尾空行丢弃。"""
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), data_only=False, read_only=True)
    try:
        sheet = workbook.active
        rows: list[str] = []
        for row in sheet.iter_rows(values_only=True):
            cells = [_cell_text(value) for value in row]
            # 行尾的空单元格不输出，否则 `项目\\t数量\\t\\t\\t` 会带一堆尾巴
            while cells and cells[-1] == "":
                cells.pop()
            rows.append("\t".join(cells))
    finally:
        workbook.close()
    while rows and rows[-1] == "":
        rows.pop()
    return "\n".join(rows)


def _extract_pptx(data: bytes) -> str:
    """每页：标题行在前、要点在后；页与页之间插一行 `---`。"""
    from pptx import Presentation

    presentation = Presentation(io.BytesIO(data))
    page_texts: list[str] = []
    for slide in presentation.slides:
        title_shape = slide.shapes.title
        # 形状代理对象每次访问都会重新构造，`is` 比较不可靠，用 shape_id 排除标题
        title_id = title_shape.shape_id if title_shape is not None else None
        title = (title_shape.text if title_shape is not None else "") or ""
        lines: list[str] = [title]
        for shape in slide.shapes:
            if shape.shape_id == title_id or not getattr(shape, "has_text_frame", False):
                continue
            for paragraph in shape.text_frame.paragraphs:
                lines.append(paragraph.text)
        while len(lines) > 1 and lines[-1] == "":
            lines.pop()
        page_texts.append("\n".join(lines))
    return f"\n{PPT_PAGE_SEPARATOR}\n".join(page_texts)


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _normalize_newlines(text: str) -> str:
    """统一换行符（浏览器 textarea 提交的是 `\\n`，但粘贴进 `\\r\\n` 很常见）。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


# ---------------------------------------------------------------------------
# 富文本（Word 专用）
# ---------------------------------------------------------------------------
#
# 为什么 Word 要单独走一条 HTML 路径：
#     `build_bytes(KIND_WORD, text)` 只能表达「一行一段」，字体/字号/颜色/对齐/
#     列表全部丢失。用户要的是 WPS 那种「选中一段就能加粗」的体验，编辑器里必然
#     是 HTML（`contenteditable`），所以这里补一对「受限 HTML ⇄ docx」的转换。
#
# 为什么是「受限」而不是「原样保存 HTML」：
#     1. docx 的 OOXML 只有段落 + run + 少量字符属性，没有 CSS 盒模型，
#        能无损往返的本来就只有字体族/字号/粗细/斜体/下划线/删除线/颜色/高亮/
#        对齐/列表/段落缩进/行距；
#     2. 浏览器产出的 HTML 带 `class`/`data-*`/`<div>` 嵌套/`&nbsp;` 等噪音，
#        直接落库会让「同一段内容」在不同浏览器里存出不同字节，往返比对永远不稳定；
#     3. 白名单之外一律丢弃，天然挡住了把任意 HTML 塞进文档的注入面。
#
# 契约：`extract_html_from_docx(build_docx_from_html(sanitize_html(x)))` 与
#     `sanitize_html(x)` 语义一致（属性顺序由 `STYLE_ORDER` 统一，空白折叠规则一致）。

RICH_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "li", "ul", "ol"}
RICH_INLINE_TAGS = {"span", "b", "strong", "i", "em", "u", "s", "strike", "br"}
RICH_STYLE_PROPS = {
    "font-family",
    "font-size",
    "color",
    "background-color",
    "font-weight",
    "font-style",
    "text-decoration",
    "vertical-align",
    "text-align",
    "margin-left",
    "line-height",
}

# 属性序列化顺序：sanitize / build / extract 三处只认这一份顺序。顺序一旦漂移，
# 「HTML → docx → HTML」的字符串比对就会因为属性先后不同而误报。
# 块级属性（text-align / margin-left / line-height）统一排在行内属性之后，
# 保证「先写字号再加缩进」与「先缩进再写字号」序列化结果一致。
STYLE_ORDER: tuple[str, ...] = (
    "font-family",
    "font-size",
    "font-weight",
    "font-style",
    "text-decoration",
    "vertical-align",
    "color",
    "background-color",
    "text-align",
    "margin-left",
    "line-height",
)

# Word 只支持 16 种标准高亮色（`w:highlight` 是枚举，不是任意 RGB）。
# 前端调色板直接使用这张表里的值，往返才能做到"选什么色读回什么色"。
HIGHLIGHT_PALETTE: tuple[tuple[str, str], ...] = (
    ("yellow", "#ffff00"),
    ("bright_green", "#00ff00"),
    ("turquoise", "#00ffff"),
    ("pink", "#ff00ff"),
    ("blue", "#0000ff"),
    ("red", "#ff0000"),
    ("dark_blue", "#000080"),
    ("teal", "#008080"),
    ("green", "#008000"),
    ("violet", "#800080"),
    ("dark_red", "#800000"),
    ("dark_yellow", "#808000"),
    ("gray_50", "#808080"),
    ("gray_25", "#c0c0c0"),
    ("black", "#000000"),
    ("white", "#ffffff"),
)

# 单次编辑上限：富文本比纯文本膨胀得多（每段可能多出好几个 span），
# 256KB 已经能写几万字，再大就该走「上传文件」而不是在线编辑。
RICH_MAX_BYTES = 256 * 1024

# 连内容一起丢弃的标签：它们的文本是代码/样式，抽成正文只是噪音。
# 其它不认识的标签（iframe/object/a/img…）只丢标签、保留文字，用户不会丢内容。
_DROP_SUBTREE_TAGS = frozenset({"script", "style"})

_DECORATION_ORDER: tuple[str, ...] = ("underline", "line-through")
_ALIGN_VALUES = frozenset({"left", "right", "center", "justify"})
#: 上下标只接受这两个取值（CSS 的 `vertical-align` 还有 top/middle 等，docx 无对应）
_VERTICAL_ALIGN_VALUES = frozenset({"super", "sub"})
# 字体名允许的字符：中文 / 字母 / 数字 / 空格 / 逗号 / 中英文引号 / 连字符
_FONT_FAMILY_EXTRA = frozenset(" ,'\"-\u2018\u2019\u201c\u201d\u3001")
_FONT_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)(pt|px)$")
_HEX_COLOR_RE = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6})$")
_RGB_COLOR_RE = re.compile(
    r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*[\d.]+\s*)?\)$"
)


@dataclass(slots=True)
class _Run:
    """一个行内片段（对应 docx 里的一个 run）。

    `br` 为真时表示硬换行（`<br>`），此时 `text` 恒为空——docx 的换行是
    `<w:r><w:br/></w:r>`，不是文本里的 `\\n`，所以两者必须分开表达。
    """

    text: str = ""
    style: dict[str, str] = field(default_factory=dict)
    br: bool = False


@dataclass(slots=True)
class _Block:
    """一个块级元素：段落 / 标题 / 列表项。

    `list_type` 只对 `tag == "li"` 有意义（`ul` 或 `ol`），它决定 docx 里用
    `List Bullet` 还是 `List Number` 样式。
    """

    tag: str = "p"
    list_type: str = ""
    style: dict[str, str] = field(default_factory=dict)
    runs: list[_Run] = field(default_factory=list)


# ---- 样式取值清洗（非法值一律丢弃，不报错：浏览器脏数据不该让保存失败） ----


def _format_pt(value: float) -> str:
    """字号只输出整数或一位小数（`12pt` / `10.5pt`），保证往返稳定。"""
    rounded = round(float(value), 1)
    if abs(rounded - round(rounded)) < 1e-6:
        return f"{int(round(rounded))}pt"
    return f"{rounded:.1f}pt"


def _clean_color(value: str) -> str:
    """`#rgb` / `#rrggbb` / `rgb(a,b,c)` → `#rrggbb` 小写；其它一律丢弃。"""
    text = (value or "").strip().lower()
    if text.startswith("rgb"):
        match = _RGB_COLOR_RE.match(text)
        if not match:
            return ""
        channels = [min(255, max(0, int(part))) for part in match.groups()]
        return "#" + "".join(f"{channel:02x}" for channel in channels)
    match = _HEX_COLOR_RE.match(text)
    if not match:
        return ""
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits}"


def _clean_font_size(value: str) -> str:
    """只接受 `Npt` / `Npx`，统一换算成 pt（1px = 0.75pt，CSS 的 96dpi 约定）。"""
    match = _FONT_SIZE_RE.match((value or "").strip().lower())
    if not match:
        return ""
    number = float(match.group(1))
    if match.group(2) == "px":
        number = number * 0.75
    if number <= 0 or number > 400:
        return ""
    return _format_pt(number)


def _clean_font_weight(value: str) -> str:
    """只保留「非默认」的粗细：600 以上归一成 `bold`，更细的直接丢掉。"""
    text = (value or "").strip().lower()
    if text in ("bold", "700"):
        return "bold"
    if re.fullmatch(r"\d{3}", text):
        weight = int(text)
        if 100 <= weight <= 900:
            return "bold" if weight >= 600 else ""
    return ""


def _clean_font_style(value: str) -> str:
    """`italic` / `oblique` 都归一成 `italic`（docx 只有斜体这一种语义）。"""
    text = (value or "").strip().lower()
    return "italic" if text in ("italic", "oblique") else ""


def _clean_text_decoration(value: str) -> str:
    """只保留 `underline` / `line-through`，并按固定顺序拼接（保证往返稳定）。"""
    tokens = [token for token in re.split(r"\s+", (value or "").strip().lower()) if token]
    return " ".join(name for name in _DECORATION_ORDER if name in tokens)


def _clean_text_align(value: str) -> str:
    text = (value or "").strip().lower()
    return text if text in _ALIGN_VALUES else ""


def _clean_vertical_align(value: str) -> str:
    """上下标：只接受 `super` / `sub`，其余（top/middle/baseline…）一律丢弃。"""
    text = (value or "").strip().lower()
    return text if text in _VERTICAL_ALIGN_VALUES else ""


def _clean_font_family(value: str) -> str:
    """字体名只做「字符白名单」校验：出现括号/分号/反斜杠等一律丢弃。"""
    text = re.sub(r"\s+", " ", (value or "").strip())
    if not text or len(text) > 64:
        return ""
    for char in text:
        if char.isalnum() or char in _FONT_FAMILY_EXTRA:
            continue
        return ""
    return text


def _clean_length(value: str) -> str:
    """段落缩进：只接受 `Npt` / `Npx`（换算成 pt），范围 0–400。

    与字号共用 `_FONT_SIZE_RE`：`margin-left:24pt` / `margin-left:32px` 都归一成 pt，
    前端「增加缩进」固定按 24pt 步进，读回时数值稳定。
    """
    match = _FONT_SIZE_RE.match((value or "").strip().lower())
    if not match:
        return ""
    number = float(match.group(1))
    if match.group(2) == "px":
        number = number * 0.75
    if number < 0 or number > 400:
        return ""
    return _format_pt(number)


def _clean_line_height(value: str) -> str:
    """行距：只接受无单位倍数（`1` / `1.15` / `1.5` / `2`），范围 0.9–3。

    为什么不接受 px/pt：docx 的 `line_spacing` 用倍数能随字号缩放，
    换算成固定磅值在换字号后会显得忽宽忽窄；限定一种单位往返才稳定。
    """
    text = (value or "").strip().lower()
    try:
        number = float(text)
    except ValueError:
        return ""
    if number < 0.9 or number > 3:
        return ""
    return f"{round(number, 2):g}"


_CLEANERS = {
    "font-family": _clean_font_family,
    "font-size": _clean_font_size,
    "color": _clean_color,
    "background-color": _clean_color,
    "font-weight": _clean_font_weight,
    "font-style": _clean_font_style,
    "text-decoration": _clean_text_decoration,
    "vertical-align": _clean_vertical_align,
    "text-align": _clean_text_align,
    "margin-left": _clean_length,
    "line-height": _clean_line_height,
}

#: 样式属性别名 → 规范属性名。
#:
#: `text-decoration-line` 不是笔误：Chromium / Edge 的
#: `document.execCommand('strikeThrough')`（以及新版本的 `'underline'`）产出的是
#: `<span style="text-decoration-line: line-through">`，**不是** `text-decoration`，
#: 也不是 `<s>` 标签。原来白名单里没有这条属性，`_parse_style` 会把它静默丢掉，
#: 于是「编辑器里明明有删除线 → 保存后消失」（QA P1-1）。
#: 这里归一成 `text-decoration` 而不是把 `text-decoration-line` 加进白名单，是因为
#: 内部只允许**一种**规范形式：sanitize 的输出＝extract 的输出，往返字符串比对才稳定。
_STYLE_PROP_ALIASES = {
    "text-decoration-line": "text-decoration",
}


def _ordered_style(style: dict[str, str]) -> dict[str, str]:
    """按 `STYLE_ORDER` 重排样式字典（字典本身的插入顺序不再重要）。"""
    return {prop: style[prop] for prop in STYLE_ORDER if style.get(prop)}


def _merge_style(target: dict[str, str], extra: dict[str, str]) -> None:
    """把 `extra` 合并进 `target`；`text-decoration` 取并集而不是覆盖。

    为什么单独处理：`<u><s>x</s></u>` 这种叠加写法里，内层如果直接覆盖，
    下划线就丢了——用户看到的却是"既有下划线又有删除线"。
    """
    for prop, value in extra.items():
        if prop == "text-decoration" and target.get("text-decoration"):
            target[prop] = _clean_text_decoration(f"{target[prop]} {value}")
        else:
            target[prop] = value


def _parse_style(raw: str) -> dict[str, str]:
    """把 `style="..."` 解析成清洗后的样式字典（只保留白名单属性）。

    属性名先过 `_STYLE_PROP_ALIASES`：浏览器产出的 `text-decoration-line` 归一成
    规范的 `text-decoration`。同一条 `style` 里两种写法并存时**取并集**（走
    `_merge_style`），与 `<u><s>x</s></u>` 叠加的合并规则保持一致 —— 否则
    `text-decoration: underline; text-decoration-line: line-through` 会丢下划线。
    """
    style: dict[str, str] = {}
    for declaration in (raw or "").split(";"):
        if ":" not in declaration:
            continue
        prop, _, value = declaration.partition(":")
        name = prop.strip().lower()
        name = _STYLE_PROP_ALIASES.get(name, name)
        cleaner = _CLEANERS.get(name)
        if cleaner is None:
            continue
        cleaned = cleaner(value)
        if cleaned:
            _merge_style(style, {name: cleaned})
    return _ordered_style(style)


#: 只作用于段落（docx 的 run 没有缩进/行距概念）的样式属性。
_BLOCK_STYLE_PROPS = frozenset({"text-align", "margin-left", "line-height"})


def _split_block_style(style: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """把一份样式拆成「块级（对齐/缩进/行距）」与「行内（其余）」两部分。"""
    block: dict[str, str] = {}
    inline: dict[str, str] = {}
    for prop, value in style.items():
        if prop in _BLOCK_STYLE_PROPS:
            block[prop] = value
        else:
            inline[prop] = value
    return block, inline


def _inline_style_for_tag(tag: str, raw_style: str) -> dict[str, str]:
    """行内标签 → 样式：`<b>` 等价于 `font-weight:bold`，其余同理。"""
    style = _parse_style(raw_style)
    # 块级属性挂在行内标签上没有意义（docx 的 run 不支持缩进/行距），直接丢弃
    for prop in _BLOCK_STYLE_PROPS:
        style.pop(prop, None)
    if tag in ("b", "strong"):
        style["font-weight"] = "bold"
    elif tag in ("i", "em"):
        style["font-style"] = "italic"
    elif tag == "u":
        _merge_style(style, {"text-decoration": "underline"})
    elif tag in ("s", "strike"):
        _merge_style(style, {"text-decoration": "line-through"})
    return _ordered_style(style)


def _collapse_spaces(text: str) -> str:
    """连续空白（含 `&nbsp;`）折叠成一个普通空格——HTML 本来就这么渲染。"""
    return re.sub(r"\s+", " ", (text or "").replace("\u00a0", " "))


def _normalize_runs(runs: list[_Run]) -> list[_Run]:
    """合并同样式相邻片段、掐掉首尾空白、把纯 `<br>` 段落降级成空段落。

    两个方向（HTML → 模型、docx → 模型）都走这里，所以往返结果一定对称。
    """
    cleaned: list[_Run] = []
    for run in runs:
        if run.br:
            cleaned.append(_Run(br=True))
            continue
        text = _collapse_spaces(run.text)
        if not text:
            continue
        if not cleaned or cleaned[-1].br or cleaned[-1].style != run.style:
            cleaned.append(_Run(text=text, style=dict(run.style)))
        else:
            cleaned[-1].text += text

    if cleaned and not cleaned[0].br:
        cleaned[0].text = cleaned[0].text.lstrip()
    if cleaned and not cleaned[-1].br:
        cleaned[-1].text = cleaned[-1].text.rstrip()
    cleaned = [run for run in cleaned if run.br or run.text]

    # docx 没有「空行对象」：只含换行的段落和空段落在文件里长得一样，
    # 统一降级成空段落，往返才不会被 `<br>` 一点点放大。
    if not any((run.text or "").strip() for run in cleaned):
        return []
    return cleaned


class _RichHtmlParser(HTMLParser):
    """受限 HTML → `_Block` 列表（白名单消毒的发生地）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[_Block] = []
        self._block: _Block | None = None
        # 当前块自身的行内样式（`<p style="color:red">` 的 color 要落到它的 run 上）
        self._block_base: dict[str, str] = {}
        self._inline: list[tuple[str, dict[str, str]]] = []
        self._lists: list[str] = []
        self._skip = 0

    # ---- 公开收尾 ----

    def finish(self) -> list[_Block]:
        """喂完数据后调用：把最后一个未闭合的块落盘。"""
        self._finish_block()
        return self.blocks

    # ---- HTMLParser 回调 ----

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = (tag or "").lower()
        if name in _DROP_SUBTREE_TAGS:
            self._skip += 1
            return
        if self._skip:
            return

        attributes = {key.lower(): (value or "") for key, value in attrs}

        if name in ("ul", "ol"):
            # 列表容器只负责「接下来 li 用哪种符号」，自身不产出块
            self._finish_block()
            self._lists.append(name)
            return

        if name == "br":
            self._append_break()
            return

        if name in RICH_BLOCK_TAGS:
            self._start_block(name, attributes.get("style", ""))
            return

        if name in RICH_INLINE_TAGS:
            self._inline.append((name, _inline_style_for_tag(name, attributes.get("style", ""))))
            return

        # 白名单之外的标签（a / img / iframe / table…）：只丢标签，文字继续保留

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """`<br/>` 这类自闭合标签不能走「先开后闭」的成对逻辑。"""
        name = (tag or "").lower()
        if name == "br":
            if not self._skip:
                self._append_break()
            return
        self.handle_starttag(name, attrs)

    def handle_endtag(self, tag: str) -> None:
        name = (tag or "").lower()
        if name in _DROP_SUBTREE_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return

        if name in ("ul", "ol"):
            self._finish_block()
            if self._lists:
                self._lists.pop()
            return

        if name in RICH_BLOCK_TAGS:
            self._finish_block()
            return

        # 行内标签：从栈顶往回找同名标签，连同它上面错配的部分一起弹出
        for index in range(len(self._inline) - 1, -1, -1):
            if self._inline[index][0] == name:
                del self._inline[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._skip or not data:
            return
        text = _collapse_spaces(data)
        if not text.strip() and self._block is None:
            return
        if self._block is None:
            self._start_block("p", "")
        self._block.runs.append(_Run(text=text, style=self._current_style()))

    # ---- 内部 ----

    def _start_block(self, tag: str, raw_style: str) -> None:
        """开一个新块（`<p>` 与 `<p>` 之间、`<div>` 转 `<p>` 都在这里收敛）。"""
        list_type = ""
        if tag == "li":
            list_type = self._lists[-1] if self._lists else "ul"
        block_style, inline_style = _split_block_style(_parse_style(raw_style))
        self._finish_block()
        self._block = _Block(
            tag="p" if tag == "div" else tag,
            list_type=list_type,
            style=block_style,
        )
        self._block_base = inline_style

    def _finish_block(self) -> None:
        block = self._block
        if block is None:
            return
        self._block = None
        self._block_base = {}
        block.runs = _normalize_runs(block.runs)
        self.blocks.append(block)

    def _append_break(self) -> None:
        """`<br>` 只能在块内生效：块外的（顶层）换行没有段落可落，直接忽略。"""
        if self._block is None:
            self._start_block("p", "")
        self._block.runs.append(_Run(br=True))

    def _current_style(self) -> dict[str, str]:
        merged: dict[str, str] = {}
        _merge_style(merged, self._block_base)
        for _, style in self._inline:
            _merge_style(merged, style)
        return _ordered_style(merged)


def _escape_attr(text: str) -> str:
    """属性值只可能出现在 `style="..."` 里，转义 `& " <` 即可。"""
    return (text or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def _serialize_style(style: dict[str, str]) -> str:
    return ";".join(f"{prop}:{style[prop]}" for prop in STYLE_ORDER if style.get(prop))


def _serialize_run(run: _Run) -> str:
    if run.br:
        return "<br>"
    text = html_lib.escape(run.text, quote=False)
    style_text = _serialize_style(run.style)
    if not style_text:
        return text
    return f'<span style="{_escape_attr(style_text)}">{text}</span>'


def _serialize_block(block: _Block) -> str:
    tag = block.tag if block.tag in RICH_BLOCK_TAGS else "p"
    style_text = _serialize_style(block.style)
    attr = f' style="{_escape_attr(style_text)}"' if style_text else ""
    inner = "".join(_serialize_run(run) for run in block.runs)
    return f"<{tag}{attr}>{inner}</{tag}>"


def _serialize_blocks(blocks: list[_Block]) -> str:
    """块列表 → 规范 HTML：连续的 `li` 自动补上 `<ul>` / `<ol>` 外壳。"""
    parts: list[str] = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        if block.tag != "li":
            parts.append(_serialize_block(block))
            index += 1
            continue
        list_tag = block.list_type or "ul"
        parts.append(f"<{list_tag}>")
        while (
            index < len(blocks)
            and blocks[index].tag == "li"
            and (blocks[index].list_type or "ul") == list_tag
        ):
            parts.append(_serialize_block(blocks[index]))
            index += 1
        parts.append(f"</{list_tag}>")
    return "".join(parts)


def _blocks_of(source: str) -> list[_Block]:
    """HTML 字符串 → 块列表（长度校验 + 解析兜底都在这里）。"""
    text = source or ""
    if len(text.encode("utf-8")) > RICH_MAX_BYTES:
        raise AppError("VALIDATION_ERROR", "内容过大，单次编辑上限 256KB", 422)
    if not text.strip():
        return []
    parser = _RichHtmlParser()
    try:
        parser.feed(text)
        parser.close()
        blocks = parser.finish()
    except AppError:
        raise
    except Exception as error:  # noqa: BLE001 - 浏览器脏 HTML 不该让保存 500
        raise AppError("VALIDATION_ERROR", "内容格式无法解析", 422) from error
    return blocks


def sanitize_html(html: str) -> str:
    """白名单消毒 + 规范化：输出只含 `RICH_BLOCK_TAGS` / `RICH_INLINE_TAGS`。

    规则（顺序即执行顺序）：
      1. `script` / `style` 连内容一起丢；其余未知标签只丢标签、保留文字；
      2. 属性只留 `style`，且只留 `RICH_STYLE_PROPS` 里的声明，非法值静默丢弃；
      3. `div` 归一成 `p`，`li` 补 `<ul>` / `<ol>` 外壳，空段落输出 `<p></p>`；
      4. 文本一律 HTML 转义，属性按 `STYLE_ORDER` 固定顺序输出。

    Args:
        html: 浏览器 `contenteditable` 提交的 HTML。

    Returns:
        规范化后的受限 HTML；入参为空时返回空串。

    Raises:
        AppError: 输入超过 256KB 或完全无法解析（422）。
    """
    return _serialize_blocks(_blocks_of(html))


# ---- docx 生成 ----


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    """`#rrggbb` → (r, g, b)。"""
    digits = value.lstrip("#")
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def _docx_highlight_of(color: str) -> Any:
    """`#rrggbb` → 最接近的 `WD_COLOR_INDEX`（Word 高亮只有 16 种枚举色）。

    前端高亮调色板用的就是 `HIGHLIGHT_PALETTE`，正常路径是精确命中；
    这里做「最近色」兜底，是为了让用户从别处粘贴进来的任意背景色也不至于保存失败。
    """
    from docx.enum.text import WD_COLOR_INDEX

    target = _hex_to_rgb(color)
    name = min(
        HIGHLIGHT_PALETTE,
        key=lambda item: sum(
            (channel - base) ** 2 for channel, base in zip(target, _hex_to_rgb(item[1]))
        ),
    )[0]
    return getattr(WD_COLOR_INDEX, name.upper())


def _docx_highlight_hex(highlight: Any) -> str:
    """`WD_COLOR_INDEX` → `#rrggbb`；未设置（None）时返回空串。"""
    from docx.enum.text import WD_COLOR_INDEX

    for name, color in HIGHLIGHT_PALETTE:
        if highlight == getattr(WD_COLOR_INDEX, name.upper()):
            return color
    return ""


def _apply_docx_run_style(run: Any, style: dict[str, str]) -> None:
    """把受限样式落到 python-docx 的 `Run` 上（含中文字体）。"""
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    if style.get("font-weight") == "bold":
        run.bold = True
    if style.get("font-style") == "italic":
        run.italic = True

    decoration = style.get("text-decoration", "")
    if "underline" in decoration:
        run.underline = True
    if "line-through" in decoration:
        run.font.strike = True

    vertical_align = style.get("vertical-align", "")
    if vertical_align == "super":
        run.font.superscript = True
    elif vertical_align == "sub":
        run.font.subscript = True

    size = style.get("font-size", "")
    if size:
        run.font.size = Pt(float(size[:-2]))

    color = style.get("color", "")
    if color:
        run.font.color.rgb = RGBColor.from_string(color.lstrip("#").upper())

    background = style.get("background-color", "")
    if background:
        run.font.highlight_color = _docx_highlight_of(background)

    family = style.get("font-family", "")
    if family:
        run.font.name = family
        # python-docx 只写 `w:ascii` / `w:hAnsi`；中文走 `w:eastAsia`，
        # 不显式设置的话 Word 里中文仍是默认宋体（西文却变了），看起来像"只改了一半"。
        rpr = run._element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is not None:
            rfonts.set(qn("w:eastAsia"), family)


def _apply_docx_paragraph_style(paragraph: Any, style: dict[str, str]) -> None:
    """段落级样式：对齐 / 左缩进 / 行距（其余样式都在 run 上）。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    align = style.get("text-align", "")
    if align:
        paragraph.alignment = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }[align]

    margin = style.get("margin-left", "")
    if margin:
        paragraph.paragraph_format.left_indent = Pt(float(margin[:-2]))

    line_height = style.get("line-height", "")
    if line_height:
        # docx 的倍数行距：1.5 = 一倍半，随字号缩放，比固定磅值更稳
        paragraph.paragraph_format.line_spacing = float(line_height)


def _add_docx_paragraph(document: Any, block: _Block) -> Any:
    """按块类型选 docx 段落样式：标题走 Heading n，列表走 List Bullet/Number。"""
    if block.tag in ("h1", "h2", "h3"):
        return document.add_heading("", level=int(block.tag[1]))
    if block.tag == "li":
        style_name = "List Number" if block.list_type == "ol" else "List Bullet"
        try:
            return document.add_paragraph(style=style_name)
        except KeyError:
            # 自定义模板可能没有列表样式：退化成普通段落，至少内容不丢
            return document.add_paragraph()
    return document.add_paragraph()


def build_docx_from_html(html: str) -> bytes:
    """受限 HTML → docx 字节。

    先 `sanitize_html` 再按规范化结果建模，因此「脏输入」和「干净输入」只要语义
    相同，产出的 docx 就逐字节接近一致（属性顺序、空白折叠都已收敛）。

    Args:
        html: 受限 HTML（通常来自前端 `contenteditable`）。

    Returns:
        docx 文件字节；内容全空时返回「只有一个空段落」的文档
        （Word 不接受没有段落的 document.xml）。

    Raises:
        AppError: 超过 256KB 或无法解析（422）。
    """
    from docx import Document

    blocks = _blocks_of(sanitize_html(html))
    document = Document()
    if not blocks:
        document.add_paragraph("")
    for block in blocks:
        paragraph = _add_docx_paragraph(document, block)
        _apply_docx_paragraph_style(paragraph, block.style)
        for run in block.runs:
            docx_run = paragraph.add_run()
            if run.br:
                docx_run.add_break()
                continue
            docx_run.text = run.text
            _apply_docx_run_style(docx_run, run.style)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# ---- docx 抽取 ----


def _docx_block_kind(paragraph: Any) -> tuple[str, str]:
    """段落样式 → (tag, list_type)，与 `_add_docx_paragraph` 严格对称。"""
    try:
        name = (paragraph.style.name or "").strip() if paragraph.style is not None else ""
    except Exception:  # noqa: BLE001 - 样式表损坏时按普通段落处理
        name = ""
    if name.startswith("Heading"):
        digits = "".join(char for char in name if char.isdigit())
        level = min(3, max(1, int(digits) if digits else 1))
        return f"h{level}", ""
    if name.startswith("List Bullet"):
        return "li", "ul"
    if name.startswith("List Number"):
        return "li", "ol"
    return "p", ""


def _docx_alignment(paragraph: Any) -> str:
    """段落对齐 → `text-align` 取值（未设置对齐时返回空串）。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    try:
        value = paragraph.alignment
    except Exception:  # noqa: BLE001
        return ""
    return {
        WD_ALIGN_PARAGRAPH.LEFT: "left",
        WD_ALIGN_PARAGRAPH.CENTER: "center",
        WD_ALIGN_PARAGRAPH.RIGHT: "right",
        WD_ALIGN_PARAGRAPH.JUSTIFY: "justify",
    }.get(value, "")


def _docx_paragraph_style(paragraph: Any) -> dict[str, str]:
    """段落级样式（对齐 / 缩进 / 行距）→ 受限 HTML 的块级样式字典。"""
    style: dict[str, str] = {}
    align = _docx_alignment(paragraph)
    if align:
        style["text-align"] = align
    try:
        fmt = paragraph.paragraph_format
        if fmt.left_indent is not None:
            style["margin-left"] = _format_pt(fmt.left_indent.pt)
        spacing = fmt.line_spacing
        # 只有「倍数行距」能表达成 CSS 的无单位 line-height；
        # 固定磅值（Length）在受限 HTML 里没有对应单位，宁可不还原也不瞎换算。
        if isinstance(spacing, float):
            cleaned = _clean_line_height(str(spacing))
            if cleaned:
                style["line-height"] = cleaned
    except Exception:  # noqa: BLE001 - 损坏的 pPr 按「未设置」处理
        pass
    return _ordered_style(style)


def _docx_run_color(run: Any) -> str:
    """run 的颜色 → `#rrggbb`；主题色/未设置时返回空串（主题色没有固定 RGB）。"""
    try:
        rgb = run.font.color.rgb
    except Exception:  # noqa: BLE001 - 主题色访问 .rgb 会抛 AttributeError
        return ""
    if rgb is None:
        return ""
    return f"#{str(rgb).lower()}"


def _docx_run_vertical_align(run: Any) -> str:
    """run 的上下标 → `super` / `sub`；未设置时返回空串。"""
    try:
        superscript = run.font.superscript
        if superscript:
            return "super"
        if run.font.subscript:
            return "sub"
    except Exception:  # noqa: BLE001 - 损坏的 vertAlign 值按未设置处理
        return ""
    return ""


def _docx_run_to_runs(run: Any) -> list[_Run]:
    """一个 docx run → 若干 `_Run`（文本里夹的换行要拆成独立的 `<br>`）。"""
    style: dict[str, str] = {}
    if run.bold:
        style["font-weight"] = "bold"
    if run.italic:
        style["font-style"] = "italic"
    decoration = []
    if run.underline:
        decoration.append("underline")
    if run.font.strike:
        decoration.append("line-through")
    if decoration:
        style["text-decoration"] = " ".join(decoration)
    vertical_align = _docx_run_vertical_align(run)
    if vertical_align:
        style["vertical-align"] = vertical_align
    if run.font.size is not None:
        style["font-size"] = _format_pt(run.font.size.pt)
    if run.font.name:
        style["font-family"] = run.font.name
    color = _docx_run_color(run)
    if color:
        style["color"] = color
    try:
        highlight = _docx_highlight_hex(run.font.highlight_color)
    except Exception:  # noqa: BLE001 - 损坏的 highlight 按「未设置」处理
        highlight = ""
    if highlight:
        style["background-color"] = highlight
    style = _ordered_style(style)

    output: list[_Run] = []
    for index, segment in enumerate((run.text or "").split("\n")):
        if index:
            output.append(_Run(br=True))
        if segment:
            output.append(_Run(text=segment, style=dict(style)))
    return output


def extract_html_from_docx(data: bytes) -> str:
    """docx 字节 → 受限 HTML（与 `build_docx_from_html` 可往返）。

    只读段落 + run 的字符属性：图片、表格、页眉页脚、批注一律不还原
    （它们在受限 HTML 里没有对应表达，硬塞只会造出无法再保存的结构）。

    Args:
        data: docx 文件字节。

    Returns:
        规范化后的受限 HTML；文档没有段落时返回空串。

    Raises:
        AppError: 字节不是有效的 docx（422）。
    """
    from docx import Document

    try:
        document = Document(io.BytesIO(data or b""))
    except Exception as error:  # noqa: BLE001 - 损坏文件是用户输入问题
        raise AppError(
            "VALIDATION_ERROR", "文档已损坏或不是有效的 Word 文档", 422
        ) from error

    blocks: list[_Block] = []
    for paragraph in document.paragraphs:
        tag, list_type = _docx_block_kind(paragraph)
        block_style = _docx_paragraph_style(paragraph)
        runs: list[_Run] = []
        for run in paragraph.runs:
            runs.extend(_docx_run_to_runs(run))
        blocks.append(
            _Block(
                tag=tag,
                list_type=list_type,
                style=block_style,
                runs=_normalize_runs(runs),
            )
        )
    return _serialize_blocks(blocks)


__all__ = [
    "KIND_WORD",
    "KIND_EXCEL",
    "KIND_PPT",
    "KIND_TEXT",
    "KIND_UNSUPPORTED",
    "DOC_KINDS",
    "PPT_PAGE_SEPARATOR",
    "SHEET_TITLE",
    "RICH_BLOCK_TAGS",
    "RICH_INLINE_TAGS",
    "RICH_STYLE_PROPS",
    "STYLE_ORDER",
    "RICH_MAX_BYTES",
    "spec_of",
    "is_doc_kind",
    "detect_kind",
    "template_text",
    "build_bytes",
    "extract_text",
    "sanitize_html",
    "build_docx_from_html",
    "extract_html_from_docx",
]
