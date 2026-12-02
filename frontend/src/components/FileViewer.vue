<script setup>
/**
 * 文件查看/编辑窗口（WPS 网页版那种形态）。
 *
 * 交互契约（与产品口径一致，改动前先读）：
 *   1. 右栏的「预览」只是瞄一眼，点它/点图片才打开本窗口；
 *   2. 窗口里图片可缩放、视频可播放，Office 与文本按"纸"渲染；
 *   3. **编辑必须由窗口里的「在线编辑」进入**——避免用户在右栏误触就改了文件；
 *   4. 保存是**整份重写**：Word 走受限富文本（字体/字号/颜色/高亮/对齐/列表/
 *      缩进/行距都能留住），Excel / PPT / 文本仍是纯文本（表格的格式不在文本里），
 *      进入编辑时用黄条说明。
 *
 * 四种可编辑类型的编辑面各不相同：
 *   - word：一张白纸（contenteditable）+ 格式工具栏，保存的是受限 HTML；
 *   - excel：真表格（每个单元格一个 input），Tab 分隔落库；
 *   - ppt：每页一张卡片，标题 + 要点，页间用 `---` 分隔；
 *   - text：等宽文本域。
 * Excel / PPT 的「网格 / 页」解析统一在 `utils/officeText.js`，与预览共用同一套规则。
 *
 * 为什么 Word 的工具栏用 `document.execCommand` 而不是引入富文本编辑器：
 * 本项目的编辑模型是"整份重写"，只需要"选中一段改格式"，不需要协同/历史/插件；
 * 引一个 ProseMirror 级别的编辑器（几百 KB + 自有文档模型）只为了加粗和字号，
 * 收益远小于成本。`execCommand` 虽被标记为 deprecated，但所有主流浏览器仍完整支持，
 * 且它产出的正是后端白名单能吃下的 `<span style>`。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

import FilePreview from '@/components/FilePreview.vue'
import Icon from '@/components/Icon.vue'
import * as driveApi from '@/api/drive'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'
import {
  columnName,
  parseSheet,
  parseSlides,
  serializeSheet,
  serializeSlides,
} from '@/utils/officeText'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /**
   * 文件快照：`{id, name, kind, text, html, hint, truncated, editable, mime_label, size_text, imageUrl, mediaUrl}`。
   * `kind` 取 `word|excel|ppt|text|image|video|audio|unsupported`；`html` 只有 word 有值。
   */
  file: { type: Object, default: null },
  /**
   * 打开时是否**直接进入编辑态**（右栏「在线编辑」按钮用）。
   *
   * 不叫 `startEdit` 是为了不与同名的组件方法混淆；父组件用 `initial-editing` 传。
   * 只在 `open` 变 true 的那一次生效，父组件关闭窗口时应把它复位成 false。
   */
  initialEditing: { type: Boolean, default: false },
  /**
   * 自定义保存实现（公开分享页用）。
   *
   * 传入时替代登录态的 `driveApi.saveContent(id, payload)`；签名是
   * `(payload) => Promise<{size, size_text, ...}>`，`payload` 与登录态一致
   * （Word 为 `{html}`，其它为纯文本字符串）。返回的额外字段（如 `version`）
   * 会原样出现在 `saved` 事件里，父组件据此更新版本令牌。
   */
  saveHandler: { type: Function, default: null },
  /** 是否显示「下载」按钮（访客编辑链接不给下载入口）。 */
  showDownload: { type: Boolean, default: true },
})

const emit = defineEmits(['close', 'saved'])

const toast = useToastStore()
const ui = useUiStore()

const editing = ref(false)
const saving = ref(false)

/** 纯文本类型的草稿（Excel/PPT 用矩阵与页数组，不经过这个变量）。 */
const draft = ref('')
/** Word 的富文本草稿（contenteditable 的 `innerHTML`）。 */
const draftHtml = ref('')
/** Word 进入编辑时的 HTML 基线：浏览器会重排属性，必须拿重排后的结果当基线。 */
const wordInitialHtml = ref('')
/** Word 正文的纯文本视图（字数统计、保存后回传给右栏做降级渲染）。 */
const wordText = ref('')
/** 当前字数（不数空白，和笔记的字数口径保持一致）。 */
const wordCount = computed(() => (wordText.value || '').replace(/\s+/g, '').length)
/** Excel 的二维矩阵。 */
const matrix = ref([['']])
/** Excel 公式栏草稿：与当前单元格内容同步，回车提交到矩阵。 */
const formulaDraft = ref('')
const formulaEl = ref(null)
/** PPT 的页数组。 */
const slides = ref([])
/** 图片缩放：`'fit'` 表示适应窗口，数字表示相对原始像素的倍率。 */
const zoom = ref('fit')
/** 图片原始像素（拿到之后才能算 100% 尺寸）。 */
const natural = ref({ w: 0, h: 0 })
/** 媒体（图片/音视频）字节取不到：退回提示面板，不显示破图/黑框。 */
const mediaFailed = ref(false)

/**
 * Word 纸张缩放倍率（1 = 100%，只读与编辑共用同一个值）。
 *
 * 实现选的是 CSS `zoom` 而不是 `transform: scale()`：
 * `zoom` 会参与布局计算，纸张放大后滚动区域跟着变大，滚动条能真正滚到纸张右边缘；
 * `transform` 只改绘制不改布局，放大后内容会被滚动容器裁掉一截，而"适应宽度"又必须
 * 依赖容器的实测宽度才能算出倍率——两者叠在一起很容易出现"越放大越看不全"。
 */
const wordZoom = ref(1)
/** 缩放选择器的当前项（`'100'` / `'125'` / `'150'` / `'fit'`）。 */
const wordZoomMode = ref('100')

/** 工具栏按钮的按下状态（由当前选区反查，选区一变就刷新）。 */
const marks = ref({
  bold: false,
  italic: false,
  underline: false,
  strike: false,
  unordered: false,
  ordered: false,
  justify: 'left',
  /** 光标所在段落的块级标签（正文 p / 标题 h1-h3），段落样式下拉据此同步。 */
  block: 'p',
  /** 上标 / 下标（`queryCommandState('superscript' / 'subscript')` 的反查值）。 */
  sup: false,
  sub: false,
})

/**
 * 选区当前字号（pt，0 表示读不到）。
 *
 * 「字号 −/+」必须以**真实字号**为基准：`execCommand('fontSize')` 只认 1-7 档相对字号，
 * 拿不到 pt，所以这里读的是选区锚点元素的计算样式（CSS px ÷ 0.75 = pt）。
 */
const currentFontSize = ref(0)

/**
 * `execCommand` 各命令的可用性探测结果。
 *
 * 命令是 deprecated 状态，各浏览器支持面并不一致（移动端 Safari 缺得最多）。
 * 不支持的按钮必须置灰——点了没反应比没有按钮更让人困惑。
 * 空对象表示"还没探测过"，此时一律按可用处理（不影响已有功能）。
 */
const commandSupport = ref({})

/** 需要探测的命令：模板里凡是最终会走到 `execCommand` 的按钮/下拉都列在这里。 */
const EXEC_COMMANDS = [
  'bold',
  'italic',
  'underline',
  'strikeThrough',
  'subscript',
  'superscript',
  'justifyLeft',
  'justifyCenter',
  'justifyRight',
  'justifyFull',
  'insertUnorderedList',
  'insertOrderedList',
  'formatBlock',
  'fontName',
  'foreColor',
  'hiliteColor',
  'removeFormat',
  'undo',
  'redo',
]

/** 探测一次命令可用性（进入编辑态时调用，只探测不求值，成本可以忽略）。 */
function detectCommandSupport() {
  const supported = {}
  for (const name of EXEC_COMMANDS) {
    try {
      supported[name] =
        typeof document.queryCommandSupported === 'function'
          ? document.queryCommandSupported(name) !== false
          : typeof document.execCommand === 'function'
    } catch {
      supported[name] = false
    }
  }
  commandSupport.value = supported
}

/**
 * 命令是否可用（模板里绑到 `disabled`）。
 * @param {string} name 命令名
 * @returns {boolean} true = 可用
 */
function isCommandEnabled(name) {
  return commandSupport.value[name] !== false
}

/**
 * 撤销 / 重做栈的**可用性计数**。
 *
 * `execCommand('undo')` 不告诉我们还有没有可撤销的步骤，浏览器也不暴露撤销栈深度，
 * 所以这里只维护"发生过几次可撤销改动 / 几步被撤销"两个计数，用于按钮的
 * disabled 状态。计数只影响按钮灰不灰，不参与保存逻辑，多算一步不会伤数据。
 */
const undoDepth = ref(0)
const redoDepth = ref(0)
const canUndo = computed(() => undoDepth.value > 0)
const canRedo = computed(() => redoDepth.value > 0)

/** 纸张宽度（A4 比例 720×1018，与 `FilePreview` 的 `.fp__paper--doc` 严格一致）。 */
const PAPER_WIDTH = 720

const WORD_FONTS = [
  { value: '', label: '字体' },
  { value: '宋体', label: '宋体' },
  { value: '黑体', label: '黑体' },
  { value: '微软雅黑', label: '微软雅黑' },
  { value: '楷体', label: '楷体' },
]

const WORD_SIZES = [12, 14, 16, 18, 24, 32]

/**
 * 字体颜色。
 *
 * 这里必须写具体色值（不能引用 `--color-*`）：颜色是交给
 * `document.execCommand('foreColor')` / `span.style.color` 的**数据**，
 * 浏览器命令不接受 `var(--x)`，写 `var()` 会被直接忽略、颜色不生效。
 */
const WORD_COLORS = [
  { label: '黑', value: '#000000' },
  { label: '灰', value: '#5c6370' },
  { label: '红', value: '#c0392b' },
  { label: '绿', value: '#3d8a5a' },
  { label: '蓝', value: '#2b6cb0' },
]

/**
 * 文字高亮的可选色。
 *
 * 必须与后端 `office.HIGHLIGHT_PALETTE` 一一对应：Word 的 `w:highlight`
 * 只有 16 种枚举色，给用户任意 RGB 也存不进去，反而会造成"选了别的色、
 * 读回变成最近色"的困惑。这里的 `value` 就是 docx 里能精确往返的色值。
 */
const WORD_HIGHLIGHTS = [
  { label: '黄', value: '#ffff00' },
  { label: '亮绿', value: '#00ff00' },
  { label: '青', value: '#00ffff' },
  { label: '粉', value: '#ff00ff' },
  { label: '蓝', value: '#0000ff' },
  { label: '红', value: '#ff0000' },
  { label: '深蓝', value: '#000080' },
  { label: '青绿', value: '#008080' },
  { label: '深绿', value: '#008000' },
  { label: '紫', value: '#800080' },
  { label: '深红', value: '#800000' },
  { label: '橄榄', value: '#808000' },
  { label: '灰', value: '#808080' },
  { label: '浅灰', value: '#c0c0c0' },
  { label: '黑', value: '#000000' },
  { label: '白', value: '#ffffff' },
]

/** 段落缩进步长（pt）：与后端 `_clean_length` 的取值范围（0–400pt）配套。 */
const INDENT_STEP_PT = 24
const INDENT_MAX_PT = 240

/** 行距可选倍数（与后端 `_clean_line_height` 的 0.9–3 配套）。 */
const WORD_LINE_HEIGHTS = [1, 1.15, 1.5, 2]

const WORD_ZOOMS = [
  { value: '100', label: '100%' },
  { value: '125', label: '125%' },
  { value: '150', label: '150%' },
  { value: 'fit', label: '适应宽度' },
]

/** 媒体缺失时的提示（区分"没有内容"与"格式不被浏览器支持"）。 */
const mediaHint = computed(() => props.file?.hint || '该文件没有可播放的内容，可下载后用本地应用打开')

const docEl = ref(null)
/** Word 编辑区的滚动容器（"适应宽度"要按它的可用宽度算倍率）。 */
const wordScrollEl = ref(null)
/** 只读预览容器（只读态用同一个缩放值）。 */
const previewWrapEl = ref(null)

/**
 * 编辑区里最后一次有效选区。
 *
 * 点工具栏下拉/按钮会让 contenteditable 失焦，浏览器随即丢掉选区；
 * 不记住它的话「选中文字 → 点字号」会变成"没有选区，什么也没发生"。
 */
let savedRange = null

const kind = computed(() => props.file?.kind || 'unsupported')
const isMedia = computed(() => ['image', 'video', 'audio'].includes(kind.value))
const canEdit = computed(() => Boolean(props.file?.editable) && !isMedia.value)
const isDoc = computed(() => ['word', 'excel', 'ppt'].includes(kind.value))

/** 窗口图标（沿用树里的类型图标）。 */
const iconName = computed(() => {
  const map = { word: 'word', excel: 'excel', ppt: 'ppt', image: 'image', video: 'video', audio: 'musical' }
  return map[kind.value] || 'doc'
})

/** 整份重写的风险提示（Word 保住了字体等字符格式，但保不住图片/表格）。 */
const editWarning = computed(() => {
  if (kind.value === 'word') {
    return '保存会整份重写文档：字体 / 字号 / 颜色 / 对齐 / 列表可保留，图片 / 表格 / 页眉页脚不会保留'
  }
  return isDoc.value ? '纯文本编辑：保存后整份重写，字体 / 图片 / 图表 / 版式会丢失' : ''
})

/** 内容是否被截断（保存会覆盖整份文件，必须提醒）。 */
const truncateNote = computed(() =>
  props.file?.truncated ? '当前只载入了前 256 KB，保存会覆盖整份文件' : '',
)

/**
 * 底部状态栏的主文案（学 WPS 的「字数 / 页数 / 行列」）。
 *
 * 刻意只给**能算准**的数字：Word 给字数与段落数（页数要靠排版引擎算，算不对就是骗人），
 * PPT 给页数，Excel 给行列数——这些数都是用户能自己数出来的。
 */
