<script setup>
/**
 * D3 备忘录 / M3 + R2 标签体系。
 *
 * 三条硬约束（PRD AC-05 / 迁移文档 §10 风险 5）：
 * 1. **时间与体积一律用后端 `*_text` / `meta_line`**，前端不算相对时间（演示时钟锚定 2026-10-18）；
 * 2. 保存走 `PUT /api/notes/{id}`，响应里已带 `html` + `meta_line` + `word_count`，
 *    **拿返回值直接更新右侧**，不再发第二次请求；
 * 3. 编辑区是 `contenteditable` 的**渲染结果**，保存前用 `htmlToMarkdown()` 还原 Markdown，
 *    这样"写得进"与"能渲染 H1 / 待办 / 代码块"同时成立（与 SSR 版行为一致）。
 *
 * 标签口径（R2，`docs/13-UI-FIXES-DESIGN.md` §5 / 风险 5）：
 * - chips 的数字**只来自** `GET /api/notes` 的 `counts`（`all` / `untagged` / `tags[]`），
 *   前端一个数都不算——"chip 数字 = 点进去的条数"是这条铁律的自证方式；
 * - chips 顺序固定为 `全部 → 其他（>0 才出现）→ 各标签按 count 降序`；
 *   旧常量 `TAG_CHIPS_FALLBACK`（`utils/brand.js`）保留但**不再使用**；
 * - `counts_by_tag` 是**冻结字段**（笔记本计数），继续原样保留，别拿它喂 chips。
 *
 * 移动端复用 `app.css` 的 `.notes-shell--detail` 机制：列表与编辑器互斥显示，不另写一套布局。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Chip from '@/components/Chip.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import NoteCreateModal from '@/components/NoteCreateModal.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import TagManagerModal from '@/components/TagManagerModal.vue'
import * as notesApi from '@/api/notes'
import { htmlToMarkdown } from '@/utils/markdown'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const SAVE_DEBOUNCE_MS = 1000
const SEARCH_DEBOUNCE_MS = 300
/** 后端 `per_page` 的冻结值（`app/services/note.py` 默认 30），前端只用来判"这批是否满页"。 */
const PAGE_SIZE = 30

/** 「其他」是派生视图（没有标签），不是 `tag` 表里的行，所以单独一个名字。 */
const UNTAGGED_LABEL = '其他'
/** 「全部」= 清掉所有筛选。 */
const ALL_LABEL = '全部'

const route = useRoute()
const router = useRouter()
const toast = useToastStore()
const ui = useUiStore()

const items = ref([])
/** `GET /api/notes` 的 `counts`：`{all, untagged, tags[{name,count}], notebooks[]}`。 */
const summary = ref({})
/** `GET /api/tags` 的 `items`：带 `id` 且含 `count = 0` 的新标签（两个弹窗用）。 */
const tagList = ref([])
const active = ref(null)
const metaLine = ref('')
const loading = ref(true)
const saving = ref(false)
const dirty = ref(false)
const statusText = ref('已同步')
const statusTone = ref('')

const keyword = ref('')
const tagValue = ref('')
const untaggedValue = ref(false)

/** 当前已加载到第几页（`per_page` 由后端冻结在 30，前端不传）。 */
const page = ref(1)
/** 「加载更多」请求进行中。 */
const loadingMore = ref(false)
/** 服务端还有没有下一页——以"上一批是否满 30 条"为准（搜索时 `counts` 不反映 `q`，只能靠这个）。 */
const hasMore = ref(false)

const tagManagerOpen = ref(false)
const noteCreateOpen = ref(false)

const titleNode = ref(null)
const bodyNode = ref(null)

let saveTimer = 0
/** 保存请求序号：并发保存时只认最后一次响应，避免旧响应覆盖新内容。 */
let saveSeq = 0
let searchTimer = 0

/* ---------- 正文撤销 / 重做 ----------
 * 回车把待办拆成段落这类"结构操作"不会进入浏览器自带的撤销栈，
 * 所以自己按整段 HTML 快照维护一份历史；每次输入都入栈，
 * 保证一次撤销只回退一个动作/一小段输入，而不是整块跳变。 */
const HISTORY_LIMIT = 300
let historyStack = []
let historyIndex = -1

/** 节点在 root 下的子节点下标路径（用于还原光标）。 */
function nodePath(root, node) {
  const path = []
  let current = node
  while (current && current !== root) {
    if (!current.parentNode) return null
    path.unshift(Array.prototype.indexOf.call(current.parentNode.childNodes, current))
    current = current.parentNode
  }
  return current === root ? path : null
}

/** 按下标路径找回节点。 */
function resolvePath(root, path) {
  let node = root
  for (const index of path) {
    node = node.childNodes[index]
    if (!node) return null
  }
  return node
}

/** 记录当前选区（相对正文根节点）。 */
function saveSelection(root) {
  const selection = window.getSelection()
  if (!selection || !selection.rangeCount) return null
  const range = selection.getRangeAt(0)
  if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return null
  const startPath = nodePath(root, range.startContainer)
  const endPath = nodePath(root, range.endContainer)
  if (!startPath || !endPath) return null
  return {
    start: { path: startPath, offset: range.startOffset },
    end: { path: endPath, offset: range.endOffset },
  }
}

