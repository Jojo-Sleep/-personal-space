/**
 * 在线文档的**纯文本 ⇄ 结构化视图**转换（表格 / 幻灯片 / 段落）。
 *
 * 为什么单独一个 utils：预览（`FilePreview`）与编辑窗口（`FileViewer`）都要
 * 把同一段文本拆成"行列"或"页"，如果各写一份，预览与编辑的列对齐规则迟早会分歧
 * ——用户会看到预览 3 列、点编辑变 2 列。
 *
 * 拆分规则**必须与后端 `app/services/office.py` 保持一致**：
 *   - Excel：一行一行；行内优先按 Tab 拆列，没有 Tab 时按逗号拆列；
 *   - PPT：整行恰好是 `---` 时切页，每页第一行是标题、其余是要点；
 *   - Word / 文本：一行一段。
 *
 * 归一化（结构化视图 → 纯文本）也刻意与后端对称：列之间写 `\t`，
 * 页之间写单独一行 `---`。所以「打开 → 保存」不做任何修改时是幂等的。
 */

/** PPT 分页符（与后端 `PPT_PAGE_SEPARATOR` 同值）。 */
export const PAGE_SEPARATOR = '---'

/**
 * 一行文本 → 单元格数组。
 * @param {string} line 一行
 * @returns {string[]} 单元格
 */
export function splitCells(line) {
  const text = String(line ?? '')
  // 以 `=` 开头视为公式整格保留：`=SUM(A1,A2)` 里的逗号是参数分隔符，
  // 按逗号拆开会把一条公式切成两个坏单元格（与后端 `_split_cells` 同规则）。
  if (text.startsWith('=')) return [text]
  if (text.includes('\t')) return text.split('\t')
  if (text.includes(',')) return text.split(',')
  return [text]
}

/**
 * 纯文本 → 二维表格（索引 `[行][列]`）。
 *
 * 末尾的空行会被丢掉：Excel 里"最后一行有内容"才是常态，
 * 多出来的空行会让预览下面拖出一条长尾巴。
 *
 * @param {string} text 纯文本
 * @returns {string[][]} 至少 `[['']]`
 */
export function parseSheet(text) {
  const lines = String(text ?? '').split('\n')
  const rows = lines.map((line) => splitCells(line))
  while (rows.length > 1 && rows[rows.length - 1].every((cell) => cell === '')) rows.pop()
  return rows.length ? rows : [['']]
}

/**
 * 二维表格 → 纯文本（列用 `\t`，行尾空单元格丢弃）。
 * @param {string[][]} rows 表格
 * @returns {string} 纯文本
 */
export function serializeSheet(rows) {
  return (rows || [])
    .map((row) => {
      const cells = [...(row || [])]
      while (cells.length && String(cells[cells.length - 1] ?? '') === '') cells.pop()
      return cells.join('\t')
    })
    .join('\n')
}

/**
 * 纯文本 → 幻灯片数组（每页 `{title, bullets}`）。
 * @param {string} text 纯文本
 * @returns {Array<{title: string, bullets: string[]}>} 至少一页
 */
export function parseSlides(text) {
  const pages = []
  let current = []
  for (const line of String(text ?? '').split('\n')) {
    if (line.trim() === PAGE_SEPARATOR) {
      pages.push(current)
      current = []
      continue
    }
    current.push(line)
  }
  pages.push(current)
  return pages.map((lines) => {
    const bullets = [...lines]
    const title = (bullets.shift() || '').trim()
    while (bullets.length && bullets[bullets.length - 1] === '') bullets.pop()
    return { title, bullets }
  })
}

/**
 * 幻灯片数组 → 纯文本（与 `parseSlides` 对称）。
 * @param {Array<{title: string, bullets: string[]}>} slides 幻灯片
 * @returns {string} 纯文本
 */
export function serializeSlides(slides) {
  return (slides || [])
    .map((slide) => [slide.title || '', ...(slide.bullets || [])].join('\n'))
    .join(`\n${PAGE_SEPARATOR}\n`)
}

/**
 * 列序号 → Excel 列名（0 → A、25 → Z、26 → AA）。
 * @param {number} index 从 0 开始的列序号
 * @returns {string} 列名
 */
export function columnName(index) {
  let value = Number(index) + 1
  let name = ''
  while (value > 0) {
    const remainder = (value - 1) % 26
    name = String.fromCharCode(65 + remainder) + name
    value = Math.floor((value - 1) / 26)
  }
  return name
}