const docStats = computed(() => {
  const file = props.file
  if (!file) return ''

  if (kind.value === 'excel') {
    // 编辑态里矩阵会被键盘导航补行补列（都是空格），统计要按"有内容"的规模算，
    // 否则用户只是往下按了几次方向键，状态栏的行数就莫名其妙变大
    const rows = editing.value ? trimTrailingEmptyRows(matrix.value) : parseSheet(file.text || '')
    const cols = Math.max(1, ...rows.map((row) => row.length))
    const filled = rows.filter((row) => row.some((cell) => String(cell ?? '').trim() !== '')).length
    return `共 ${rows.length} 行 × ${cols} 列 · 有内容 ${filled} 行`
  }

  if (kind.value === 'ppt') {
    const pages = editing.value ? slides.value.length : parseSlides(file.text || '').length
    return `共 ${pages} 页`
  }

  if (kind.value === 'word') {
    // 编辑态取 contenteditable 的 `innerText`（含用户刚敲的字），
    // 只读态用后端给的纯文本；字数按"去掉空白后的字符数"算，与 WPS 口径一致。
    const text = editing.value ? wordText.value : file.text || ''
    const chars = text.replace(/\s/g, '').length
    const paragraphs = text.split('\n').filter((line) => line.trim() !== '').length
    return `字数 ${chars} · 段落 ${paragraphs}`
  }
  const text = editing.value ? draft.value : file.text || ''
  if (kind.value === 'text') {
    return `共 ${text.split('\n').length} 行 · 字符 ${text.length}`
  }
  if (kind.value === 'image') {
    return natural.value.w ? `${natural.value.w} × ${natural.value.h} 像素` : '图片'
  }
  return ''
})

/** 状态栏右侧的模式标记。 */
const modeLabel = computed(() => (editing.value ? '编辑中' : canEdit.value ? '可编辑' : '只读'))

/** 编辑态下的表格渲染规模（多留空行空列，用户可以接着往下填，视觉上也像表格软件）。 */
const gridCols = computed(() => Math.max(8, ...matrix.value.map((row) => row.length + 1)))
const gridRows = computed(() => Math.max(18, matrix.value.length + 2))

/**
 * 去掉尾部的全空行（与 `parseSheet` 的收尾规则一致）。
 *
 * 键盘导航会在矩阵里补空行（否则焦点落不到空行上），但状态栏的"行数"不该跟着涨。
 *
 * @param {string[][]} rows 矩阵
 * @returns {string[][]} 裁掉尾部空行后的矩阵（至少一行）
 */
function trimTrailingEmptyRows(rows) {
  const copy = (rows || []).slice()
  while (copy.length > 1 && copy[copy.length - 1].every((cell) => String(cell ?? '') === '')) copy.pop()
  return copy.length ? copy : [['']]
}

/**
 * 单元格当前值。
 * @param {number} rowIndex 行号（0 起）
 * @param {number} colIndex 列号（0 起）
 * @returns {string} 文本
 */
function cellValue(rowIndex, colIndex) {
  return matrix.value[rowIndex]?.[colIndex] ?? ''
}

/**
 * 写单元格：越界时按需补行/补列（用户在空白格上直接打字即可继续填表）。
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 * @param {string} value 新值
 */
function setCell(rowIndex, colIndex, value) {
  while (matrix.value.length <= rowIndex) matrix.value.push([])
  const row = matrix.value[rowIndex]
  while (row.length <= colIndex) row.push('')
  row[colIndex] = value
}

/* ------------------------------------------------------------------
 * Excel 编辑态：选区 / 键盘导航 / 行列插删 / 区域复制粘贴 / 撤销栈 / 列宽
 *
 * 这里的状态**全部是视图状态**（列宽、选区、撤销栈），不参与保存：
 * 落库的仍然只有 `serializeSheet(matrix)` 产出的 TSV。表头下方那行小字
 * 就是在向用户交代这件事，别删。
 * ------------------------------------------------------------------ */

/** 表格容器（键盘事件、粘贴事件、单元格查找都走它）。 */
const sheetEl = ref(null)
/** 当前单元格（0 起）。地址栏显示 `A1`。 */
const activeCell = ref({ row: 0, col: 0 })
/** 区域选择的两个角：锚点（Shift+点击的起点）与活动角。 */
const selectionAnchor = ref({ row: 0, col: 0 })
const selectionFocus = ref({ row: 0, col: 0 })
/**
 * 选区类型：`cell`（矩形）/ `row`（整行）/ `col`（整列）。
 *
 * 只影响两件事：表头高亮样式，以及「插入/删除行列」作用于**选区**还是**光标格**。
 * 点任意单元格或键盘导航会立即回到 `cell`。
 */
const selectionMode = ref('cell')
/**
 * 单元格是否处于"文字编辑"态。
 *
 * 表格软件有"选中格"和"编辑中"两种状态：选中时方向键移动光标格，编辑时方向键移光标。
 * `<input>` 没有这个区分，所以用焦点 + 首次输入/双击来模拟。
 */
const cellEditing = ref(false)
/** 列宽（px，仅视图）：键为列号，缺省 120。 */
const colWidths = ref({})
const SHEET_COL_WIDTH = 120
const SHEET_COL_MIN = 48
const SHEET_COL_MAX = 480
/** 行号列宽（与 CSS 保持一致，用于算表格总宽）。 */
const SHEET_ROWNO_WIDTH = 44
/** 表格撤销 / 重做（快照栈，上限 50 步；与 Word 的浏览器撤销栈互不相干）。 */
const SHEET_HISTORY_LIMIT = 50
const sheetUndo = ref([])
const sheetRedo = ref([])
const canSheetUndo = computed(() => sheetUndo.value.length > 0)
const canSheetRedo = computed(() => sheetRedo.value.length > 0)
/**
 * 进入单元格时暂存的"改动前"快照。
 *
 * 只在第一次 `input` 时真正入栈：这样"一次单元格编辑 = 一步撤销"，
 * 而不是每敲一个字就压一格（50 步上限会被一次输入吃光）。
 */
let pendingSheetSnapshot = null

/** 选区矩形（行/列都是闭区间）。 */
const sheetRegion = computed(() => {
  const anchor = selectionAnchor.value
  const focus = selectionFocus.value
  return {
    top: Math.min(anchor.row, focus.row),
    bottom: Math.max(anchor.row, focus.row),
    left: Math.min(anchor.col, focus.col),
    right: Math.max(anchor.col, focus.col),
  }
})

/** 选区规模（用于复制提示与"是不是单格"判断）。 */
const sheetSelectionSize = computed(() => ({
  rows: sheetRegion.value.bottom - sheetRegion.value.top + 1,
  cols: sheetRegion.value.right - sheetRegion.value.left + 1,
}))

/** 整行选区提示（单行不显示区间）。 */
const rowSelectionLabel = computed(() => {
  const { top, bottom } = sheetRegion.value
  return bottom > top
    ? `第 ${top + 1}–${bottom + 1} 行（${bottom - top + 1} 行）`
    : `第 ${top + 1} 行`
})

/** 整列选区提示（单列不显示区间）。 */
const colSelectionLabel = computed(() => {
  const { left, right } = sheetRegion.value
  return right > left
    ? `${columnName(left)}–${columnName(right)} 列（${right - left + 1} 列）`
    : `${columnName(left)} 列`
})

/** 当前单元格地址（A1 形式）。 */
const activeCellLabel = computed(() => `${columnName(activeCell.value.col)}${activeCell.value.row + 1}`)

/** 当前单元格内容（只读展示在表格上方，避免用户看不到被列宽截断的长文本）。 */
const activeCellContent = computed(() => cellValue(activeCell.value.row, activeCell.value.col))

/** 表格总宽：`table-layout: fixed` 下必须显式给宽度，否则列宽会被表头内容撑开。 */
const sheetTableWidth = computed(() => {
  let total = SHEET_ROWNO_WIDTH
  for (let index = 0; index < gridCols.value; index += 1) total += colWidth(index)
  return `${total}px`
})

/**
 * 列宽（px）。
 * @param {number} colIndex 列号（0 起）
 * @returns {number} 宽度
 */
function colWidth(colIndex) {
  return colWidths.value[colIndex] || SHEET_COL_WIDTH
}

/**
 * 单元格是否在选区内（用于选区底色）。
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 * @returns {boolean} 是否选中
 */
function isInRegion(rowIndex, colIndex) {
  const region = sheetRegion.value
  return rowIndex >= region.top && rowIndex <= region.bottom && colIndex >= region.left && colIndex <= region.right
}

/**
 * 是否当前单元格（用于高亮描边）。
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 * @returns {boolean} 是否当前格
 */
function isActiveCell(rowIndex, colIndex) {
  return activeCell.value.row === rowIndex && activeCell.value.col === colIndex
}

/**
 * 行号表头是否处于选中态（整行选择时高亮整列表头）。
 * @param {number} rowIndex 行号
 * @returns {boolean} 是否选中
 */
function isRowSelected(rowIndex) {
  const region = sheetRegion.value
  return (
    selectionMode.value === 'row' && rowIndex >= region.top && rowIndex <= region.bottom
  )
}

/**
 * 列标表头是否处于选中态（整列选择时高亮整行表头）。
 * @param {number} colIndex 列号
 * @returns {boolean} 是否选中
 */
function isColSelected(colIndex) {
  const region = sheetRegion.value
  return (
    selectionMode.value === 'col' && colIndex >= region.left && colIndex <= region.right
  )
}

/**
 * 保证某个坐标落在**已物化**的矩阵里（补行补列）。
 *
 * 网格是"矩阵 + 虚拟空行空列"拼出来的（`gridRows = 矩阵行数 + 2`、
 * `gridCols = 最长行 + 1`），所以让第 `row` 行可见只要矩阵长度 > `row`、
 * 让第 `col` 列可见只要最长行 > `col` 即可。补的都是空行/空格，
 * `serializeSheet` 会裁掉尾部空白，所以落库内容不变。
 *
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 */
function ensureSheetCapacity(rowIndex, colIndex) {
  while (matrix.value.length <= rowIndex) matrix.value.push([])
  const width = colIndex + 1
  matrix.value.forEach((row) => {
    while (row.length < width) row.push('')
  })
}

/**
 * 按坐标找输入框（列顺序随 gridCols 变化，缓存 DOM 引用容易失效，所以现查）。
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 * @returns {HTMLInputElement|null} 输入框
 */
function cellInput(rowIndex, colIndex) {
  return (
    sheetEl.value?.querySelector(`input.viewer__cell-input[data-r="${rowIndex}"][data-c="${colIndex}"]`) || null
  )
}

/**
 * 选中一个单元格：更新地址、按需补行列、把焦点搬过去。
 * @param {number} rowIndex 目标行（可为负/越界，内部会夹到 0 并按需补行列）
 * @param {number} colIndex 目标列
 * @param {{extend?: boolean}} [options] `extend` = 保持锚点（区域选择）
 */
function selectCell(rowIndex, colIndex, options = {}) {
  const row = Math.max(0, rowIndex)
  const col = Math.max(0, colIndex)
  ensureSheetCapacity(row, col)
  activeCell.value = { row, col }
  selectionMode.value = 'cell'
  if (options.extend) {
    selectionFocus.value = { row, col }
  } else {
    selectionAnchor.value = { row, col }
    selectionFocus.value = { row, col }
  }
  cellEditing.value = false
  pendingSheetSnapshot = sheetSnapshot()
  nextTick(() => {
    const input = cellInput(row, col)
    if (!input) return
    input.focus()
    const end = input.value.length
    if (typeof input.setSelectionRange === 'function') input.setSelectionRange(end, end)
  })
}

/** 单元格获得焦点：切"选中态"，并把当前矩阵暂存为撤销基线。 */
function onCellFocus(rowIndex, colIndex) {
  // 程序化聚焦（键盘导航/Shift+扩展）时目标就是当前选区角，不能把锚点重置掉
  const keepRegion = selectionFocus.value.row === rowIndex && selectionFocus.value.col === colIndex
  activeCell.value = { row: rowIndex, col: colIndex }
  selectionMode.value = 'cell'
  cellEditing.value = false
  pendingSheetSnapshot = sheetSnapshot()
  if (keepRegion) return
  selectionAnchor.value = { row: rowIndex, col: colIndex }
  selectionFocus.value = { row: rowIndex, col: colIndex }
}

/** 单元格失焦：回到"选中态"（方向键恢复为移动光标格）。 */
function onCellBlur() {
  cellEditing.value = false
}

/** 双击进入文字编辑态（方向键交回输入框）。 */
function onCellDblClick() {
  cellEditing.value = true
}

/**
 * 选择表头前先让当前焦点（公式栏 / 单元格）提交并退出编辑。
 *
 * 必须先失焦再改 `activeCell`：公式栏的 blur 会把草稿写回"当前格"，
 * 若顺序反了，草稿会被写进刚选中的新行/新列。
 */
function blurActiveInput() {
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
}

/**
 * 选中整行（点行号；Shift+点行号 从锚点扩选）。
 *
 * @param {number} rowIndex 行号（0 起）
 * @param {boolean} [extend] 是否保持锚点做连续选择
 */
function selectRow(rowIndex, extend = false) {
  blurActiveInput()
  const row = Math.max(0, Math.min(rowIndex, gridRows.value - 1))
  const anchorRow = extend ? selectionAnchor.value.row : row
  selectionMode.value = 'row'
  selectionAnchor.value = { row: anchorRow, col: 0 }
  selectionFocus.value = { row, col: Math.max(0, gridCols.value - 1) }
  activeCell.value = { row, col: 0 }
  cellEditing.value = false
  pendingSheetSnapshot = sheetSnapshot()
}

/**
 * 选中整列（点列标；Shift+点列标 从锚点扩选）。
 *
 * @param {number} colIndex 列号（0 起）
 * @param {boolean} [extend] 是否保持锚点做连续选择
 */