/** 还原选区。 */
function restoreSelection(root, saved) {
  if (!saved) return
  const start = resolvePath(root, saved.start.path)
  const end = resolvePath(root, saved.end.path)
  if (!start || !end) return
  root.focus()
  const clamp = (node, offset) =>
    Math.min(offset, node.nodeType === Node.TEXT_NODE ? node.length : node.childNodes.length)
  const range = document.createRange()
  try {
    range.setStart(start, clamp(start, saved.start.offset))
    range.setEnd(end, clamp(end, saved.end.offset))
  } catch {
    return
  }
  const selection = window.getSelection()
  selection.removeAllRanges()
  selection.addRange(range)
}

/** 当前正文快照。 */
function snapshotBody() {
  const body = bodyNode.value
  if (!body) return null
  return { html: body.innerHTML, selection: saveSelection(body) }
}

/** 把当前状态压入历史（相同 HTML 不重复压）。 */
function pushHistory(force = false) {
  const state = snapshotBody()
  if (!state) return
  if (!force && historyStack[historyIndex] && historyStack[historyIndex].html === state.html) return
  historyStack = historyStack.slice(0, historyIndex + 1)
  historyStack.push(state)
  if (historyStack.length > HISTORY_LIMIT) historyStack.shift()
  historyIndex = historyStack.length - 1
}

/** 换笔记 / 清空时重置历史。 */
function resetHistory() {
  historyStack = []
  historyIndex = -1
  pushHistory(true)
}

/** 应用一条历史快照。 */
function restoreHistory(state) {
  const body = bodyNode.value
  if (!body || !state) return
  body.innerHTML = state.html
  decorateTasks(body)
  restoreSelection(body, state.selection)
  dirty.value = true
  scheduleSave()
}

/** 撤销。 */
function undoBody() {
  if (!bodyNode.value) return
  pushHistory() // 把还在防抖里的输入先补进来
  if (historyIndex <= 0) return
  historyIndex -= 1
  restoreHistory(historyStack[historyIndex])
}

/** 重做。 */
function redoBody() {
  if (historyIndex >= historyStack.length - 1) return
  historyIndex += 1
  restoreHistory(historyStack[historyIndex])
}

/** 输入事件：保存 + 记录历史（每次输入单独入栈）。 */
function onBodyInput() {
  scheduleSave()
  pushHistory()
}

/**
 * 左侧筛选胶囊：全部 → 其他（`untagged > 0` 才出现）→ 标签按 count 降序。
 *
 * 数字全部来自后端 `counts`；`count = 0` 的标签**不上** chips（U8 裁决），
 * 它们只在标签管理器里可见可删。
 */
const chips = computed(() => {
  const list = [
    {
      name: ALL_LABEL,
      label: ALL_LABEL,
      count: Number(summary.value.all || 0),
      active: !tagValue.value && !untaggedValue.value,
    },
  ]
  const untagged = Number(summary.value.untagged || 0)
  if (untagged > 0) {
    list.push({
      name: UNTAGGED_LABEL,
      label: UNTAGGED_LABEL,
      count: untagged,
      active: untaggedValue.value,
    })
  }
  const tags = Array.isArray(summary.value.tags) ? summary.value.tags : []
  tags.forEach((tag) => {
    const count = Number(tag.count || 0)
    if (!count) return
    list.push({
      name: tag.name,
      label: tag.name,
      count,
      active: !untaggedValue.value && tag.name === tagValue.value,
    })
  })
  return list
})

/** 有 `?note=` 才算"在看详情"（移动端据此切换到编辑区）。 */
const detailMode = computed(() => Boolean(route.query.note))

/** 是否处在搜索结果里（`counts` 不反映 `q`，此时不能拿它算"还剩几条"）。 */
const searching = computed(() => Boolean(keyword.value.trim()))

/**
 * 当前筛选下的**总条数**，全部来自 `counts`（前端不自己数）。
 *
 * 搜索态下 `counts` 仍是全量口径，所以返回 `null` 表示"不知道总数"。
 * @returns {number|null} 总条数
 */
const totalCount = computed(() => {
  if (searching.value) return null
  if (untaggedValue.value) return Number(summary.value.untagged || 0)
  if (tagValue.value) {
    const hit = (summary.value.tags || []).find((tag) => tag.name === tagValue.value)
    return Number(hit ? hit.count : 0)
  }
  return Number(summary.value.all || 0)
})

/** 「还剩 N 条」里的 N（搜索态为 `null`，只显示"加载更多"）。 */
const remaining = computed(() => {
  if (totalCount.value === null) return null
  return Math.max(totalCount.value - items.value.length, 0)
})

/** 是否显示「加载更多」按钮。 */
const showMore = computed(() => {
  if (!hasMore.value || !items.value.length) return false
  return remaining.value === null ? true : remaining.value > 0
})

/** 已跨过一页且没有下一页时，给一句「已全部加载」（短列表不显示，免得噪音）。 */
const showAllLoaded = computed(() => !showMore.value && items.value.length > PAGE_SIZE)

const crumbs = computed(() => {
  const trail = [{ name: '备忘录', href: '/notes' }]
  if (untaggedValue.value) {
    trail.push({ name: UNTAGGED_LABEL, href: '/notes?untagged=1' })
  } else if (tagValue.value) {
    trail.push({ name: tagValue.value, href: `/notes?tag=${encodeURIComponent(tagValue.value)}` })
  }
  return trail
})

/** 当前笔记已带、但下拉里还没选中的标签（详情面板的"加标签"候选）。 */
const addableTags = computed(() => {
  const current = active.value && Array.isArray(active.value.tags) ? active.value.tags : []
  const lower = current.map((name) => String(name).toLowerCase())
  return tagList.value.filter((tag) => !lower.includes(String(tag.name).toLowerCase()))
})