function selectCol(colIndex, extend = false) {
  blurActiveInput()
  const col = Math.max(0, Math.min(colIndex, gridCols.value - 1))
  const anchorCol = extend ? selectionAnchor.value.col : col
  selectionMode.value = 'col'
  selectionAnchor.value = { row: 0, col: anchorCol }
  selectionFocus.value = { row: Math.max(0, gridRows.value - 1), col }
  activeCell.value = { row: 0, col }
  cellEditing.value = false
  pendingSheetSnapshot = sheetSnapshot()
}

/** 点左上角：选中整张表（只做选区高亮，不会让"删除行列"误删全表）。 */
function selectAll() {
  blurActiveInput()
  selectionMode.value = 'cell'
  selectionAnchor.value = { row: 0, col: 0 }
  selectionFocus.value = {
    row: Math.max(0, gridRows.value - 1),
    col: Math.max(0, gridCols.value - 1),
  }
  activeCell.value = { row: 0, col: 0 }
  cellEditing.value = false
  pendingSheetSnapshot = sheetSnapshot()
}

/**
 * 单元格输入：第一次输入时把暂存快照压入撤销栈，然后写矩阵。
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 * @param {string} value 新值
 */
function onCellInput(rowIndex, colIndex, value) {
  if (pendingSheetSnapshot) {
    commitSheetSnapshot(pendingSheetSnapshot)
    pendingSheetSnapshot = null
  }
  cellEditing.value = true
  selectionMode.value = 'cell'
  activeCell.value = { row: rowIndex, col: colIndex }
  setCell(rowIndex, colIndex, value)
}

/**
 * 公式栏同步：活动单元格内容变化时刷新草稿。
 *
 * 公式栏自己获得焦点时不覆盖，否则用户正在输入的内容会被格子里同步过来的旧值打断。
 * `flush: 'post'` 保证在 DOM 更新后再读 `document.activeElement`。
 */
watch(
  activeCellContent,
  (value) => {
    if (document.activeElement !== formulaEl.value) formulaDraft.value = value
  },
  { flush: 'post' },
)

/** 回车提交后光标下移时，短暂屏蔽 blur，避免旧值被写进新选中的单元格。 */
let skipFormulaBlur = false

/** 把草稿写回当前单元格（与直接编辑格子走同一条 `setCell` 路径）。 */
function commitFormula(moveDown) {
  if (kind.value !== 'excel') return
  const value = formulaDraft.value
  if (value !== activeCellContent.value) {
    if (pendingSheetSnapshot) {
      commitSheetSnapshot(pendingSheetSnapshot)
      pendingSheetSnapshot = null
    }
    setCell(activeCell.value.row, activeCell.value.col, value)
  }
  if (moveDown) {
    // 回车后光标下移一格；这一路会触发 blur，但它不再是一次「另一次提交」，
    // 否则刚提交的公式会被写进下一格（活动格此时已经变了）。
    skipFormulaBlur = true
    selectCell(activeCell.value.row + 1, activeCell.value.col)
    nextTick(() => {
      formulaDraft.value = activeCellContent.value
      skipFormulaBlur = false
    })
  } else {
    formulaDraft.value = activeCellContent.value
  }
}

/** 公式栏失焦：提交当前草稿（回车导致的失焦已由 `skipFormulaBlur` 接管）。 */
function onFormulaBlur() {
  if (skipFormulaBlur) return
  commitFormula(false)
}

/** Esc：放弃公式栏里的临时输入，恢复成单元格原值。 */
function syncFormulaFromCell() {
  formulaDraft.value = activeCellContent.value
  formulaEl.value?.blur()
}

/** 当前矩阵的深拷贝（快照）。 */
function sheetSnapshot() {
  return matrix.value.map((row) => [...row])
}

/**
 * 把快照压入撤销栈（与栈顶内容相同则跳过，避免"一次空操作占一格"）。
 * @param {string[][]} snapshot 改动前的矩阵
 */
function commitSheetSnapshot(snapshot) {
  const last = sheetUndo.value[sheetUndo.value.length - 1]
  if (last && serializeSheet(last) === serializeSheet(snapshot)) return
  sheetUndo.value.push(snapshot)
  if (sheetUndo.value.length > SHEET_HISTORY_LIMIT) sheetUndo.value.shift()
  sheetRedo.value = []
}

/** 撤销一步（矩阵快照栈；Word 走浏览器自己的撤销栈，两者互不影响）。 */
function sheetUndoStep() {
  if (!sheetUndo.value.length) return
  const previous = sheetUndo.value.pop()
  sheetRedo.value.push(sheetSnapshot())
  if (sheetRedo.value.length > SHEET_HISTORY_LIMIT) sheetRedo.value.shift()
  matrix.value = previous.map((row) => [...row])
  // 撤销后用户往往接着在当前格继续改，基线要重新对齐到"撤销后的状态"
  pendingSheetSnapshot = sheetSnapshot()
  clampActiveCell()
}

/** 重做一步（与 `sheetUndoStep` 对称）。 */
function sheetRedoStep() {
  if (!sheetRedo.value.length) return
  const next = sheetRedo.value.pop()
  sheetUndo.value.push(sheetSnapshot())
  if (sheetUndo.value.length > SHEET_HISTORY_LIMIT) sheetUndo.value.shift()
  matrix.value = next.map((row) => [...row])
  pendingSheetSnapshot = sheetSnapshot()
  clampActiveCell()
}

/** 矩阵被整体替换（撤销/重做）后，把选区夹回有效范围。 */
function clampActiveCell() {
  const row = Math.max(0, Math.min(activeCell.value.row, Math.max(0, matrix.value.length - 1)))
  const col = Math.max(0, activeCell.value.col)
  activeCell.value = { row, col }
  selectionMode.value = 'cell'
  selectionAnchor.value = { row, col }
  selectionFocus.value = { row, col }
}

/** 最后一个有内容的列号（-1 = 全空），删除列前用来判断"这一列到底有没有东西"。 */
function lastUsedColIndex() {
  let last = -1
  matrix.value.forEach((row) => {
    row.forEach((cell, index) => {
      if (String(cell ?? '') !== '') last = Math.max(last, index)
    })
  })
  return last
}

/** 在当前行**上方**插入空行（整行选区时插入等量行；光标停在新行）。 */
function insertRow() {
  commitSheetSnapshot(sheetSnapshot())
  const region = sheetRegion.value
  const rowMode = selectionMode.value === 'row'
  const index = rowMode ? region.top : activeCell.value.row
  const count = rowMode ? region.bottom - region.top + 1 : 1
  while (matrix.value.length <= index) matrix.value.push([])
  const blank = new Array(Math.max(1, gridCols.value)).fill('')
  matrix.value.splice(index, 0, ...Array.from({ length: count }, () => [...blank]))
  selectionMode.value = 'cell'
  activeCell.value = { row: index, col: rowMode ? 0 : activeCell.value.col }
  selectionAnchor.value = { ...activeCell.value }
  selectionFocus.value = { ...activeCell.value }
  pendingSheetSnapshot = sheetSnapshot()
  nextTick(() => cellInput(index, activeCell.value.col)?.focus())
}

/** 删除当前行；整行选区时删除选区内的所有行（至少保留 1 行）。 */
function deleteRow() {
  const rowMode = selectionMode.value === 'row'
  const region = sheetRegion.value
  const start = rowMode ? region.top : activeCell.value.row
  if (start >= matrix.value.length) {
    toast.push({ message: '这一行没有内容，无需删除', tone: 'warn' })
    return
  }
  const requested = rowMode ? region.bottom - region.top + 1 : 1
  let count = Math.min(requested, matrix.value.length - start)
  if (matrix.value.length - count < 1) count = matrix.value.length - 1
  if (count <= 0) {
    toast.push({ message: '至少保留 1 行', tone: 'warn' })
    return
  }
  commitSheetSnapshot(sheetSnapshot())
  matrix.value.splice(start, count)
  if (!matrix.value.length) matrix.value.push([])
  selectionMode.value = 'cell'
  activeCell.value = { row: Math.min(start, matrix.value.length - 1), col: rowMode ? 0 : activeCell.value.col }
  clampActiveCell()
  pendingSheetSnapshot = sheetSnapshot()
  nextTick(() => cellInput(activeCell.value.row, activeCell.value.col)?.focus())
}

/** 在当前列**左侧**插入空列（整列选区时插入等量列；光标停在新列）。 */
function insertCol() {
  commitSheetSnapshot(sheetSnapshot())
  const region = sheetRegion.value
  const colMode = selectionMode.value === 'col'
  const index = colMode ? region.left : activeCell.value.col
  const count = colMode ? region.right - region.left + 1 : 1
  const width = Math.max(gridCols.value, index + count)
  matrix.value = matrix.value.map((row) => {
    const cells = [...row]
    while (cells.length < width) cells.push('')
    cells.splice(index, 0, ...new Array(count).fill(''))
    return cells
  })
  selectionMode.value = 'cell'
  activeCell.value = { row: colMode ? 0 : activeCell.value.row, col: index }
  selectionAnchor.value = { ...activeCell.value }
  selectionFocus.value = { ...activeCell.value }
  pendingSheetSnapshot = sheetSnapshot()
  nextTick(() => cellInput(activeCell.value.row, index)?.focus())
}

/** 删除当前列；整列选区时删除选区内所有列（右侧还有内容时才允许）。 */
function deleteCol() {
  const colMode = selectionMode.value === 'col'
  const region = sheetRegion.value
  const start = colMode ? region.left : activeCell.value.col
  if (start > lastUsedColIndex()) {
    toast.push({ message: '这一列没有内容，无需删除', tone: 'warn' })
    return
  }
  const requested = colMode ? region.right - region.left + 1 : 1
  commitSheetSnapshot(sheetSnapshot())
  matrix.value = matrix.value.map((row) => {
    const cells = [...row]
    if (start < cells.length) cells.splice(start, Math.min(requested, cells.length - start))
    // 每行至少留一格，别产出长度 0 的行（模板与序列化都假定行至少有一列）
    return cells.length ? cells : ['']
  })
  selectionMode.value = 'cell'
  activeCell.value = { row: colMode ? 0 : activeCell.value.row, col: start }
  clampActiveCell()
  pendingSheetSnapshot = sheetSnapshot()
  nextTick(() => cellInput(activeCell.value.row, start)?.focus())
}

/**
 * 把选区导出成 TSV（Excel / 表格软件通用格式）。
 * @returns {string} TSV 文本
 */
function regionTsv() {
  const region = sheetRegion.value
  const lines = []
  for (let row = region.top; row <= region.bottom; row += 1) {
    const cells = []
    for (let col = region.left; col <= region.right; col += 1) cells.push(cellValue(row, col))
    lines.push(cells.join('\t'))
  }
  return lines.join('\n')
}

/**
 * `navigator.clipboard` 不可用（非安全上下文/权限被拒）时的退路。
 * @param {string} text 要复制的文本
 * @returns {boolean} 是否成功
 */
function fallbackCopyText(text) {
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', 'readonly')
  area.style.position = 'fixed'
  area.style.top = '-1000px'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  area.remove()
  return ok
}

/** 复制选区到剪贴板（TSV）。 */
async function copyRegion() {
  const text = regionTsv()
  const size = sheetSelectionSize.value
  let ok = false
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      ok = true
    } catch {
      ok = false
    }
  }
  if (!ok) ok = fallbackCopyText(text)
  if (ok) toast.success(`已复制 ${size.rows}×${size.cols} 区域`)
  else toast.push({ message: '复制失败：浏览器拒绝了剪贴板写入', tone: 'warn' })
}

/**
 * 粘贴：从当前单元格开始按 TSV 铺开（`\t` 分列、`\n` 分行）。
 * @param {ClipboardEvent} event paste 事件
 */
function onSheetPaste(event) {
  const text = event.clipboardData?.getData('text/plain')
  if (!text) return
  event.preventDefault()
  commitSheetSnapshot(sheetSnapshot())
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  // 末尾换行是复制时常见的尾巴，不该在表格里多铺一行空行
  while (lines.length > 1 && lines[lines.length - 1] === '') lines.pop()
  const start = { ...activeCell.value }
  let widest = 1
  lines.forEach((line, rowOffset) => {
    const cells = line.split('\t')
    widest = Math.max(widest, cells.length)
    cells.forEach((cell, colOffset) => setCell(start.row + rowOffset, start.col + colOffset, cell))
  })
  ensureSheetCapacity(start.row + lines.length - 1, start.col + widest - 1)
  selectionMode.value = 'cell'
  selectionAnchor.value = start
  selectionFocus.value = { row: start.row + lines.length - 1, col: start.col + widest - 1 }
  cellEditing.value = false
  // 粘贴也是一步改动；之后的输入要以"粘贴后"为基线再记一步
  pendingSheetSnapshot = sheetSnapshot()
}

/**
 * Shift+点击选矩形区域。
 *
 * 用 `mousedown` 而不是 `click` 并 `preventDefault()`：不然点下去先触发 focus，
 * 锚点会被重置成新格，区域永远只有一格。
 * @param {MouseEvent} event 鼠标事件
 */
function onSheetMousedown(event) {
  if (!event.shiftKey) return
  const input = event.target instanceof Element ? event.target.closest('input.viewer__cell-input') : null
  if (!input) return
  event.preventDefault()
  const row = Number(input.dataset.r)
  const col = Number(input.dataset.c)
  if (!Number.isFinite(row) || !Number.isFinite(col)) return
  selectionFocus.value = { row, col }
  activeCell.value = { row, col }
  // 把焦点也搬过去：Tab/方向键的起点是"聚焦的输入框"，不搬会出现
  // "选区在这一格、按 Tab 却从上一格跳走"的错位。
  // 这里 focus 触发的 onCellFocus 会因为 keepRegion 为真而保留锚点。
  input.focus()
}

/** 列宽拖拽的进行态（拖拽期间把 mousemove/mouseup 挂到 document 上）。 */
let colResizeState = null

/**
 * 开始拖列宽（表头右边缘 8px 热区）。
 * @param {number} colIndex 列号
 * @param {MouseEvent} event mousedown
 */
function startColResize(colIndex, event) {
  colResizeState = { colIndex, startX: event.clientX, startWidth: colWidth(colIndex) }
  document.addEventListener('mousemove', onColResizeMove)
  document.addEventListener('mouseup', stopColResize)
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
}

/** 拖拽中：按位移改列宽（48–480px）。 */
function onColResizeMove(event) {
  if (!colResizeState) return
  const { colIndex, startX, startWidth } = colResizeState
  const next = Math.min(
    SHEET_COL_MAX,
    Math.max(SHEET_COL_MIN, startWidth + (event.clientX - startX)),
  )
  colWidths.value = { ...colWidths.value, [colIndex]: next }
}

/** 结束拖拽：摘掉 document 监听并恢复光标。 */
function stopColResize() {
  colResizeState = null
  document.removeEventListener('mousemove', onColResizeMove)
  document.removeEventListener('mouseup', stopColResize)
  document.body.style.cursor = ''
  document.body.style.userSelect = ''
}

/** 方向键位移表。 */
const SHEET_ARROW_STEPS = {
  arrowup: [-1, 0],
  arrowdown: [1, 0],
  arrowleft: [0, -1],
  arrowright: [0, 1],
}

/**
 * Excel 键盘：Enter/Shift+Enter 上下、Tab/Shift+Tab 左右、方向键（选中态）移动、
 * Ctrl/⌘+Z 撤销、Ctrl/⌘+Shift+Z 重做、Ctrl/⌘+C 复制选区。
 * @param {KeyboardEvent} event 键盘事件
 */
function onSheetKeydown(event) {
  const target = event.target
  if (!(target instanceof HTMLInputElement) || !target.classList.contains('viewer__cell-input')) return
  const row = Number(target.dataset.r)
  const col = Number(target.dataset.c)
  if (!Number.isFinite(row) || !Number.isFinite(col)) return

  const key = String(event.key || '').toLowerCase()
  const meta = event.ctrlKey || event.metaKey

  if (meta && !event.altKey) {
    if (key === 'z') {
      event.preventDefault()
      if (event.shiftKey) sheetRedoStep()
      else sheetUndoStep()
      return
    }
    if (key === 'y') {
      event.preventDefault()
      sheetRedoStep()
      return
    }
    if (key === 'c') {
      const single = sheetSelectionSize.value.rows === 1 && sheetSelectionSize.value.cols === 1
      const textSelected = target.selectionStart !== target.selectionEnd
      // 单格 + 正在编辑 + 选中了局部文字：交回浏览器，别抢用户的"复制几个字"
      if (cellEditing.value && single && textSelected) return
      event.preventDefault()
      copyRegion()
      return
    }
    return
  }

  if (event.altKey) return

  if (key === 'enter') {
    event.preventDefault()
    selectCell(row + (event.shiftKey ? -1 : 1), col)
    return
  }
  if (key === 'tab') {
    event.preventDefault()
    selectCell(row, col + (event.shiftKey ? -1 : 1))
    return
  }
  if (key === 'escape') {
    cellEditing.value = false
    return
  }
  if (key in SHEET_ARROW_STEPS) {
    // 选中态（或空格子）方向键移动光标格；正在编辑已有内容时不动，免得打断输入
    if (cellEditing.value && target.value !== '') return
    event.preventDefault()
    const [rowStep, colStep] = SHEET_ARROW_STEPS[key]
    selectCell(row + rowStep, col + colStep, { extend: event.shiftKey })
  }
}

/** 追加一页幻灯片。 */
function addSlide() {
  slides.value.push({ title: '', bullets: [''] })
}

/**
 * 删除一页（至少留一页，否则保存出来的 PPT 是空文件）。
 * @param {number} index 页序号
 */
function removeSlide(index) {
  if (slides.value.length <= 1) {
    toast.push({ message: '至少保留一页', tone: 'warn' })
    return
  }
  slides.value.splice(index, 1)
}

/**
 * 修改某一页的要点（textarea 每行一条）。
 * @param {number} index 页序号
 * @param {string} value 文本域内容
 */
function setBullets(index, value) {
  slides.value[index].bullets = value.split('\n')
}

/** 当前编辑面的内容 → 将要保存的纯文本。 */
function payloadText() {
  if (kind.value === 'excel') return serializeSheet(matrix.value)
  if (kind.value === 'ppt') return serializeSlides(slides.value)
  return draft.value
}

/** 是否有未保存的改动（Word 比 HTML，其它类型比纯文本）。 */
const dirty = computed(() => {
  if (!editing.value) return false
  if (kind.value === 'word') return draftHtml.value !== wordInitialHtml.value
  return payloadText() !== (props.file?.text || '')
})

/** 转义成可安全塞进 `<p>` 的文本（后端还会再消毒一次，这里是第一道）。 */
function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

/**
 * 纯文本 → 受限 HTML：一行一段。
 *
 * 只给"老数据"用：本次改动之前保存的 docx（以及用户上传的 docx）在后端也能抽出
 * html，但万一抽取失败（`html` 为空串）就退回到这个按行拆段的形式，
 * 用户至少不会看到一个空白编辑区。
 *
 * @param {string} text 纯文本
 * @returns {string} 受限 HTML
 */
function textToHtml(text) {
  return String(text || '')
    .split('\n')
    .map((line) => `<p>${escapeHtml(line)}</p>`)
    .join('')
}

/** 把 contenteditable 的现状同步进草稿（HTML 用于保存，innerText 用于字数与降级）。 */
function syncDraft() {
  const element = docEl.value
  if (!element) return
  draftHtml.value = element.innerHTML
  wordText.value = element.innerText || ''
}

/** Word 编辑区输入：同步草稿并刷新工具栏按钮状态。 */
function onDocInput() {
  syncDraft()
  refreshMarks()
  // 每次输入都是一步可撤销改动（撤销栈由浏览器维护，这里只为按钮可用性计数）
  undoDepth.value += 1
  redoDepth.value = 0
}

/**
 * 撤销一步。
 *
 * `execCommand('undo')` 只作用于浏览器自己的撤销栈，所以计数只做 clamp，
 * 不会因为"多算一步"而删掉用户内容——最坏情况是按钮多亮一会儿。
 */
function undo() {
  if (!canUndo.value || !docEl.value) return
  restoreSelection()
  document.execCommand('undo')
  undoDepth.value = Math.max(0, undoDepth.value - 1)
  redoDepth.value += 1
  syncDraft()
  refreshMarks()
}

/** 重做一步（与 `undo` 对称）。 */
function redo() {
  if (!canRedo.value || !docEl.value) return
  restoreSelection()
  document.execCommand('redo')
  redoDepth.value = Math.max(0, redoDepth.value - 1)
  undoDepth.value += 1
  syncDraft()
  refreshMarks()
}

/**
 * 编辑区里的 `Ctrl/⌘+Z`（撤销）、`Ctrl/⌘+Shift+Z` / `Ctrl+Y`（重做）。
 *
 * 内容只有 contenteditable 会处理，但这里必须显式接管：否则浏览器原生撤销会
 * 绕过我们的计数器，按钮状态就与真实撤销栈脱节（"还能撤但按钮灰着"）。
 *
 * @param {KeyboardEvent} event 键盘事件
 */
function onDocKeydown(event) {
  if (!event.ctrlKey && !event.metaKey) return
  const key = (event.key || '').toLowerCase()
  if (key === 'z') {
    event.preventDefault()
    if (event.shiftKey) redo()
    else undo()
    return
  }
  if (key === 'y') {
    event.preventDefault()
    redo()
  }
}

/** 记住编辑区里最后一次选区（点工具栏会让 contenteditable 失焦）。 */
function rememberSelection() {
  const element = docEl.value
  const selection = window.getSelection()
  if (!element || !selection || selection.rangeCount === 0) return
  const range = selection.getRangeAt(0)
  if (element.contains(range.commonAncestorContainer)) savedRange = range.cloneRange()
}

/** 把选区恢复到工具栏操作之前的位置，没有记录时保持现状。 */
function restoreSelection() {
  const element = docEl.value
  if (!element) return
  element.focus()
  if (!savedRange) return
  const selection = window.getSelection()
  if (!selection) return
  selection.removeAllRanges()
  selection.addRange(savedRange)
}

/**
 * 安全地查命令开关状态（个别浏览器对未实现命令会抛异常）。
 * @param {string} name 命令名
 * @returns {boolean} 是否处于开启状态
 */
function queryCommandState(name) {
  try {
    return Boolean(document.queryCommandState(name))
  } catch {
    return false
  }
}

/**
 * 读选区当前字号（pt）。
 *
 * 两条路径：先问命令层（`styleWithCSS` 模式下 `queryCommandValue('fontSize')` 通常给
 * `"16px"`），拿不到再量选区锚点元素的计算样式——后者一定算得出来，是兜底。
 *
 * @param {Range} range 当前选区
 * @returns {number} 字号（pt，四舍五入；0 = 读不到）
 */
function readFontSizePt(range) {
  try {
    const raw = String(document.queryCommandValue('fontSize') || '').trim()
    const matched = /^(\d+(?:\.\d+)?)(px|pt)$/.exec(raw.toLowerCase())
    if (matched) {
      const number = Number(matched[1])
      const pt = matched[2] === 'px' ? number * 0.75 : number
      if (pt > 0) return Math.round(pt)
    }
  } catch {
    // 命令层拿不到就走下面的 DOM 路径
  }
  const node = range?.startContainer
  const element = node?.nodeType === 3 ? node.parentElement : node
  if (!(element instanceof Element)) return 0
  const px = Number.parseFloat(window.getComputedStyle(element).fontSize)
  return Number.isFinite(px) && px > 0 ? Math.round(px * 0.75) : 0
}

/**
 * 光标所在段落的块级标签，归一成 `p` / `h1` / `h2` / `h3`。
 *
 * `queryCommandValue('formatBlock')` 可能返回 `h1`、`<h1>`、`div`、`blockquote`……
 * 后端 `RICH_BLOCK_TAGS` 只认 p/div/h1/h2/h3/li/ul/ol，其余一律按"正文"展示。
 *
 * @returns {string} 标签名
 */
function readBlockTag() {
  try {
    const raw = String(document.queryCommandValue('formatBlock') || '')
      .toLowerCase()
      .replace(/[<>]/g, '')
    return ['h1', 'h2', 'h3'].includes(raw) ? raw : 'p'
  } catch {
    return 'p'
  }
}

/** 刷新工具栏按钮的按下状态（只看当前选区，不猜）。 */
function refreshMarks() {
  const element = docEl.value
  const selection = window.getSelection()
  if (!editing.value || kind.value !== 'word' || !element || !selection || !selection.rangeCount) {
    return
  }
  const range = selection.getRangeAt(0)
  if (!element.contains(range.commonAncestorContainer)) return

  let justify = 'left'
  if (queryCommandState('justifyCenter')) justify = 'center'
  else if (queryCommandState('justifyRight')) justify = 'right'
  else if (queryCommandState('justifyFull')) justify = 'justify'

  marks.value = {
    bold: queryCommandState('bold'),
    italic: queryCommandState('italic'),
    underline: queryCommandState('underline'),
    strike: queryCommandState('strikeThrough'),
    unordered: queryCommandState('insertUnorderedList'),
    ordered: queryCommandState('insertOrderedList'),
    justify,
    block: readBlockTag(),
    sup: queryCommandState('superscript'),
    sub: queryCommandState('subscript'),
  }
  currentFontSize.value = readFontSizePt(range)
}

/** 选区变化：既刷新按钮状态，也顺手记住位置。 */
function onSelectionChange() {
  rememberSelection()
  refreshMarks()
}

/**
 * 把浏览器可能产出的、后端白名单不认的标签改写成 `<span style>`。
 *
 * 两种要救的情况：
 *   1. `<font face/color>`：后端白名单会把 `font` 标签整个丢掉（只留文字），
 *      用户选的"宋体/红色"就会静默丢失——这类"看起来成功了其实没存上"最难排查；
 *   2. `<sup>` / `<sub>`：后端 `RICH_INLINE_TAGS` 里没有这两个标签，只认带
 *      `vertical-align: super/sub` 的 span。部分浏览器在 `styleWithCSS` 模式下
 *      仍然产出标签形式，不转一次上下标保存后就没了。
 */
function normalizeInlineStyles() {
  const element = docEl.value
  if (!element) return
  element.querySelectorAll('font').forEach((node) => {
    const span = document.createElement('span')
    const face = node.getAttribute('face')
    const color = node.getAttribute('color')
    if (face) span.style.fontFamily = face
    if (color) span.style.color = color
    while (node.firstChild) span.appendChild(node.firstChild)
    node.replaceWith(span)
  })
  element.querySelectorAll('sup, sub').forEach((node) => {
    const span = document.createElement('span')
    span.style.verticalAlign = node.tagName === 'SUP' ? 'super' : 'sub'
    while (node.firstChild) span.appendChild(node.firstChild)
    node.replaceWith(span)
  })
}

/**
 * 执行一个编辑命令。
 * @param {string} command execCommand 命令名
 * @param {string|null} [value] 命令参数（如字体名、颜色、`<h1>`）
 */
function exec(command, value = null) {
  if (!docEl.value) return
  restoreSelection()
  // 先切到 CSS 模式：否则加粗产出 `<b>`、颜色产出 `<font>`，
  // 而后端只认 `<span style>`（`<b>` 白名单里有，但 `<font>` 没有）
  document.execCommand('styleWithCSS', false, true)
  document.execCommand(command, false, value)
  normalizeInlineStyles()
  syncDraft()
  refreshMarks()
  // 格式命令也是一步可撤销改动（`removeFormat` 同样算）
  undoDepth.value += 1
  redoDepth.value = 0
}

/**
 * 设置字号：手动包 `<span style="font-size:Npt">`。
 *
 * 为什么不用 `execCommand('fontSize')`：它只接受 1-7 档的相对字号，
 * 浏览器会产出 `font-size: large` / `<font size="5">` 这类无法映射到 pt 的值，
 * 保存到 docx 时字号就丢了。手动包 span 能保证存下来的就是 `14pt`。
 *
 * @param {number} size 磅值（12 / 14 / 16 / 18 / 24 / 32）
 */