/**
 * 更新保存状态文案。
 * @param {string} text 文案
 * @param {string} [tone] `error` 时变红
 */
function setStatus(text, tone = '') {
  statusText.value = text
  statusTone.value = tone
}

/**
 * 把一条笔记写进编辑器 DOM（不走 v-html，避免重渲染打断光标）。
 * @param {object} note 详情
 */
function applyNote(note) {
  if (titleNode.value) titleNode.value.textContent = note.title || '无标题笔记'
  if (bodyNode.value) {
    bodyNode.value.innerHTML = note.html || ''
    decorateTasks(bodyNode.value)
  }
  metaLine.value = note.meta_line || ''
  dirty.value = false
  resetHistory()
  setStatus('已同步')
}

/** 清空编辑器（无笔记时）。 */
function clearEditor() {
  active.value = null
  metaLine.value = ''
  if (titleNode.value) titleNode.value.textContent = ''
  if (bodyNode.value) bodyNode.value.innerHTML = ''
  dirty.value = false
  resetHistory()
  setStatus('')
}

/**
 * 取一页列表（不动编辑器，也不改 `items`）。
 * @param {number} target 页号（从 1 开始）
 * @returns {Promise<{batch: Array<object>, defaultId: number|null}>} 本页条目与服务端建议的默认 id
 */
async function fetchPage(target) {
  const data = await notesApi.listNotes({
    tag: untaggedValue.value ? undefined : tagValue.value || undefined,
    untagged: untaggedValue.value ? 1 : undefined,
    q: keyword.value || undefined,
    page: target,
  })
  summary.value = data.counts || {}
  return { batch: data.items || [], defaultId: data.active_default_id ?? null }
}

/**
 * 重置到第 1 页并刷新列表与计数（切标签 / 搜索 / 新建 / 删除 / 改标签后都走这里）。
 * @returns {Promise<number|null>} 服务端建议的默认笔记 id
 */
async function refreshList() {
  page.value = 1
  const { batch, defaultId } = await fetchPage(1)
  items.value = batch
  hasMore.value = batch.length >= PAGE_SIZE
  return defaultId
}

/**
 * 「加载更多」：取下一页并**追加**（首屏仍只 30 条，不做无限滚动——右侧详情要能正常滚）。
 */
async function loadMore() {
  if (loadingMore.value || !hasMore.value) return
  loadingMore.value = true
  try {
    const next = page.value + 1
    const { batch } = await fetchPage(next)
    page.value = next
    const seen = new Set(items.value.map((item) => item.id))
    // 按 id 去重：翻页期间若有人在另一处新建/删除，offset 会错位导致重复条目
    items.value = [...items.value, ...batch.filter((item) => !seen.has(item.id))]
    hasMore.value = batch.length >= PAGE_SIZE
  } catch (error) {
    toast.error(error)
  } finally {
    loadingMore.value = false
  }
}