function applyFontSize(size) {
  const element = docEl.value
  if (!element) return
  restoreSelection()
  const selection = window.getSelection()
  if (!selection || !selection.rangeCount || selection.isCollapsed) {
    toast.push({ message: '先选中要调整字号的文字', tone: 'warn' })
    return
  }
  const range = selection.getRangeAt(0)

  // 选区正好覆盖一个已带字号的 span：就地改它。
  // 否则反复点 A+/A− 每点一次就包一层 span，几十次后 DOM 里会叠出一串嵌套。
  const startNode = range.startContainer
  const startElement = startNode?.nodeType === 3 ? startNode.parentElement : startNode
  const host = startElement instanceof Element ? startElement.closest('span[style*="font-size"]') : null
  let target
  if (host && element.contains(host) && range.toString() === host.textContent) {
    host.style.fontSize = `${size}pt`
    target = host
  } else {
    const span = document.createElement('span')
    span.style.fontSize = `${size}pt`
    span.appendChild(range.extractContents())
    range.insertNode(span)
    target = span
  }

  // 重新选中刚调好的内容：用户可以接着调字号/颜色，不用重新拖一遍
  const next = document.createRange()
  next.selectNodeContents(target)
  selection.removeAllRanges()
  selection.addRange(next)
  savedRange = next.cloneRange()
  syncDraft()
  refreshMarks()
  undoDepth.value += 1
  redoDepth.value = 0
}

/**
 * 字号微调（工具栏 `A−` / `A+`）：以选区当前字号为基准，按 1pt 步进，范围 9–72。
 *
 * 为什么要自己算而不用 `execCommand('fontSize')`：那条命令只接受 1–7 档**相对**字号，
 * 浏览器映射出来的 `small` / `x-large` 之类没法还原成 pt，存进 docx 就丢了。
 * 所以统一走 `applyFontSize`（手动包 span + `font-size: Npt`），落库值精确可控。
 *
 * @param {number} delta +1 / -1
 */
function stepFontSize(delta) {
  const base = currentFontSize.value || 12
  const next = Math.min(72, Math.max(9, base + delta))
  if (next === base) {
    toast.push({ message: `字号已经是 ${base}pt 的${delta > 0 ? '上限' : '下限'}`, tone: 'warn' })
    return
  }
  applyFontSize(next)
}

/**
 * 段落样式（正文 / 标题 1-3）。
 *
 * 后端 `RICH_BLOCK_TAGS` 认 p / h1 / h2 / h3，`build_docx_from_html` 会把它们落成
 * 对应段落样式，所以这一项是**真正能存住**的，不是界面装饰。
 *
 * @param {string} tag `p` / `h1` / `h2` / `h3`
 */
function applyBlock(tag) {
  const target = ['p', 'h1', 'h2', 'h3'].includes(tag) ? tag : 'p'
  exec('formatBlock', `<${target}>`)
}

/**
 * 字号下拉的 change 处理：应用后把下拉复位成"字号"。
 *
 * 为什么不保持选中值：字号是"一次性动作"（选完就作用到选区上），
 * 留在下拉里会让用户以为整篇文档都是这个字号。
 *
 * @param {Event} event change 事件
 */
function onSizeChange(event) {
  const size = Number(event.target.value)
  if (!size) return
  applyFontSize(size)
  event.target.value = ''
}

/**
 * 设置字体。
 * @param {string} name 字体名（空串 = 用户选回了占位项，忽略）
 */
function applyFont(name) {
  if (!name) return
  exec('fontName', name)
}

/**
 * 设置字体颜色。
 * @param {string} color `#rrggbb`
 */
function applyColor(color) {
  if (!color) return
  exec('foreColor', color)
}

/**
 * 当前选区覆盖的块级元素（段落 / 标题 / 列表项）。
 *
 * 缩进与行距是**段落属性**，不是字符属性：只对选中的整段生效，
 * 因此这里返回的是块元素而不是行内 span。
 *
 * @returns {HTMLElement[]} 文档顺序的块元素
 */
function selectedBlocks() {
  const element = docEl.value
  const selection = window.getSelection()
  if (!element || !selection || !selection.rangeCount) return []
  const range = selection.getRangeAt(0)
  const nodes = element.querySelectorAll('p,div,h1,h2,h3,li')
  return Array.from(nodes).filter((node) => {
    if (typeof range.intersectsNode === 'function') return range.intersectsNode(node)
    return node.contains(range.startContainer) || node.contains(range.endContainer)
  })
}

/**
 * 增加 / 减少段落缩进（按 24pt 步进，0–240pt）。
 *
 * 为什么不直接 `execCommand('indent')`：Chrome 会产出 `<blockquote>` 或
 * `margin-left:40px`，前者不在后端白名单里（保存即丢），后者单位不固定。
 * 这里直接写 `margin-left:Npt`，与后端 `_clean_length` 的 pt 口径严格一致。
 *
 * @param {number} delta +1 = 增加一级，-1 = 减少一级
 */
function adjustIndent(delta) {
  if (!docEl.value) return
  restoreSelection()
  const blocks = selectedBlocks()
  if (!blocks.length) {
    toast.push({ message: '先把光标放到要缩进的段落', tone: 'warn' })
    return
  }
  for (const block of blocks) {
    const raw = block.style.marginLeft || ''
    const current = raw.endsWith('px')
      ? (Number.parseFloat(raw) || 0) * 0.75
      : Number.parseFloat(raw) || 0
    const next = Math.min(INDENT_MAX_PT, Math.max(0, current + delta * INDENT_STEP_PT))
    if (next > 0) block.style.marginLeft = `${next}pt`
    else block.style.removeProperty('margin-left')
  }
  syncDraft()
  refreshMarks()
  // 直接改 DOM 样式不进浏览器的撤销栈，因此不增加 undoDepth（避免"撤销按钮亮着却撤不掉"）
}

/**
 * 设置段落行距（无单位倍数，docx 侧是倍数行距）。
 * @param {number} value 1 / 1.15 / 1.5 / 2
 */
function applyLineHeight(value) {
  if (!docEl.value || !value) return
  restoreSelection()
  const blocks = selectedBlocks()
  if (!blocks.length) return
  for (const block of blocks) block.style.lineHeight = String(value)
  syncDraft()
  refreshMarks()
  // 同缩进：直接改样式不进浏览器撤销栈，不增加 undoDepth
}

/** 行距下拉的 change 处理：应用后复位成占位项（一次性动作）。 */
function onLineHeightChange(event) {
  const value = Number(event.target.value)
  if (value) applyLineHeight(value)
  event.target.value = ''
}

/**
 * 设置文字高亮。
 *
 * `hiliteColor` 在 `styleWithCSS` 模式下产出 `background-color: #rrggbb` 的 span，
 * 与后端新增的 `background-color` 白名单对应；`transparent` 表示清除高亮
 * （后端 `_clean_color` 会丢弃它，docx 里就是没有高亮）。
 *
 * @param {string} color `#rrggbb` 或 `transparent`
 */
function applyHighlight(color) {
  if (!color) return
  exec('hiliteColor', color)
}

/** 高亮下拉的 change 处理：应用后复位。 */
function onHighlightChange(event) {
  const value = event.target.value
  if (value) applyHighlight(value)
  event.target.value = ''
}

/** 工具栏选区状态变化时的入口（编辑态才接管 document 事件）。 */
function bindSelectionWatcher() {
  document.addEventListener('selectionchange', onSelectionChange)
}

function unbindSelectionWatcher() {
  document.removeEventListener('selectionchange', onSelectionChange)
}

/**
 * 量出"当前可用的纸张宽度"。
 *
 * 编辑态量滚动容器、只读态量预览容器：两者内边距都是 20px，
 * 所以统一扣掉 40（不扣的话"适应宽度"会算出比可视区更大的倍率，横向多出一条滚动条）。
 *
 * @returns {number} 可用宽度（拿不到时返回 0）
 */
function availablePaperWidth() {
  const element = kind.value === 'word' && editing.value ? wordScrollEl.value : previewWrapEl.value
  if (!element) return 0
  return Math.max(0, element.clientWidth - 40)
}

/**
 * 设置 Word 纸张缩放。
 * @param {string} mode `'100'` / `'125'` / `'150'` / `'fit'`
 */
function setWordZoom(mode) {
  wordZoomMode.value = mode
  if (mode === 'fit') {
    const width = availablePaperWidth()
    // 拿不到宽度（未挂载/隐藏）时退回 100%，不要让纸突然缩成一条
    const ratio = width ? width / PAPER_WIDTH : 1
    wordZoom.value = Math.min(2, Math.max(0.5, Math.round(ratio * 100) / 100))
    return
  }
  wordZoom.value = Number(mode) / 100 || 1
}

/**
 * "适应宽度"要跟着容器尺寸重算：编辑态量的是纸张滚动区、只读态量的是预览容器，
 * 两者宽度不同（工具栏/缩放条占掉的高度也不同）。切状态后统一在这里补一次。
 */
async function refreshFitZoom() {
  if (wordZoomMode.value !== 'fit' || kind.value !== 'word') return
  await nextTick()
  setWordZoom('fit')
}

/** 进入编辑态：按类型建好编辑模型。 */
async function startEdit() {
  if (!canEdit.value) return
  const text = props.file?.text || ''
  zoom.value = 'fit'
  // 每次进入编辑都从"干净"开始：上一个文件/上一轮编辑的撤销栈不该被继承
  undoDepth.value = 0
  redoDepth.value = 0
  // 工具栏按钮的可用性只探测一次（不支持的命令按钮置灰，而不是点了没反应）
  if (!Object.keys(commandSupport.value).length) detectCommandSupport()
  if (kind.value === 'excel') {
    matrix.value = parseSheet(text).map((row) => [...row])
    activeCell.value = { row: 0, col: 0 }
    selectionAnchor.value = { row: 0, col: 0 }
    selectionFocus.value = { row: 0, col: 0 }
    selectionMode.value = 'cell'
    cellEditing.value = false
    colWidths.value = {}
    sheetUndo.value = []
    sheetRedo.value = []
    pendingSheetSnapshot = null
    formulaDraft.value = cellValue(0, 0)
  } else if (kind.value === 'ppt') {
    slides.value = parseSlides(text).map((slide) => ({ title: slide.title, bullets: [...slide.bullets] }))
  } else if (kind.value === 'word') {
    const html = props.file?.html || textToHtml(text)
    draftHtml.value = html
    wordText.value = text
    editing.value = true
    await nextTick()
    if (docEl.value) {
      // 用 innerHTML 写入：内容已经是后端消毒过的受限 HTML（段落 + span）
      docEl.value.innerHTML = html
      // 浏览器会把 `style="a:b"` 重排成 `style="a: b;"`，所以基线取重排后的结果：
      // 否则用户什么都没动，窗口也会认为"有未保存改动"，关闭时白弹一次确认框
      syncDraft()
      wordInitialHtml.value = draftHtml.value
      docEl.value.focus()
    }
    return
  } else {
    draft.value = text
  }
  editing.value = true
}

/** 放弃编辑（有改动先确认）。 */
async function cancelEdit() {
  if (dirty.value) {
    const accepted = await ui.ask({
      title: '放弃修改？',
      desc: '未保存的内容会丢失。',
      okLabel: '放弃修改',
      tone: 'danger',
    })
    if (!accepted) return
  }
  editing.value = false
}

/** 保存（整份覆盖）：Word 交 HTML，其它类型交纯文本。 */
async function save() {
  if (!props.file || saving.value) return
  saving.value = true
  /** 登录态走 driveApi，分享页走自定义 handler。 */
  const persist = props.saveHandler || ((payload) => driveApi.saveContent(props.file.id, payload))
  try {
    if (kind.value === 'word') {
      // 先同步一次：用户可能刚打完字就点了保存（input 事件已经同步过，这里是兜底）
      syncDraft()
      const result = await persist({ html: draftHtml.value })
      editing.value = false
      toast.success('已保存')
      emit('saved', {
        html: draftHtml.value,
        text: wordText.value,
        size_text: result.size_text,
        size: result.size,
        version: result.version,
      })
      return
    }
    const text = payloadText()
    const result = await persist(text)
    editing.value = false
    toast.success('已保存')
    emit('saved', {
      text,
      size_text: result.size_text,
      size: result.size,
      version: result.version,
    })
  } catch (error) {
    // 失败保持编辑态：草稿还在，用户可以重试或自己复制出去
    toast.error(error)
  } finally {
    saving.value = false
  }
}

/** 关闭窗口（编辑中有改动先确认）。 */
async function requestClose() {
  if (editing.value && dirty.value) {
    const accepted = await ui.ask({
      title: '关闭并放弃修改？',
      desc: '未保存的内容会丢失。',
      okLabel: '关闭',
      tone: 'danger',
    })
    if (!accepted) return
  }
  editing.value = false
  emit('close')
}

/** 关闭时清空模型，下次打开不会带着上一次的矩阵/页数组/格式状态。 */
function reset() {
  editing.value = false
  saving.value = false
  draft.value = ''
  draftHtml.value = ''
  wordInitialHtml.value = ''
  wordText.value = ''
  matrix.value = [['']]
  slides.value = []
  zoom.value = 'fit'
  wordZoom.value = 1
  wordZoomMode.value = '100'
  marks.value = {
    bold: false,
    italic: false,
    underline: false,
    strike: false,
    unordered: false,
    ordered: false,
    justify: 'left',
    block: 'p',
    sup: false,
    sub: false,
  }
  undoDepth.value = 0
  redoDepth.value = 0
  savedRange = null
  currentFontSize.value = 0
  activeCell.value = { row: 0, col: 0 }
  selectionAnchor.value = { row: 0, col: 0 }
  selectionFocus.value = { row: 0, col: 0 }
  selectionMode.value = 'cell'
  cellEditing.value = false
  colWidths.value = {}
  sheetUndo.value = []
  sheetRedo.value = []
  pendingSheetSnapshot = null
  formulaDraft.value = ''
  stopColResize()
  natural.value = { w: 0, h: 0 }
  mediaFailed.value = false
}

/**
 * 图片加载后记下原始像素（100% 缩放需要它）。
 * @param {Event} event load 事件
 */
function onImageLoad(event) {
  const image = event.target
  natural.value = { w: image.naturalWidth || 0, h: image.naturalHeight || 0 }
}

/** 缩放倍率（`'fit'` 时返回 null，模板据此切换自适应样式）。 */
const scale = computed(() => (typeof zoom.value === 'number' ? zoom.value : null))

/** 图片内联尺寸：不知道原始像素时退化为百分比缩放。 */
const imageStyle = computed(() => {
  if (scale.value === null) return {}
  if (natural.value.w) return { width: `${Math.round(natural.value.w * scale.value)}px`, maxWidth: 'none', maxHeight: 'none' }
  return { transform: `scale(${scale.value})` }
})

/** 放大 / 缩小（以 25% 为步进，下限 25%，上限 400%）。 */
function stepZoom(delta) {
  const current = scale.value ?? 1
  const next = Math.min(4, Math.max(0.25, Math.round((current + delta) * 100) / 100))
  zoom.value = next
}

/** 缩放文案。 */
const zoomLabel = computed(() => (scale.value === null ? '适应' : `${Math.round(scale.value * 100)}%`))

/**
 * Esc 关闭：监听挂在 document 上，焦点在任意子元素（含 contenteditable）都能触发。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  if (event.key === 'Escape') {
    event.stopPropagation()
    requestClose()
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      reset()
      document.addEventListener('keydown', onKeydown)
      bindSelectionWatcher()
      // 右栏「在线编辑」：窗口一打开就进编辑态（等价于窗口内点「在线编辑」）
      if (props.initialEditing && canEdit.value) startEdit()
    } else {
      document.removeEventListener('keydown', onKeydown)
      unbindSelectionWatcher()
      // 窗口关掉时拖拽可能还没结束（鼠标在窗口外松开），把 document 监听收干净
      stopColResize()
    }
  },
)

// 编辑 ↔ 只读切换后容器宽度变了，"适应宽度"要按新容器重算
watch(editing, () => {
  refreshFitZoom()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  unbindSelectionWatcher()
  stopColResize()
})
</script>

<template>
  <Teleport to="body">
    <div v-if="open && file" class="viewer" @click.self="requestClose">
      <section class="viewer__panel" role="dialog" aria-modal="true" :aria-label="file.name">
        <header class="viewer__head">
          <span class="viewer__type">
            <Icon :name="iconName" :size="18" />
          </span>

          <div class="viewer__identity">
            <div class="viewer__title-row">
              <h2 class="viewer__title truncate">{{ file.name }}</h2>
              <span v-if="editing" class="badge badge--moss">编辑中</span>
            </div>
            <p class="meta viewer__meta truncate">
              {{ file.mime_label }} · {{ file.size_text }}
            </p>
          </div>

          <div class="viewer__actions">
            <template v-if="editing">
              <button type="button" class="btn btn--primary btn--sm" :disabled="saving" @click="save">
                <Icon name="check" :size="14" />保存
              </button>
              <button type="button" class="btn btn--ghost btn--sm" :disabled="saving" @click="cancelEdit">
                取消
              </button>
            </template>
            <template v-else>
              <button
                v-if="canEdit"
                type="button"
                class="btn btn--primary btn--sm"
                @click="startEdit"
              >
                <Icon name="pencil" :size="14" />在线编辑
              </button>
              <a v-if="showDownload" class="btn btn--ghost btn--sm" :href="driveApi.downloadUrl(file.id)">
                <Icon name="download" :size="14" />下载
              </a>
            </template>
            <button type="button" class="btn btn--quiet btn--icon" title="关闭" aria-label="关闭" @click="requestClose">
              <Icon name="x" :size="16" />
            </button>
          </div>
        </header>

        <div class="viewer__body">
          <!-- 图片：可缩放（适应窗口 / 100% / 逐步放大） -->
          <div v-if="kind === 'image'" class="viewer__stage">
            <img
              v-if="file.imageUrl && !mediaFailed"
              class="viewer__img"
              :class="{ 'viewer__img--scaled': scale !== null }"
              :style="imageStyle"
              :src="file.imageUrl"
              :alt="file.name"
              @load="onImageLoad"
              @error="mediaFailed = true"
            />
            <FilePreview v-else kind="image" :hint="mediaHint" variant="board" />

            <div v-if="file.imageUrl && !mediaFailed" class="viewer__zoombar">
              <button type="button" class="viewer__zoom-btn" aria-label="缩小" @click="stepZoom(-0.25)">
                <Icon name="zoom-out" :size="15" />
              </button>
              <span class="viewer__zoom-label">{{ zoomLabel }}</span>
              <button type="button" class="viewer__zoom-btn" aria-label="放大" @click="stepZoom(0.25)">
                <Icon name="zoom-in" :size="15" />
              </button>
              <button type="button" class="viewer__zoom-btn" title="适应窗口" aria-label="适应窗口" @click="zoom = 'fit'">
                <Icon name="expand" :size="15" />
              </button>
              <button type="button" class="viewer__zoom-btn" title="原始大小" @click="zoom = 1">1:1</button>
            </div>
          </div>

          <!-- 视频 / 音频：直接在大窗里播放 -->
          <div v-else-if="kind === 'video' || kind === 'audio'" class="viewer__stage">
            <video
              v-if="kind === 'video' && file.mediaUrl && !mediaFailed"
              class="viewer__video"
              :src="file.mediaUrl"
              controls
              autoplay
              playsinline
              @error="mediaFailed = true"
            ></video>
            <audio
              v-else-if="kind === 'audio' && file.mediaUrl && !mediaFailed"
              class="viewer__audio"
              :src="file.mediaUrl"
              controls
              @error="mediaFailed = true"
            ></audio>
            <FilePreview v-else :kind="kind" :hint="mediaHint" variant="board" />
          </div>

          <!-- Word 编辑：格式工具栏 + 一张白纸（受限富文本） -->
          <div v-else-if="editing && kind === 'word'" class="viewer__word">
            <div class="viewer__toolbar" role="toolbar" aria-label="格式工具栏">
              <!-- ① 撤销 / 重做（WPS 习惯：最左） -->
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                title="撤销"
                aria-label="撤销"
                :disabled="!canUndo || !isCommandEnabled('undo')"
                @mousedown.prevent
                @click="undo"
              >
                ↶
              </button>
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                title="重做"
                aria-label="重做"
                :disabled="!canRedo || !isCommandEnabled('redo')"
                @mousedown.prevent
                @click="redo"
              >
                ↷
              </button>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ② 段落样式（正文 / 标题 1-3）：后端 RICH_BLOCK_TAGS 认 p/h1/h2/h3，能落成 docx 样式 -->
              <select
                class="viewer__tool-select viewer__tool-select--block"
                aria-label="段落样式"
                title="段落样式"
                :value="marks.block"
                :disabled="!isCommandEnabled('formatBlock')"
                @change="applyBlock($event.target.value)"
              >
                <option value="p">正文</option>
                <option value="h1">标题 1</option>
                <option value="h2">标题 2</option>
                <option value="h3">标题 3</option>
              </select>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ③ 字体 / 字号 -->
              <select
                class="viewer__tool-select viewer__tool-select--font"
                aria-label="字体"
                title="字体"
                :disabled="!isCommandEnabled('fontName')"
                @change="applyFont($event.target.value)"
              >
                <option v-for="font in WORD_FONTS" :key="`font-${font.value}`" :value="font.value">
                  {{ font.label }}
                </option>
              </select>

              <select
                class="viewer__tool-select viewer__tool-select--size"
                aria-label="字号"
                title="字号"
                @change="onSizeChange($event)"
              >
                <option value="">字号</option>
                <option v-for="size in WORD_SIZES" :key="`size-${size}`" :value="size">{{ size }}</option>
              </select>

              <!-- 字号微调：以选区真实字号为基准按 1pt 步进（9–72），落库值精确为 pt -->
              <span class="viewer__size-box" role="group" aria-label="字号微调">
                <button
                  type="button"
                  class="viewer__tool-btn viewer__tool-btn--text"
                  title="减小字号 1pt"
                  aria-label="减小字号"
                  @mousedown.prevent
                  @click="stepFontSize(-1)"
                >
                  A−
                </button>
                <span class="viewer__size-label mono" aria-live="polite">
                  {{ currentFontSize ? `${currentFontSize}pt` : '—' }}
                </span>
                <button
                  type="button"
                  class="viewer__tool-btn viewer__tool-btn--text"
                  title="增大字号 1pt"
                  aria-label="增大字号"
                  @mousedown.prevent
                  @click="stepFontSize(1)"
                >
                  A+
                </button>
              </span>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ④ 字符格式：加粗 / 斜体 / 下划线 / 删除线 -->
              <button
                type="button"
                class="viewer__tool-btn"
                :class="{ 'viewer__tool-btn--on': marks.bold }"
                title="加粗"
                aria-label="加粗"
                :aria-pressed="marks.bold"
                :disabled="!isCommandEnabled('bold')"
                @mousedown.prevent
                @click="exec('bold')"
              >
                <b>B</b>
              </button>
              <button
                type="button"
                class="viewer__tool-btn"
                :class="{ 'viewer__tool-btn--on': marks.italic }"
                title="斜体"
                aria-label="斜体"
                :aria-pressed="marks.italic"
                :disabled="!isCommandEnabled('italic')"
                @mousedown.prevent
                @click="exec('italic')"
              >
                <i>I</i>
              </button>
              <button
                type="button"
                class="viewer__tool-btn"
                :class="{ 'viewer__tool-btn--on': marks.underline }"
                title="下划线"
                aria-label="下划线"
                :aria-pressed="marks.underline"
                :disabled="!isCommandEnabled('underline')"
                @mousedown.prevent
                @click="exec('underline')"
              >
                <u>U</u>
              </button>
              <!-- 删除线：产出 `<strike>`/`<s>`，两者都在后端 `sanitize_html` 白名单里 -->
              <button
                type="button"
                class="viewer__tool-btn"
                :class="{ 'viewer__tool-btn--on': marks.strike }"
                title="删除线"
                aria-label="删除线"
                :aria-pressed="marks.strike"
                :disabled="!isCommandEnabled('strikeThrough')"
                @mousedown.prevent
                @click="exec('strikeThrough')"
              >
                <s>S</s>
              </button>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ⑤ 上标 / 下标（产出 `vertical-align: super|sub` 的 span，后端白名单认） -->
              <button
                type="button"
                class="viewer__tool-btn"
                :class="{ 'viewer__tool-btn--on': marks.sup }"
                title="上标"
                aria-label="上标"
                :aria-pressed="marks.sup"
                :disabled="!isCommandEnabled('superscript')"
                @mousedown.prevent
                @click="exec('superscript')"
              >
                x<sup>2</sup>
              </button>
              <button
                type="button"
                class="viewer__tool-btn"
                :class="{ 'viewer__tool-btn--on': marks.sub }"
                title="下标"
                aria-label="下标"
                :aria-pressed="marks.sub"
                :disabled="!isCommandEnabled('subscript')"
                @mousedown.prevent
                @click="exec('subscript')"
              >
                x<sub>2</sub>
              </button>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ⑥ 对齐 -->
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                :class="{ 'viewer__tool-btn--on': marks.justify === 'left' }"
                title="左对齐"
                aria-label="左对齐"
                :disabled="!isCommandEnabled('justifyLeft')"
                @mousedown.prevent
                @click="exec('justifyLeft')"
              >
                左
              </button>
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                :class="{ 'viewer__tool-btn--on': marks.justify === 'center' }"
                title="居中"
                aria-label="居中对齐"
                :disabled="!isCommandEnabled('justifyCenter')"
                @mousedown.prevent
                @click="exec('justifyCenter')"
              >
                中
              </button>
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                :class="{ 'viewer__tool-btn--on': marks.justify === 'right' }"
                title="右对齐"
                aria-label="右对齐"
                :disabled="!isCommandEnabled('justifyRight')"
                @mousedown.prevent
                @click="exec('justifyRight')"
              >
                右
              </button>
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                :class="{ 'viewer__tool-btn--on': marks.justify === 'justify' }"
                title="两端对齐"
                aria-label="两端对齐"
                :disabled="!isCommandEnabled('justifyFull')"
                @mousedown.prevent
                @click="exec('justifyFull')"
              >
                两端
              </button>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ⑦ 列表 -->
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                :class="{ 'viewer__tool-btn--on': marks.unordered }"
                title="无序列表"
                aria-label="无序列表"
                :disabled="!isCommandEnabled('insertUnorderedList')"
                @mousedown.prevent
                @click="exec('insertUnorderedList')"
              >
                • 列表
              </button>
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                :class="{ 'viewer__tool-btn--on': marks.ordered }"
                title="有序列表"
                aria-label="有序列表"
                :disabled="!isCommandEnabled('insertOrderedList')"
                @mousedown.prevent
                @click="exec('insertOrderedList')"
              >
                1. 列表
              </button>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ⑧ 段落缩进 / 行距（块级样式，落成 docx 的 left_indent / line_spacing） -->
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                title="增加段落缩进（24pt）"
                aria-label="增加缩进"
                @mousedown.prevent
                @click="adjustIndent(1)"
              >
                缩进+
              </button>
              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                title="减少段落缩进（24pt）"
                aria-label="减少缩进"
                @mousedown.prevent
                @click="adjustIndent(-1)"
              >
                缩进−
              </button>
              <select
                class="viewer__tool-select viewer__tool-select--line"
                aria-label="行距"
                title="行距"
                @change="onLineHeightChange($event)"
              >
                <option value="">行距</option>
                <option v-for="item in WORD_LINE_HEIGHTS" :key="`lh-${item}`" :value="item">
                  {{ item }} 倍
                </option>
              </select>

              <span class="viewer__tool-sep" aria-hidden="true"></span>

              <!-- ⑨ 字体颜色 / 文字高亮 / 清除格式 -->
              <span class="viewer__tool-colors" role="group" aria-label="字体颜色">
                <button
                  v-for="color in WORD_COLORS"
                  :key="`color-${color.value}`"
                  type="button"
                  class="viewer__tool-color"
                  :style="{ background: color.value }"
                  :title="`字体颜色：${color.label}`"
                  :aria-label="`字体颜色：${color.label}`"
                  :disabled="!isCommandEnabled('foreColor')"
                  @mousedown.prevent
                  @click="applyColor(color.value)"
                ></button>
              </span>

              <select
                class="viewer__tool-select viewer__tool-select--highlight"
                aria-label="文字高亮"
                title="文字高亮"
                :disabled="!isCommandEnabled('hiliteColor')"
                @change="onHighlightChange($event)"
              >
                <option value="">高亮</option>
                <option
                  v-for="item in WORD_HIGHLIGHTS"
                  :key="`hl-${item.value}`"
                  :value="item.value"
                >
                  高亮：{{ item.label }}
                </option>
                <option value="transparent">清除高亮</option>
              </select>

              <button
                type="button"
                class="viewer__tool-btn viewer__tool-btn--text"
                title="清除格式"
                aria-label="清除格式"
                :disabled="!isCommandEnabled('removeFormat')"
                @mousedown.prevent
                @click="exec('removeFormat')"
              >
                清除格式
              </button>

              <span class="viewer__toolbar-gap"></span>

              <!-- 常显字数：随输入更新（`wordCount` 由编辑区 innerText 去掉空白算出） -->
              <span class="meta viewer__word-count mono">{{ wordCount }} 字</span>
              <span class="meta viewer__toolbar-label">视图</span>
              <select
                class="viewer__tool-select"
                aria-label="视图缩放"
                title="视图缩放"
                :value="wordZoomMode"
                @change="setWordZoom($event.target.value)"
              >
                <option v-for="item in WORD_ZOOMS" :key="`zoom-${item.value}`" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </div>

            <div ref="wordScrollEl" class="viewer__scroll viewer__scroll--word">
              <div
                ref="docEl"
                class="viewer__doc viewer__doc--rich"
                contenteditable="true"
                spellcheck="false"
                role="textbox"
                aria-multiline="true"
                aria-label="文档内容"
                :style="{ zoom: String(wordZoom) }"
                @input="onDocInput"
                @keydown="onDocKeydown"
              ></div>
            </div>
          </div>

          <!-- Excel 编辑：真表格（每格一个 input，落库是 TSV） -->
          <div v-else-if="editing && kind === 'excel'" class="viewer__scroll viewer__scroll--sheet">
            <div class="viewer__sheet-tools">
              <!-- 当前单元格地址 + 公式栏（以 = 开头的内容会写成 Excel 公式） -->
              <span class="viewer__cell-pill" :title="`当前单元格 ${activeCellLabel}`">
                <span class="viewer__cell-ref mono">{{ activeCellLabel }}</span>
                <span class="viewer__formula-fx" aria-hidden="true">fx</span>
                <input
                  ref="formulaEl"
                  v-model="formulaDraft"
                  class="viewer__formula-input"
                  type="text"
                  spellcheck="false"
                  :aria-label="`公式栏：${activeCellLabel}`"
                  placeholder="输入内容；以 = 开头作为公式，如 =SUM(A1:A5)"
                  @keydown.enter.prevent="commitFormula(true)"
                  @keydown.esc.prevent="syncFormulaFromCell"
                  @blur="onFormulaBlur"
                />
              </span>

              <span class="viewer__sheet-tools-sep" aria-hidden="true"></span>

              <button
                type="button"
                class="btn btn--ghost btn--sm"
                title="撤销（Ctrl/⌘+Z）"
                aria-label="撤销"
                :disabled="!canSheetUndo"
                @click="sheetUndoStep"
              >
                ↶
              </button>
              <button
                type="button"
                class="btn btn--ghost btn--sm"
                title="重做（Ctrl/⌘+Shift+Z）"
                aria-label="重做"
                :disabled="!canSheetRedo"
                @click="sheetRedoStep"
              >
                ↷
              </button>

              <span class="viewer__sheet-tools-sep" aria-hidden="true"></span>

              <button
                type="button"
                class="btn btn--ghost btn--sm"
                title="在当前行上方插入一行"
                aria-label="插入行"
                @click="insertRow"
              >
                插入行
              </button>
              <button
                type="button"
                class="btn btn--ghost btn--sm"
                title="删除当前行"
                aria-label="删除行"
                @click="deleteRow"
              >
                删除行
              </button>
              <button
                type="button"
                class="btn btn--ghost btn--sm"
                title="在当前列左侧插入一列"
                aria-label="插入列"
                @click="insertCol"
              >
                插入列
              </button>
              <button
                type="button"
                class="btn btn--ghost btn--sm"
                title="删除当前列"
                aria-label="删除列"
                @click="deleteCol"
              >
                删除列
              </button>

              <span v-if="selectionMode === 'row'" class="meta viewer__sheet-selection">
                已选 {{ rowSelectionLabel }}
              </span>
              <span v-else-if="selectionMode === 'col'" class="meta viewer__sheet-selection">
                已选 {{ colSelectionLabel }}
              </span>

              <span class="viewer__toolbar-gap"></span>
              <span class="meta">Enter/Tab 移动 · Esc 退出编辑 · Shift+点击选区域 · 点行号/列标选中整行整列</span>
            </div>

            <div
              ref="sheetEl"
              class="viewer__sheet-wrap"
              @keydown="onSheetKeydown"
              @paste="onSheetPaste"
              @mousedown="onSheetMousedown"
            >
              <table class="viewer__sheet" :style="{ width: sheetTableWidth }">
                <colgroup>
                  <col :style="{ width: `${SHEET_ROWNO_WIDTH}px` }" />
                  <col v-for="col in gridCols" :key="`colw-${col}`" :style="{ width: `${colWidth(col - 1)}px` }" />
                </colgroup>
                <thead>
                  <tr>
                    <th
                      class="viewer__sheet-corner"
                      title="全选"
                      aria-label="全选"
                      @mousedown.prevent
                      @click="selectAll"
                    ></th>
                    <th
                      v-for="col in gridCols"
                      :key="`h${col}`"
                      class="viewer__sheet-col"
                      :class="{ 'viewer__sheet-head--selected': isColSelected(col - 1) }"
                      :title="`选中第 ${columnName(col - 1)} 列（Shift+点击可扩选）`"
                      @mousedown.prevent
                      @click="selectCol(col - 1, $event.shiftKey)"
                    >
                      {{ columnName(col - 1) }}
                      <!-- 列宽热区：8px，拖动改列宽（仅视图，不落库） -->
                      <span
                        class="viewer__col-grip"
                        role="separator"
                        aria-label="拖动调整列宽"
                        @mousedown.prevent.stop="startColResize(col - 1, $event)"
                        @click.stop
                      ></span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in gridRows" :key="`r${row}`">
                    <th
                      class="viewer__sheet-rowno"
                      :class="{ 'viewer__sheet-head--selected': isRowSelected(row - 1) }"
                      :title="`选中第 ${row} 行（Shift+点击可扩选）`"
                      @mousedown.prevent
                      @click="selectRow(row - 1, $event.shiftKey)"
                    >
                      {{ row }}
                    </th>
                    <td
                      v-for="col in gridCols"
                      :key="`c${row}-${col}`"
                      class="viewer__sheet-cell"
                      :class="{
                        'viewer__sheet-cell--selected': isInRegion(row - 1, col - 1),
                        'viewer__sheet-cell--active': isActiveCell(row - 1, col - 1),
                      }"
                    >
                      <input
                        class="viewer__cell-input"
                        type="text"
                        :value="cellValue(row - 1, col - 1)"
                        :data-r="row - 1"
                        :data-c="col - 1"
                        :aria-label="`${columnName(col - 1)}${row}`"
                        @focus="onCellFocus(row - 1, col - 1)"
                        @blur="onCellBlur"
                        @dblclick="onCellDblClick"
                        @input="onCellInput(row - 1, col - 1, $event.target.value)"
                      />
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- 明确交代什么存、什么不存：列宽/选区/撤销都是视图状态 -->
            <p class="viewer__sheet-note">
              内容会保存；以 = 开头的内容保存为 Excel 公式（由 Excel/WPS 打开时计算）；列宽、选区、撤销记录不保存
            </p>
          </div>

          <!-- PPT 编辑：一页一张卡片 -->
          <div v-else-if="editing && kind === 'ppt'" class="viewer__scroll viewer__scroll--slides">
            <div class="viewer__sheet-tools">
              <button type="button" class="btn btn--ghost btn--sm" @click="addSlide">
                <Icon name="plus" :size="13" />新页
              </button>
              <span class="meta">每页第一行是标题，其余行是要点</span>
            </div>
            <section v-for="(slide, index) in slides" :key="index" class="viewer__slide">
              <div class="viewer__slide-head">
                <input
                  class="viewer__slide-title-input"
                  type="text"
                  :value="slide.title"
                  :placeholder="`第 ${index + 1} 页标题`"
                  @input="slide.title = $event.target.value"
                />
                <button type="button" class="btn btn--quiet btn--sm" @click="removeSlide(index)">删除本页</button>
              </div>
              <textarea
                class="viewer__slide-body-input"
                :value="slide.bullets.join('\n')"
                spellcheck="false"
                aria-label="页面要点"
                @input="setBullets(index, $event.target.value)"
              ></textarea>
              <span class="viewer__slide-no">{{ index + 1 }} / {{ slides.length }}</span>
            </section>
          </div>

          <!-- 文本编辑 -->
          <div v-else-if="editing" class="viewer__scroll">
            <textarea
              v-model="draft"
              class="viewer__editor"
              spellcheck="false"
              aria-label="文本内容"
            ></textarea>
          </div>

          <!-- 只读：交给 FilePreview，与右栏小预览同一套渲染 -->
          <div v-else ref="previewWrapEl" class="viewer__preview-wrap">
            <!-- Word 只读也留一个缩放视图：用户刚编辑完缩小看整体，不该一退出编辑就跳回 100% -->
            <div v-if="kind === 'word'" class="viewer__viewbar">
              <span class="meta">视图</span>
              <select
                class="viewer__tool-select"
                aria-label="视图缩放"
                title="视图缩放"
                :value="wordZoomMode"
                @change="setWordZoom($event.target.value)"
              >
                <option v-for="item in WORD_ZOOMS" :key="`view-${item.value}`" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </div>

            <FilePreview
              class="viewer__preview"
              :kind="kind"
              :name="file.name"
              :text="file.text"
              :html="file.html"
              :image-url="file.imageUrl"
              :media-url="file.mediaUrl"
              :hint="file.hint"
              :truncated="file.truncated"
              :zoom="kind === 'word' ? wordZoom : 1"
              variant="board"
            />
          </div>
        </div>

        <footer v-if="editing && (editWarning || truncateNote)" class="viewer__foot">
          <p v-if="editWarning" class="viewer__note">
            <Icon name="warning" :size="14" />{{ editWarning }}
          </p>
          <p v-if="truncateNote" class="viewer__note">
            <Icon name="warning" :size="14" />{{ truncateNote }}
          </p>
        </footer>

        <!-- 状态栏：Word 字数 / Excel 行列 / PPT 页数 / 图片像素，右侧是读写模式 -->
        <div class="viewer__status">
          <span class="viewer__status-text truncate">{{ docStats }}</span>
          <span class="viewer__status-gap"></span>
          <span class="viewer__status-mode" :class="{ 'viewer__status-mode--editing': editing }">
            {{ modeLabel }}
          </span>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.viewer {
  position: fixed;
  inset: 0;
  /* 比 `--z-modal` 低一层：放弃修改的确认框也是 `.modal`（同层级），
     两者同为 50 时后挂载的窗口会盖住确认框，用户点了取消却看不到弹窗 */
  z-index: calc(var(--z-modal, 50) - 1);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: var(--color-overlay);
  box-sizing: border-box;
}