/** 重拉标签候选（含 `count = 0` 的），两个弹窗与详情面板共用。 */
async function reloadTagList() {
  try {
    const data = await notesApi.listTags()
    tagList.value = data.items || []
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 打开一篇笔记。
 * @param {number} id 笔记 id
 */
async function openNote(id) {
  const noteId = Number(id)
  if (!noteId) return
  const detail = await notesApi.noteDetail(noteId)
  active.value = detail
  await nextTick()
  applyNote(detail)
  // 新建后把焦点放到标题（与 SSR 版一致）
  if (detail.title === '无标题笔记' && titleNode.value) {
    titleNode.value.focus()
    const range = document.createRange()
    range.selectNodeContents(titleNode.value)
    const selection = window.getSelection()
    if (selection) {
      selection.removeAllRanges()
      selection.addRange(range)
    }
  }
}

/**
 * 按 URL 同步列表与当前笔记。
 */
async function syncFromRoute() {
  loading.value = true
  try {
    keyword.value = typeof route.query.q === 'string' ? route.query.q : ''
    tagValue.value = typeof route.query.tag === 'string' ? route.query.tag : ''
    untaggedValue.value = String(route.query.untagged || '') === '1'
    ui.setCrumbs(crumbs.value)

    const fallbackId = await refreshList()
    const wanted = route.query.note ? Number(route.query.note) : fallbackId || (items.value[0] && items.value[0].id)
    if (wanted) {
      if (!active.value || active.value.id !== wanted) await openNote(wanted)
    } else {
      clearEditor()
    }
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 保存当前笔记。
 * @param {boolean} [immediate] `Ctrl/Cmd+S` 时为 true（不等防抖）
 */
async function save(immediate = false) {
  window.clearTimeout(saveTimer)
  saveTimer = 0
  if (!active.value) return
  const title = (titleNode.value ? titleNode.value.textContent : '').trim() || '无标题笔记'
  const markdown = htmlToMarkdown(bodyNode.value)

  saving.value = true
  setStatus('保存中…')
  const seq = ++saveSeq
  try {
    const data = await notesApi.saveNote(active.value.id, { title, content_md: markdown })
    // 期间又发起了更新的保存：这份响应已过期，直接丢弃
    if (seq !== saveSeq) return
    // 用响应直接更新右侧（不再请求详情）
    active.value.title = data.title
    active.value.word_count = data.word_count
    active.value.html = data.html
    metaLine.value = data.meta_line || metaLine.value
    dirty.value = false
    setStatus('已保存 · 刚刚')
    // 左侧卡片即时反映新标题/摘要
    const card = items.value.find((item) => item.id === active.value.id)
    if (card) {
      card.title = data.title
      card.excerpt = data.excerpt
    }
  } catch (error) {
    setStatus('保存失败 · 稍后重试', 'error')
    toast.error(error)
  } finally {
    saving.value = false
    if (immediate && statusTone.value !== 'error') setStatus('已保存 · 刚刚')
  }
}

/** 输入 → 1 秒防抖。 */
function scheduleSave() {
  if (!active.value) return
  dirty.value = true
  setStatus('未保存…')
  window.clearTimeout(saveTimer)
  saveTimer = window.setTimeout(() => save(), SAVE_DEBOUNCE_MS)
}

/**
 * 失焦时立刻落盘一次。
 * 注意：不再用保存响应回填编辑区 —— 并发保存的旧 HTML 会把用户刚写的内容覆盖掉，
 * 表现就是点勾选框/工具栏时正文整块闪变。
 */
async function flushOnBlur() {
  if (!active.value) return
  if (saveTimer) await save()
}

/**
 * 待办勾选：切换删除线 + 立即写库。
 * @param {Event} event change 事件
 */
function onBodyChange(event) {
  const target = event.target
  if (!(target instanceof HTMLInputElement) || target.type !== 'checkbox') return
  pushHistory()
  const item = target.closest('li')
  if (item) item.classList.toggle('task--done', target.checked)
  dirty.value = true
  save(true)
  pushHistory()
}

/** 待办右侧的垃圾桶图标（与 Icon.vue 的 trash 同一套路径）。 */
const TASK_DEL_SVG =
  '<svg class="icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
  '<path d="M4 7h16"/><path d="M9 7V5h6v2"/><path d="M6 7l1 13h10l1-13"/>' +
  '<path d="M10 11v6M14 11v6"/></svg>'

/** 给每条待办补一个右侧删除按钮（渲染出来的 HTML 里没有，插入时统一补）。 */
function decorateTasks(root) {
  if (!root) return
  root.querySelectorAll('li.task').forEach((item) => {
    if (item.querySelector('.task__del')) return
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'task__del'
    button.tabIndex = -1
    button.setAttribute('aria-label', '删除这条待办')
    button.innerHTML = TASK_DEL_SVG
    item.appendChild(button)
  })
}

/** 造一个待办项（方框 + 文本），文本用 textContent 写入，避免把用户输入当 HTML。 */
function buildTaskItem(text) {
  const item = document.createElement('li')
  item.className = 'task'
  item.innerHTML =
    '<div class="task__label"><input class="task__input" type="checkbox" data-task-toggle>' +
    '<span class="task__text"></span></div>'
  item.querySelector('.task__text').textContent = text
  item.querySelector('.task__input').setAttribute('aria-label', text || '待办事项')
  decorateTasks(item)
  return item
}

/** 光标放进待办文本里；`selectAll` = 选中占位文字方便直接改写。 */
function focusTaskText(span, selectAll = false) {
  const body = bodyNode.value
  if (!body || !span) return
  body.focus()
  const range = document.createRange()
  if (selectAll) {
    range.selectNodeContents(span)
  } else {
    range.setStart(span, 0)
    range.collapse(true)
  }
  const selection = window.getSelection()
  selection.removeAllRanges()
  selection.addRange(range)
}

/** 工具栏「待办」：在光标处插入一条可勾选的待办。 */
function insertTask() {
  const body = bodyNode.value
  if (!body) return
  pushHistory()
  const selection = window.getSelection()
  const anchor = selection && selection.anchorNode
  const element = anchor ? (anchor.nodeType === Node.ELEMENT_NODE ? anchor : anchor.parentElement) : null
  const currentItem = element ? element.closest('li.task') : null

  let item
  if (currentItem) {
    // 已经在待办列表里：紧跟当前项再加一条
    item = buildTaskItem('待办事项')
    currentItem.after(item)
  } else {
    const list = document.createElement('ul')
    list.className = 'task-list'
    item = buildTaskItem('待办事项')
    list.appendChild(item)
    // 插在光标所在段落之后；没有光标就追加到正文末尾。
    // 注意 `contains` 对自身也返回 true：光标直接在编辑区 div 上时 `block` 就是 body，
    // 此时必须走 appendChild，否则列表会被插到编辑区外面（显示在卡片下方）。
    const block = element ? element.closest('p, div, h1, h2, h3, ul, ol, pre, blockquote') : null
    if (block && block !== body && body.contains(block)) block.after(list)
    else body.appendChild(list)
  }
  focusTaskText(item.querySelector('.task__text'), true)
  dirty.value = true
  scheduleSave()
  pushHistory()
}

/** 把光标放到待办文本的末尾。 */
function focusTaskTextAtEnd(span) {
  const body = bodyNode.value
  if (!body || !span) return
  body.focus()
  const range = document.createRange()
  range.selectNodeContents(span)
  range.collapse(false)
  const selection = window.getSelection()
  selection.removeAllRanges()
  selection.addRange(range)
}

/** 删掉一条待办；列表空了连列表一起删，默认把光标退回上一条。 */
function removeTaskItem(item, focusPrev = true) {
  pushHistory()
  const list = item.parentElement
  const prev = item.previousElementSibling
  item.remove()
  if (list && !list.querySelector('li')) list.remove()
  dirty.value = true
  scheduleSave()
  if (focusPrev) {
    const prevText = prev && prev.querySelector('.task__text')
    if (prevText) {
      focusTaskTextAtEnd(prevText)
    } else if (bodyNode.value) {
      bodyNode.value.focus()
    }
  }
  pushHistory()
}

/**
 * 在正文里点到别处时，顺手清掉其它空待办（点的那一条保留，方便继续操作）。
 * @param {MouseEvent} event click 事件
 */
function onBodyClick(event) {
  const body = bodyNode.value
  const target = event.target
  const removeButton = target instanceof Element ? target.closest('.task__del') : null
  if (removeButton) {
    const item = removeButton.closest('li.task')
    event.preventDefault()
    if (item) removeTaskItem(item)
    return
  }
  const keep = target instanceof Element ? target.closest('li.task') : null
  if (!body) return
  body.querySelectorAll('li.task').forEach((item) => {
    if (item === keep) return
    const text = item.querySelector('.task__text')
    if (!((text && text.textContent) || '').replace(/\u00a0/g, '').trim()) {
      removeTaskItem(item, false)
    }
  })
}

/**
 * 编辑区整体失焦时清掉所有空待办：空文本节点放不下光标，靠键盘删容易漏，
 * 失焦兜底最稳。焦点仍在编辑区内部（比如点方框）时不动。
 * @param {FocusEvent} event focusout 事件
 */
function onBodyFocusOut(event) {
  const next = event.relatedTarget
  const body = bodyNode.value
  if (!body) return
  if (next instanceof Node && body.contains(next)) return
  // 等本次点击处理完再删，避免和"点方框 / 加待办"互相打断
  window.setTimeout(() => {
    if (!body.isConnected) return
    body.querySelectorAll('li.task').forEach((item) => {
      const text = item.querySelector('.task__text')
      if (!((text && text.textContent) || '').replace(/\u00a0/g, '').trim()) {
        removeTaskItem(item, false)
      }
    })
  }, 0)
}

/** 新建一个普通段落；空段落放 `<br>`，否则空行没有高度、光标也落不进去。 */
function buildParagraph(text = '') {
  const paragraph = document.createElement('p')
  if (text) paragraph.textContent = text
  else paragraph.appendChild(document.createElement('br'))
  return paragraph
}

/** 把光标放到段落开头。 */
function caretInParagraph(paragraph, offset = 0) {
  const body = bodyNode.value
  if (!body) return
  body.focus()
  const textNode =
    paragraph.firstChild && paragraph.firstChild.nodeType === Node.TEXT_NODE ? paragraph.firstChild : null
  const range = document.createRange()
  if (textNode) range.setStart(textNode, Math.min(offset, textNode.textContent.length))
  else range.setStart(paragraph, 0)
  range.collapse(true)
  const selection = window.getSelection()
  selection.removeAllRanges()
  selection.addRange(range)
}

/**
 * 光标在待办文本里按回车：不新增待办，而是拆出一个普通段落。
 *
 * - 光标在最前面：段落插在该条待办**之前**，待办原样保留；
 * - 光标在最后面：段落插在该条待办**之后**；
 * - 光标在中间：前半段留在待办里，后半段放进新段落；
 * - 空待办：删掉空方框，原位置换成空段落。
 *
 * 待办列表会按需拆成前后两段，保证顺序和结构不变。
 * @param {KeyboardEvent} event 键盘事件
 * @returns {boolean} 是否已处理（处理过就不再走浏览器默认行为）
 */
function handleTaskEnter(event) {
  const selection = window.getSelection()
  if (!selection || !selection.rangeCount) return false
  const range = selection.getRangeAt(0)
  const anchor = range.startContainer
  const element = anchor.nodeType === Node.ELEMENT_NODE ? anchor : anchor.parentElement
  const item = element ? element.closest('li.task') : null
  let textSpan = element ? element.closest('.task__text') : null
  if (!textSpan && item) textSpan = item.querySelector('.task__text')
  const list = item ? item.parentElement : null
  if (!item || !textSpan || !list) return false

  event.preventDefault()
  pushHistory() // 操作前状态

  const full = textSpan.textContent || ''
  let before = ''
  if (textSpan.contains(range.startContainer)) {
    const beforeRange = range.cloneRange()
    beforeRange.selectNodeContents(textSpan)
    beforeRange.setEnd(range.startContainer, range.startOffset)
    before = beforeRange.toString()
  }
  const after = full.slice(before.length)

  // 当前条目之后的所有兄弟条目（拆列表时原样搬走）
  const following = []
  let sibling = item.nextElementSibling
  while (sibling) {
    following.push(sibling)
    sibling = sibling.nextElementSibling
  }

  const moveFollowingAfter = (paragraph) => {
    if (!following.length) return
    const newList = list.cloneNode(false)
    following.forEach((node) => newList.appendChild(node))
    paragraph.after(newList)
  }

  let paragraph = null

  if (!full) {
    // 空待办：原地换成空段落
    paragraph = buildParagraph()
    list.after(paragraph)
    item.remove()
    if (!list.querySelector('li')) list.remove()
    moveFollowingAfter(paragraph)
  } else if (!before) {
    // 光标在最前：段落插在这一条之前，待办保留
    paragraph = buildParagraph()
    const newList = list.cloneNode(false)
    newList.appendChild(item)
    following.forEach((node) => newList.appendChild(node))
    list.after(newList)
    newList.before(paragraph)
    if (!list.querySelector('li')) list.remove()
  } else if (!after) {
    // 光标在最后：段落插在这一条之后
    paragraph = buildParagraph()
    list.after(paragraph)
    moveFollowingAfter(paragraph)
  } else {
    // 光标在中间：拆成"前半段待办 + 后半段正文"
    paragraph = buildParagraph(after)
    textSpan.textContent = before
    list.after(paragraph)
    moveFollowingAfter(paragraph)
  }

  caretInParagraph(paragraph, 0)
  dirty.value = true
  pushHistory() // 操作后状态
  scheduleSave()
  return true
}

/**
 * 正文键盘操作：
 * - Ctrl/Cmd+Z、Ctrl+Shift+Z / Ctrl+Y：走自建历史，结构操作也能撤销；
 * - 回车：待办里不新增待办，而是拆出一个普通段落；
 * - 退格/删除：空待办直接删掉（方框聚焦或光标在空文本里都可）。
 * @param {KeyboardEvent} event 键盘事件
 */
function onBodyKeydown(event) {
  const mod = event.metaKey || event.ctrlKey
  if (mod && !event.altKey && (event.key === 'z' || event.key === 'Z')) {
    event.preventDefault()
    if (event.shiftKey) redoBody()
    else undoBody()
    return
  }
  if (mod && !event.altKey && (event.key === 'y' || event.key === 'Y')) {
    event.preventDefault()
    redoBody()
    return
  }

  const selection = window.getSelection()
  const anchor = selection && selection.anchorNode
  const element = anchor ? (anchor.nodeType === Node.ELEMENT_NODE ? anchor : anchor.parentElement) : null

  if (event.key === 'Backspace' || event.key === 'Delete') {
    // 复选框在 contenteditable 里聚焦时，Chrome 会把键盘事件的 target 重定向到
    // 编辑区宿主，selection 还停在上一次光标处；所以先看 activeElement。
    const active = document.activeElement
    const activeItem =
      active instanceof HTMLInputElement && active.type === 'checkbox'
        ? active.closest('li.task')
        : null
    let item = activeItem
    if (!item) {
      item = element ? element.closest('li.task') : null
    }
    if (!item) return
    const text = item.querySelector('.task__text')
    const content = ((text && text.textContent) || '').replace(/\u00a0/g, '').trim()
    if (!content) {
      event.preventDefault()
      removeTaskItem(item)
    }
    return
  }

  // 回车：待办里拆段落；普通段落交给浏览器默认行为
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    handleTaskEnter(event)
  }
}

/**
 * 切换筛选（`全部` 清空 / `其他` 走 `?untagged=1` / 其余走 `?tag=`）。
 * @param {string} name 胶囊名
 */
async function selectTag(name) {
  keyword.value = ''
  const query = {}
  if (name !== ALL_LABEL && name !== UNTAGGED_LABEL) query.tag = name
  if (name === UNTAGGED_LABEL) query.untagged = '1'
  await router.replace({ name: 'notes', query })
}

/** 搜索防抖 300ms。 */
function onSearchInput() {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(async () => {
    const value = keyword.value.trim()
    const query = { ...route.query }
    if (value) query.q = value
    else delete query.q
    delete query.note
    await router.replace({ name: 'notes', query })
  }, SEARCH_DEBOUNCE_MS)
}

/**
 * 打开某篇笔记（写进 URL，用 replace 避免后退键爆炸）。
 * @param {number} id 笔记 id
 */
async function selectNote(id) {
  if (active.value && dirty.value) await save()
  await router.replace({ name: 'notes', query: { ...route.query, note: String(id) } })
}

/**
 * 详情面板改标签：**全量替换**（`PUT {tags}`），响应里的 `tags` 直接回填。
 * @param {string[]} names 新的标签名列表（`[]` = 清空，该篇落到「其他」）
 * @param {string} [okMessage] 成功提示文案
 */
async function applyTags(names, okMessage = '标签已更新') {
  if (!active.value) return
  try {
    const data = await notesApi.saveNote(active.value.id, { tags: names })
    active.value.tags = data.tags || []
    metaLine.value = data.meta_line || metaLine.value
    const card = items.value.find((item) => item.id === active.value.id)
    if (card) card.tags = data.tags || []
    toast.success(okMessage)
    // 计数变了：chips 必须跟着变（否则"点进去的条数"与数字对不上）
    await refreshList()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 给当前笔记加一个标签。
 * @param {Event} event change 事件（`value` 是标签名）
 */
async function addTagToNote(event) {
  const select = event.target
  const name = select && select.value ? String(select.value) : ''
  if (select) select.value = ''
  if (!name || !active.value) return
  const current = Array.isArray(active.value.tags) ? active.value.tags : []
  await applyTags([...current, name], `已加上「${name}」`)
}

/**
 * 从当前笔记摘掉一个标签。
 * @param {string} name 标签名
 */
async function removeTagFromNote(name) {
  if (!active.value) return
  const current = Array.isArray(active.value.tags) ? active.value.tags : []
  await applyTags(
    current.filter((item) => String(item).toLowerCase() !== String(name).toLowerCase()),
    `已摘掉「${name}」`,
  )
}

/** 弹窗里新建/改名/删除标签后：标签候选 + 列表计数 + 当前笔记的标签名一起对齐。 */
async function onTagsChanged() {
  await reloadTagList()
  await refreshList()
  if (!active.value) return
  try {
    const detail = await notesApi.noteDetail(active.value.id)
    active.value.tags = detail.tags || []
    metaLine.value = detail.meta_line || metaLine.value
  } catch (error) {
    // 当前笔记可能被筛掉了（例如正筛着刚被删的标签）：那就把编辑器清掉
    clearEditor()
  }
}

/** 打开「新建笔记」弹窗。 */
async function openCreate() {
  if (active.value && dirty.value) await save()
  await reloadTagList()
  noteCreateOpen.value = true
}

/**
 * 新建成功：跳到那篇（`emit('created')` 已经带了 id）。
 * @param {{id: number}} created 新建结果
 */
async function onNoteCreated(created) {
  const noteQuery = { note: String(created.id) }
  // 新笔记可能不在当前筛选里（例如正筛着「会议」）：连搜索一起清掉，确保列表里能看到它
  if (tagValue.value || untaggedValue.value || keyword.value) {
    keyword.value = ''
    await router.replace({ name: 'notes', query: noteQuery })
    return
  }
  await router.replace({ name: 'notes', query: { ...route.query, ...noteQuery } })
}

/** 删除当前笔记。 */
async function deleteNote() {
  if (!active.value) return
  const target = active.value
  const accepted = await ui.ask({
    title: `删除「${target.title}」？`,
    desc: '删除后可联系管理员从数据库恢复；其他笔记不受影响。',
    okLabel: '删除笔记',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    // 记下删掉的位置：之后落到"同位置的下一项"，其次上一项
    const idx = items.value.findIndex((item) => item.id === target.id)
    await notesApi.deleteNote(target.id)
    // 本地先摘掉：列表立刻少一条（不依赖 watch——replace 被判重复导航时它压根不触发）
    items.value = items.value.filter((item) => item.id !== target.id)
    const neighbour = items.value[idx] || items.value[idx - 1] || null
    // 重拉计数：chips 上的数字必须立刻跟着变
    const defaultId = await refreshList()
    // 邻居没了（例如列表被筛选过）就退回服务端建议的默认项，与初次加载一致
    const nextId = neighbour ? neighbour.id : defaultId || (items.value[0] && items.value[0].id) || null
    const query = { ...route.query }
    if (nextId) {
      query.note = String(nextId)
      await openNote(nextId)
    } else {
      // 没有笔记了：URL 里不能留 `note=undefined`
      delete query.note
      clearEditor()
    }
    await router.replace({ name: 'notes', query })
    toast.success('已删除笔记')
  } catch (error) {
    toast.error(error)
  }
}

/** 移动端「返回列表」。 */
async function backToList() {
  if (dirty.value) await save()
  const query = { ...route.query }
  delete query.note
  await router.replace({ name: 'notes', query })
}

/**
 * `Ctrl/Cmd + S` 立即保存。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  const isS = event.key === 's' || event.key === 'S'
  if (!isS || !(event.metaKey || event.ctrlKey)) return
  event.preventDefault()
  save(true)
}

watch(
  () => route.fullPath,
  () => {
    syncFromRoute()
  },
)

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  reloadTagList()
  syncFromRoute()
})

onBeforeUnmount(() => {
  window.clearTimeout(saveTimer)
  window.clearTimeout(searchTimer)
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="notes-shell" :class="{ 'notes-shell--detail': detailMode }">
    <aside class="notes-list" aria-label="笔记列表">
      <form class="notes-search" @submit.prevent="onSearchInput">
        <input
          v-model="keyword"
          class="input notes-search__input"
          type="search"
          placeholder="搜索笔记"
          aria-label="搜索笔记"
          @input="onSearchInput"
        />
      </form>

      <div class="notes-tagbar">
        <div class="notes-chips" role="tablist" aria-label="按标签筛选">
          <Chip
            v-for="chip in chips"
            :key="chip.name"
            :label="chip.label"
            :count="chip.count"
            :active="chip.active"
            @click="selectTag(chip.name)"
          />
        </div>
        <button
          type="button"
          class="btn btn--ghost btn--sm notes-tagbar__manage"
          aria-label="管理标签"
          @click="tagManagerOpen = true"
        >
          <Icon name="plus" :size="14" />标签
        </button>
      </div>

      <div class="notes-items">
        <SkeletonBlock v-if="loading" :rows="3" />
        <template v-else>
          <button
            v-for="item in items"
            :key="item.id"
            type="button"
            class="note-card"
            :class="{ 'note-card--active': active && active.id === item.id }"
            @click="selectNote(item.id)"
          >
            <span class="note-card__title truncate">{{ item.title }}</span>
            <span class="note-card__excerpt truncate-2">{{ item.excerpt || '（还没有正文）' }}</span>
            <span class="note-card__meta mono">
              {{ item.time_text }}<template v-if="item.tags && item.tags.length"> · #{{ item.tags[0] }}</template>
            </span>
          </button>

          <template v-if="!items.length">
            <EmptyState
              v-if="keyword"
              :title="`没有匹配「${keyword}」的笔记`"
              hint="换个关键词试试"
              icon="search"
            />
            <EmptyState v-else title="这个标签下还没有笔记" hint="新建一条，从一句话开始" icon="doc" />
          </template>

          <!-- 翻页：首屏 30 条，点一次追加一页；「还剩 N 条」的 N 来自 counts，前端不算 -->
          <div v-if="showMore || showAllLoaded" class="notes-items__foot">
            <button
              v-if="showMore"
              type="button"
              class="btn btn--ghost btn--sm notes-items__more"
              :disabled="loadingMore"
              @click="loadMore"
            >
              {{ loadingMore ? '加载中…' : remaining === null ? '加载更多' : `加载更多（还剩 ${remaining} 条）` }}
            </button>
            <span v-else class="notes-items__done mono">已全部加载</span>
          </div>
        </template>
      </div>

      <div class="notes-list__foot">
        <button type="button" class="btn btn--primary btn--block" @click="openCreate">
          <Icon name="plus" :size="16" />新建笔记
        </button>
      </div>
    </aside>

    <section class="note-editor" aria-label="笔记编辑器">
      <header class="note-editor__head">
        <button
          type="button"
          class="btn btn--quiet btn--icon note-back"
          aria-label="返回列表"
          @click="backToList"
        >
          <Icon name="chevron-left" :size="18" />
        </button>
        <p class="note-meta mono">{{ metaLine }}</p>
        <div class="note-editor__actions">
          <span class="note-status mono" :data-tone="statusTone || null">{{ statusText }}</span>
          <button
            v-if="active"
            type="button"
            class="btn btn--ghost btn--sm"
            title="插入一条可勾选的待办"
            @click="insertTask"
          >
            <Icon name="check" :size="14" />待办
          </button>
          <button type="button" class="btn btn--primary btn--sm note-create" @click="openCreate">
            <Icon name="plus" :size="14" />新建笔记
          </button>
          <button
            v-if="active"
            type="button"
            class="btn btn--quiet btn--icon"
            aria-label="删除笔记"
            @click="deleteNote"
          >
            <Icon name="trash" :size="16" />
          </button>
        </div>
      </header>

      <article v-if="active" class="note-doc">
        <h1
          ref="titleNode"
          class="note-title"
          contenteditable="true"
          spellcheck="false"
          @input="scheduleSave"
          @blur="flushOnBlur"
        ></h1>

        <!-- 详情面板的标签编辑器：增删即 PUT {tags}（全量替换） -->
        <div class="note-tags" aria-label="这篇笔记的标签">
          <span
            v-for="name in active.tags || []"
            :key="name"
            class="chip chip--active note-tags__chip"
          >
            {{ name }}
            <button
              type="button"
              class="note-tags__remove"
              :aria-label="`摘掉「${name}」`"
              @click="removeTagFromNote(name)"
            >
              <Icon name="x" :size="12" />
            </button>
          </span>
          <select
            v-if="addableTags.length"
            class="select note-tags__add"
            aria-label="给这篇笔记加标签"
            @change="addTagToNote"
          >
            <option value="">＋ 加标签</option>
            <option v-for="tag in addableTags" :key="tag.id" :value="tag.name">{{ tag.name }}</option>
          </select>
          <span v-else-if="!(active.tags || []).length" class="note-tags__empty">
            还没有标签，这条笔记在「其他」里
          </span>
        </div>

        <div
          ref="bodyNode"
          class="note-body"
          contenteditable="true"
          spellcheck="false"
          @input="onBodyInput"
          @change="onBodyChange"
          @click="onBodyClick"
          @keydown="onBodyKeydown"
          @focusout="onBodyFocusOut"
          @blur="flushOnBlur"
        ></div>
      </article>
      <div v-else class="note-doc">
        <EmptyState title="还没有笔记" hint="点击「新建笔记」写下第一条" icon="doc" />
      </div>
    </section>

    <NoteCreateModal
      :open="noteCreateOpen"
      :tags="tagList"
      @close="noteCreateOpen = false"
      @created="onNoteCreated"
      @tags-changed="reloadTagList"
    />
    <TagManagerModal
      :open="tagManagerOpen"
      :tags="tagList"
      @close="tagManagerOpen = false"
      @changed="onTagsChanged"
    />
  </div>
</template>

<style scoped>
/* 胶囊行 + 「＋ 标签」按钮：按钮固定在外面，避免被 `.notes-chips` 的横向滚动带走 */
.notes-tagbar {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2, 8px);
}

/*
 * 标签从 4 个固定值变成"N 个真实标签"后，单行横向滚动在 390/360 下会把胶囊
 * 顶出视口右边界（`tests/test_responsive_cdp.py` 的 offenders 会抓到 `button.chip`）。
 * 改成本行内换行：宽度只取决于容器，永不越界；桌面端也一样（标签多了本来就要换行）。
 */
.notes-tagbar .notes-chips {
  flex: 1 1 auto;
  min-width: 0;
  flex-wrap: wrap;
  overflow-x: visible;
}

.notes-tagbar__manage {
  flex: 0 0 auto;
}

/* 详情面板里的标签行 */
.note-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: var(--space-3, 12px);
}

.note-tags__chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 var(--space-2, 8px);
  font-size: var(--text-xs, 11px);
}

.note-tags__remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  padding: 0;
  border: 0;
  border-radius: var(--radius-pill, 100px);
  background: transparent;
  color: inherit;
  cursor: pointer;
  opacity: 0.7;
}

.note-tags__remove:hover {
  opacity: 1;
}

.note-tags__add {
  height: 26px;
  padding: 0 var(--space-2, 8px);
  font-size: var(--text-xs, 11px);
  color: var(--color-text-muted);
  border: 1px dashed var(--color-border-strong);
  border-radius: var(--radius-pill, 100px);
  background: var(--color-surface);
}

.note-tags__empty {
  font-size: var(--text-xs, 11px);
  color: var(--color-text-faint);
}

/* 列表底部翻页：跟着列表一起滚，不做 sticky（免得和「新建笔记」挤压） */
.notes-items__foot {
  display: flex;
  justify-content: center;
  padding: var(--space-2, 8px) 0 var(--space-1, 4px);
}

.notes-items__more {
  width: 100%;
}

.notes-items__done {
  font-size: var(--text-xs, 11px);
  color: var(--color-text-faint);
}
</style>