.viewer__panel {
  display: flex;
  flex-direction: column;
  width: min(1180px, 100%);
  height: min(820px, 100%);
  min-height: 0;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-card, 12px);
  box-shadow: 0 18px 48px var(--color-shadow);
  overflow: hidden;
}

.viewer__head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 0 0 auto;
  padding: 10px 14px;
  border-bottom: 1px solid var(--color-border);
  background: var(--color-surface);
}

.viewer__type {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: var(--color-surface-3);
  color: var(--color-text-muted);
}

.viewer__identity {
  display: flex;
  flex-direction: column;
  gap: 1px;
  flex: 1 1 auto;
  min-width: 0;
}

.viewer__title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.viewer__title {
  min-width: 0;
  font-size: 14px;
  font-weight: 600;
}

.viewer__title-row .badge {
  flex: 0 0 auto;
}

.viewer__meta {
  font-size: 11.5px;
}

.viewer__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}

.viewer__body {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  /* 文档桌面（比卡片底再深一档）：白纸要浮在桌面上，才像"打开了一个文件" */
  background: var(--color-desk);
}

.viewer__preview {
  min-height: 0;
}

/* ---- 图片/视频舞台 ---- */
.viewer__stage {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 1;
  min-height: 0;
  min-width: 0;
  padding: 16px 16px 44px;
  background: var(--color-surface-3);
  overflow: auto;
}

.viewer__img {
  display: block;
  max-width: 100%;
  max-height: 100%;
  border-radius: 4px;
  box-shadow: 0 6px 20px var(--color-shadow);
}

.viewer__img--scaled {
  /* 放大后要有滚动条可逛，不能让图被容器裁掉 */
  flex: 0 0 auto;
}

.viewer__video {
  width: 100%;
  max-height: 100%;
  border-radius: 6px;
  background: var(--color-ink);
}

.viewer__audio {
  width: min(560px, 100%);
}

.viewer__zoombar {
  position: absolute;
  right: 16px;
  bottom: 8px;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-pill, 100px);
  background: var(--color-surface);
  box-shadow: 0 2px 8px var(--color-shadow);
}

.viewer__zoom-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  height: 24px;
  padding: 0 6px;
  border: 0;
  border-radius: var(--radius-pill, 100px);
  background: none;
  color: var(--color-text-muted);
  font-size: 11px;
  cursor: pointer;
}

.viewer__zoom-btn:hover {
  background: var(--color-surface-3);
  color: var(--color-text);
}

.viewer__zoom-label {
  min-width: 44px;
  text-align: center;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--color-text-muted);
}

/* ---- 编辑区 ---- */
.viewer__scroll {
  flex: 1;
  min-height: 0;
  min-width: 0;
  overflow: auto;
  padding: 20px;
}

.viewer__scroll--slides {
  display: flex;
  flex-direction: column;
  gap: 14px;
}/* 表格编辑：外层不再滚动，交给 `.viewer__sheet-wrap` 滚，
   这样列标行可以一直贴在顶部（和表格软件一致） */
.viewer__scroll--sheet {
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

/* ---- Word 格式工具栏（只在 Word 编辑态出现） ---- */
.viewer__word {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  min-width: 0;
}

.viewer__toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  flex: 0 0 auto;
  padding: 6px 10px;
  border-bottom: 1px solid var(--color-border);
  background: var(--color-surface);
}

.viewer__toolbar-gap {
  flex: 1;
}

.viewer__toolbar-label {
  font-size: 11.5px;
}

.viewer__tool-select {
  height: 26px;
  padding: 0 4px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  background: var(--color-surface);
  color: var(--color-text);
  font-size: 11.5px;
  cursor: pointer;
}

.viewer__tool-select--font {
  min-width: 88px;
}

.viewer__tool-select--size {
  min-width: 64px;
}

.viewer__tool-select--block {
  min-width: 78px;
}

.viewer__tool-select--line {
  min-width: 66px;
}

.viewer__tool-select--highlight {
  min-width: 92px;
}

/* 字号微调：两个按钮夹一个当前值，值要等宽居中，否则输入时整条工具栏会抖 */
.viewer__size-box {
  display: inline-flex;
  align-items: center;
  gap: 1px;
}

.viewer__size-label {
  min-width: 34px;
  text-align: center;
  font-size: 11px;
  color: var(--color-text-muted);
}

/* 分隔线用 1px 竖线而不是 margin：按钮很多，靠间距分组会让用户分不清哪几个是一组 */
.viewer__tool-sep {
  width: 1px;
  height: 16px;
  margin: 0 2px;
  background: var(--color-border);
}

.viewer__tool-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  height: 26px;
  padding: 0 5px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: none;
  color: var(--color-text);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.viewer__tool-btn--text {
  font-weight: 500;
}

.viewer__tool-btn:hover {
  background: var(--color-surface-3);
}

/* 按下状态必须能一眼看出来：加粗/斜体/对齐都是"开关"，不知道当前开着就没法用 */
.viewer__tool-btn--on {
  border-color: var(--color-success);
  background: var(--color-success-bg);
  color: var(--color-success);
}

/* 撤销/重做在无可撤销步骤时必须看得出来（否则用户会以为按钮坏了） */
.viewer__tool-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.viewer__tool-btn:disabled:hover {
  background: none;
}

/* 命令不支持时下拉/色块也要看得出来不可用（和按钮同一语言） */
.viewer__tool-select:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.viewer__tool-color:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

/* 工具栏右侧常显字数：等宽 + 不换行，输入时不给工具栏带来宽度抖动 */
.viewer__word-count {
  white-space: nowrap;
  color: var(--color-text-muted);
}

.viewer__tool-colors {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.viewer__tool-color {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid var(--color-border-strong);
  border-radius: 50%;
  cursor: pointer;
}

.viewer__tool-color:hover {
  box-shadow: 0 0 0 2px var(--color-success-bg);
}

/* ---- 只读预览容器（Word 的缩放条要贴着纸张上方） ---- */
.viewer__preview-wrap {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  min-width: 0;
}

.viewer__viewbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
  padding: 6px 14px;
  border-bottom: 1px solid var(--color-border);
  background: var(--color-surface);
}

/* Word 白纸：与只读预览里的 `.fp__paper--doc` 严格同尺寸（720×1018，A4 比例），
   这样点「在线编辑」纸不会跳一下。常驻的绿色描边是刻意的——白纸在只读/编辑两种
   状态下长得一样，没有描边用户看不出已经可以打字了。 */
.viewer__doc {
  width: 720px;
  max-width: 100%;
  min-height: 1018px;
  margin: 0 auto;
  padding: 9% 14%;
  box-sizing: border-box;
  border-radius: 4px;
  background: var(--color-paper);
  color: var(--color-ink);
  box-shadow: 0 2px 10px var(--color-shadow), 0 0 0 2px var(--color-success);
  font-size: 15px;
  line-height: 1.9;
  /* 纯文本按换行渲染，用户敲的每一个回车都可见 */
  white-space: pre-wrap;
  word-break: break-word;
  outline: none;
  caret-color: var(--color-ink);
}

.viewer__doc:focus {
  box-shadow: 0 1px 4px var(--color-shadow), 0 0 0 3px var(--color-success);
}

/* Word 富文本正文：换行已经由块元素表达，所以不能再走 pre-wrap
   （否则标签之间的源码换行会被当成正文渲染成空行）。
   `v-html` 注入进来的节点拿不到 scoped 属性，子元素规则必须走 `:deep()`。 */
.viewer__doc--rich {
  white-space: normal;
}

.viewer__doc--rich :deep(p),
.viewer__doc--rich :deep(h1),
.viewer__doc--rich :deep(h2),
.viewer__doc--rich :deep(h3) {
  margin: 0;
  min-height: 1.9em;
  white-space: pre-wrap;
  word-break: break-word;
}

.viewer__doc--rich :deep(h1) {
  font-size: 1.6em;
  font-weight: 700;
}

.viewer__doc--rich :deep(h2) {
  font-size: 1.35em;
  font-weight: 700;
}

.viewer__doc--rich :deep(h3) {
  font-size: 1.15em;
  font-weight: 700;
}

/* 全局 reset 去掉了列表符号，富文本里必须显式加回来 */
.viewer__doc--rich :deep(ul),
.viewer__doc--rich :deep(ol) {
  margin: 0;
  padding-left: 1.6em;
}

.viewer__doc--rich :deep(ul) {
  list-style: disc outside;
}

.viewer__doc--rich :deep(ol) {
  list-style: decimal outside;
}

.viewer__doc--rich :deep(li) {
  min-height: 1.9em;
}

.viewer__sheet-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  row-gap: 6px;
  margin-bottom: 10px;
}

.viewer__sheet-tools .meta {
  font-size: 11.5px;
}

.viewer__sheet-tools-sep {
  width: 1px;
  height: 16px;
  background: var(--color-border);
}

/* 当前单元格：地址 + 公式栏（长内容在这里也能完整查看与编辑） */
.viewer__cell-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 1 460px;
  min-width: 220px;
  max-width: 460px;
  padding: 2px 8px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  background: var(--color-surface);
}

.viewer__cell-ref {
  flex: 0 0 auto;
  min-width: 30px;
  font-weight: 600;
  font-size: 11.5px;
  color: var(--color-text);
}

.viewer__formula-fx {
  flex: 0 0 auto;
  font-size: 10px;
  font-weight: 700;
  font-style: italic;
  color: var(--color-text-faint);
  user-select: none;
}

.viewer__formula-input {
  flex: 1 1 auto;
  min-width: 0;
  padding: 1px 0;
  border: 0;
  background: transparent;
  outline: none;
  font-size: 11.5px;
  color: var(--color-text);
  font-variant-numeric: tabular-nums;
}

.viewer__formula-input::placeholder {
  color: var(--color-text-faint);
}

.viewer__sheet-note {
  flex: 0 0 auto;
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--color-text-faint);
}

.viewer__sheet-wrap {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  background: var(--color-paper);
}

/* `table-layout: fixed` + `<colgroup>`：列宽完全由 `colWidths` 决定。
   用 auto 的话 input 的固有宽度会把 120px 的列撑成 170px，拖列宽就"拖不动"了。
   表格总宽由 `sheetTableWidth` 显式给（fixed 布局下必须）。 */
.viewer__sheet {
  width: auto;
  border-collapse: collapse;
  table-layout: fixed;
  font-variant-numeric: tabular-nums;
  font-size: 13px;
}

.viewer__sheet th,
.viewer__sheet td {
  border: 1px solid var(--color-border);
  padding: 0;
}

.viewer__sheet-col,
.viewer__sheet-rowno,
.viewer__sheet-corner {
  background: var(--color-surface-3);
  color: var(--color-text-muted);
  font-weight: 500;
  font-size: 11.5px;
  text-align: center;
  height: 26px;
}

/* 列头要能挂拖拽热区 */
.viewer__sheet-col {
  position: relative;
}

/* 行号 / 列标点一下就是整行 / 整列选择，光标示意可点 */
.viewer__sheet-col,
.viewer__sheet-rowno,
.viewer__sheet-corner {
  cursor: pointer;
  user-select: none;
}

/* 表头选中态：与单元格选区同色，一眼能看出"整行/整列被选中" */
.viewer__sheet-head--selected {
  background: var(--color-success-bg);
  color: var(--color-success);
  font-weight: 600;
}

/* 整行/整列选择提示（插在行列插删按钮与快捷键提示之间） */
.viewer__sheet-selection {
  color: var(--color-success);
  font-weight: 600;
}

/* 列宽热区：8px 宽，压在列头右边缘（一半悬在缝上，靠近就能抓到） */
.viewer__col-grip {
  position: absolute;
  top: 0;
  right: -4px;
  bottom: 0;
  width: 8px;
  cursor: col-resize;
  user-select: none;
  z-index: 1;
}

.viewer__col-grip:hover {
  background: var(--color-success-bg);
}

.viewer__sheet-corner,
.viewer__sheet-rowno {
  min-width: 40px;
  width: 40px;
  position: sticky;
  left: 0;
  z-index: 1;
}

.viewer__sheet-corner {
  z-index: 2;
}

.viewer__sheet-cell {
  background: var(--color-paper);
  overflow: hidden;
}

/* 区域选择：底色标记即可，别加边框（会顶动列宽） */
.viewer__sheet-cell--selected {
  background: var(--color-success-bg);
}

/* 当前单元格：内描边，和 focus-within 同一视觉语言 */
.viewer__sheet-cell--active {
  box-shadow: inset 0 0 0 2px var(--color-success);
}

.viewer__cell-input {
  width: 100%;
  height: 30px;
  padding: 0 8px;
  box-sizing: border-box;
  border: 0;
  background: none;
  color: var(--color-ink);
  font: inherit;
  outline: none;
}

.viewer__sheet-cell:focus-within {
  box-shadow: inset 0 0 0 2px var(--color-success);
}

.viewer__slide {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 720px;
  width: 100%;
  margin: 0 auto;
  padding: 18px 20px 26px;
  box-sizing: border-box;
  border-radius: 6px;
  background: var(--color-paper);
  color: var(--color-ink);
  box-shadow: 0 1px 4px var(--color-shadow), 0 0 0 1px var(--color-border);
}

.viewer__slide-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.viewer__slide-title-input {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  background: var(--color-paper);
  color: var(--color-ink);
  font-size: 15px;
  font-weight: 600;
  outline: none;
}

.viewer__slide-body-input {
  min-height: 120px;
  padding: 8px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  background: var(--color-paper);
  color: var(--color-ink);
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.7;
  resize: vertical;
  outline: none;
}

.viewer__slide-title-input:focus,
.viewer__slide-body-input:focus {
  border-color: var(--color-success);
  box-shadow: 0 0 0 2px var(--color-success-bg);
}

.viewer__slide-no {
  position: absolute;
  right: 12px;
  bottom: 6px;
  font-size: 10.5px;
  color: var(--color-text-faint);
}

/* 文本编辑：等宽、无边框，看起来就是"纸上的字"，而不是一个输入框 */
.viewer__editor {
  display: block;
  width: 100%;
  min-height: 60vh;
  margin: 0 auto;
  padding: 24px 28px;
  box-sizing: border-box;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: var(--color-paper);
  color: var(--color-ink);
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.7;
  resize: none;
  outline: none;
}

.viewer__editor:focus {
  border-color: var(--color-success);
  box-shadow: 0 0 0 2px var(--color-success-bg);
}

.viewer__foot {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 0 0 auto;
  padding: 8px 14px;
  border-top: 1px solid var(--color-border);
  background: var(--color-warn-bg);
}

.viewer__note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: 11.5px;
  color: var(--color-warn);
}

/* 底部状态栏：高度固定 26px，像文档软件的"字数栏"，不抢内容区的高度 */
.viewer__status {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 0 0 auto;
  height: 26px;
  padding: 0 14px;
  border-top: 1px solid var(--color-border);
  background: var(--color-surface);
  font-size: 11.5px;
  color: var(--color-text-muted);
}

.viewer__status-gap {
  flex: 1;
}

.viewer__status-text {
  min-width: 0;
  font-variant-numeric: tabular-nums;
}

.viewer__status-mode {
  flex: 0 0 auto;
  padding: 1px 8px;
  border-radius: var(--radius-pill, 100px);
  background: var(--color-surface-3);
  color: var(--color-text-faint);
}

.viewer__status-mode--editing {
  background: var(--color-success-bg);
  color: var(--color-success);
}

@media (max-width: 760px) {
  .viewer {
    padding: 0;
  }

  .viewer__panel {
    width: 100%;
    height: 100%;
    border-radius: 0;
    border: 0;
  }

  .viewer__head {
    flex-wrap: wrap;
  }

  .viewer__doc {
    padding: 24px 20px;
  }

  .viewer__scroll {
    padding: 12px;
  }
}
</style>
