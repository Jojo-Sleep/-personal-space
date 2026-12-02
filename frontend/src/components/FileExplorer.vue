<script setup>
/**
 * 统一文件树浏览器（云空间与共享空间共用一套）：左树 + 右预览 + 查看/编辑窗口。
 *
 * 为什么是树：用户要的是 VS Code 资源管理器的形态——文件夹可展开、文件是叶子，
 * 点文件在右边预览。原来的「列表 + 抽屉」每换一层目录都要重载整页，
 * 也没有"当前路径"以外的上下文。
 *
 * **右栏只负责"瞄一眼"**：真正的查看与编辑在 `FileViewer` 弹窗里（WPS 网页版形态），
 * 点动作条的「预览」进入。这样右栏可以保持窄、树能一直露着，
 * 而需要看清楚排版/放大图片/播放视频时又有足够大的窗口。
 *
 * **树是懒加载的**：种子库有 380 个节点，一次性拉平整棵树会让首屏多等一两秒，
 * 而且大部分目录用户根本不会展开。因此只在展开某个目录时才请求它的子节点，
 * 结果按 `parentId` 缓存在 `tree` 里，收起再展开不重复请求。
 *
 * 权限位取接口响应的 `masks`（空间级，各层一致），按钮置灰只是体验兜底，
 * 服务端仍会 403；`content.editable` 已合入「权限 ∧ 内容可用」，前端不再自己拼条件。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import ContextMenu from '@/components/ContextMenu.vue'
import FilePreview from '@/components/FilePreview.vue'
import FileViewer from '@/components/FileViewer.vue'
import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import NewDocModal from '@/components/NewDocModal.vue'
import ShareFileModal from '@/components/ShareFileModal.vue'
import * as driveApi from '@/api/drive'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const props = defineProps({
  /** `'user'` 个人云空间 / `'space'` 共享空间。 */
  ownerType: { type: String, default: 'user' },
  /** 共享空间 id（user 模式忽略）。 */
  ownerId: { type: Number, default: null },
  /** 树根名字（个人空间是「云空间」，共享空间是空间名）。 */
  rootLabel: { type: String, default: '文件' },
  /** 深链 `?folder=`：挂载后展开到该目录。 */
  initialFolderId: { type: Number, default: null },
  /** 深链 `?panel=`：挂载后直接预览该文件（云空间首页「最近文件」用）。 */
  initialFileId: { type: Number, default: null },
})

const emit = defineEmits(['changed'])

const toast = useToastStore()
const ui = useUiStore()

/** 根节点在 `tree` 里的固定键（不能用 null 当对象键）。 */
const ROOT_KEY = 'root'

/**
 * 目录缓存：`{ [parentKey]: {items, loaded, loading} }`。
 * 用 `reactive` 而不是 `ref`，这样新增目录键（展开时）也能触发视图更新。
 */
const tree = reactive({})
/** 展开状态：只放"目录键"，根默认展开。 */
const expanded = reactive(new Set([ROOT_KEY]))

/** 权限位：先乐观置 true，取到接口结果后再按真实值收敛（避免首屏闪一闪的禁用态）。 */
const masks = ref({ can_upload: true, can_edit: true, can_delete: true })

const loadingRoot = ref(true)
const busy = ref(false)
const creating = ref(false)
const filter = ref('')

/** 当前选中的文件行（目录不会进预览）。 */
const selected = ref(null)
const detail = ref(null)
const content = ref(null)
const previewLoading = ref(false)
const previewError = ref('')
/** 图片/音视频取不到真实内容时置真，退回"提示 + 下载"面板。 */
const mediaBroken = ref(false)

/** 查看/编辑窗口。 */
const viewerOpen = ref(false)
const viewerFile = ref(null)
/** 这次打开窗口是否直接进编辑态（右栏「在线编辑」按钮的一次性意图）。 */
const viewerStartEdit = ref(false)
/** 右栏是否显示「在线编辑」：文件可编辑 + 当前上下文有编辑权限。 */
const canStartEdit = computed(
  () => Boolean(content.value?.editable) && Boolean(masks.value.can_edit) && !selected.value?.is_dir,
)

/**
 * 应用内剪贴板。
 *
 * 浏览器不允许网页写系统剪贴板里的"文件"，所以复制/粘贴只能在**应用内**闭环：
 * 记录节点 id，粘贴时调 `POST /api/files/{id}/copy` 生成副本。
 * 这样跨标签页不生效，但资源管理器最常用的"同一窗口里复制一份"能用。
 */
const clipboard = ref(null)

/** 右键菜单：`row` 为 null 表示点在空白处（菜单作用于根/当前落点）。 */
const menu = ref({ open: false, x: 0, y: 0, row: null })

const newDocOpen = ref(false)
/** 单文件「分享后可一起编辑」弹窗。 */
const shareFileOpen = ref(false)
const uploadInput = ref(null)
const renameModal = ref({ open: false, name: '', saving: false })

/**
 * 目录 id → `tree` 键。
 * @param {number|null} id 目录 id（null = 根）
 * @returns {string} 缓存键
 */
function keyOf(id) {
  return id === null || id === undefined ? ROOT_KEY : String(id)
}

/**
 * 列表接口的公共参数。
 *
 * 空间模式必须带 `space`：后端靠它把 `owner_type` 解析成共享空间，
 * 漏了就会按个人空间查，返回一片空目录（不是报错，排查起来很费时间）。
 *
 * @param {object} [extra] 追加参数
 * @returns {object} 查询参数
 */
function baseParams(extra = {}) {
  return {
    owner_type: props.ownerType,
    space: props.ownerType === 'space' ? props.ownerId ?? undefined : undefined,
    view: 'list',
    sort: 'name',
    ...extra,
  }
}

/** 写操作归属 id（个人空间固定 null）。 */
function ownerIdPayload() {
  return props.ownerType === 'space' ? props.ownerId : null
}

/**
 * 载入某个目录的子节点（已加载过也允许重载，用于刷新）。
 * @param {number|null} parentId 目录 id（null = 根）
 * @returns {Promise<object|null>} 接口返回的原始数据
 */
async function loadDir(parentId) {
  const key = keyOf(parentId)
  if (!tree[key]) tree[key] = { items: [], loaded: false, loading: true }
  tree[key].loading = true
  try {
    const data = await driveApi.listFiles(baseParams({ folder: parentId ?? undefined }))
    tree[key].items = data.items || []
    tree[key].loaded = true
    if (data.masks) masks.value = data.masks
    return data
  } catch (error) {
    tree[key].loaded = false
    toast.error(error)
    return null
  } finally {
    tree[key].loading = false
    loadingRoot.value = false
  }
}

/**
 * 展开 / 收起一个目录；首次展开才请求子节点。
 * @param {object} row 目录行
 */
async function toggleDir(row) {
  const key = keyOf(row.id)
  if (expanded.has(key)) {
    expanded.delete(key)
    return
  }
  expanded.add(key)
  if (!tree[key] || !tree[key].loaded) await loadDir(row.id)
}

/**
 * 可见行（DFS）：只钻进 `expanded` 里的目录。
 * @returns {Array<object>} 带 `depth` / `parentId` / `parentName` 的行
 */
function visibleRows() {
  const out = []
  const visit = (parentId, depth, parentName) => {
    const entry = tree[keyOf(parentId)]
    if (!entry) return
    for (const item of entry.items || []) {
      out.push({ ...item, depth, parentId: parentId ?? null, parentName })
      if (item.is_dir && expanded.has(keyOf(item.id))) visit(item.id, depth + 1, item.name)
    }
  }
  visit(null, 0, props.rootLabel)
  return out
}

/**
 * 全部**已加载**节点（忽略展开状态），筛选框用。
 * @returns {Array<object>} 行列表
 */
function allLoadedRows() {
  const out = []
  const visit = (parentId, depth, parentName) => {
    const entry = tree[keyOf(parentId)]
    if (!entry) return
    for (const item of entry.items || []) {
      out.push({ ...item, depth, parentId: parentId ?? null, parentName })
      if (item.is_dir) visit(item.id, depth + 1, item.name)
    }
  }
  visit(null, 0, props.rootLabel)
  return out
}

/**
 * 树要渲染的行。
 *
 * 有筛选词时：对**已加载**的节点做名字过滤，并保留命中项的祖先，
 * 否则缩进会失去上下文（一个 depth=4 的行孤零零地缩在右边）。
 * 这里刻意不做"全库搜索"——那需要后端搜索接口，也会让计数文案骗人。
 */
const rows = computed(() => {
  const keyword = filter.value.trim().toLowerCase()
  if (!keyword) return visibleRows()

  const all = allLoadedRows()
  const hits = all.filter((row) => (row.name || '').toLowerCase().includes(keyword))
  if (!hits.length) return []

  const byId = new Map(all.map((row) => [row.id, row]))
  const keep = new Set()
  hits.forEach((hit) => {
    keep.add(hit.id)
    let parentId = hit.parentId
    while (parentId !== null && parentId !== undefined) {
      keep.add(parentId)
      parentId = byId.get(parentId)?.parentId ?? null
    }
  })
  return all.filter((row) => keep.has(row.id))
})

/** 空态文案（区分"真空目录"与"筛选没命中"）。 */
const emptyText = computed(() => {
  if (filter.value.trim()) return '没有匹配的文件（筛选只覆盖已加载的目录）'
  return '这个目录还是空的'
})

/** 上传/新建的落点：选中目录 → 该目录；选中文件 → 它的父目录；什么都没选 → 根。 */
const targetDirId = computed(() => {
  if (!selected.value) return null
  return selected.value.is_dir ? selected.value.id : selected.value.parentId ?? null
})

/**
 * 落点目录名。
 *
 * 树形浏览器里没有「当前目录」这个视觉锚点，用户很容易以为"上传到我看的地方"，
 * 所以必须显式写一行 `→ 目录名`。
 */
const targetLabel = computed(() => {
  if (!selected.value) return props.rootLabel
  return selected.value.is_dir
    ? selected.value.name
    : selected.value.parentName || props.rootLabel
})

/** 扩展名 → 图标（Office 三类用专属图标，其余沿用接口给的 `icon`）。 */
const EXT_ICONS = {
  docx: 'word',
  doc: 'word',
  xlsx: 'excel',
  xls: 'excel',
  csv: 'excel',
  pptx: 'ppt',
  ppt: 'ppt',
}

/**
 * 行图标。
 * @param {object} item 节点
 * @returns {string} 图标名
 */
function iconOf(item) {
  if (item.is_dir) return 'folder'
  const name = item.name || ''
  const ext = name.includes('.') ? name.split('.').pop().toLowerCase() : ''
  return EXT_ICONS[ext] || item.icon || 'file'
}

/** 媒体类型（按 MIME 判定，图片/音视频走二进制流而不是文本接口）。 */
const mediaKind = computed(() => {
  const mime = (detail.value?.mime || '').toLowerCase()
  if (mime.startsWith('image/')) return 'image'
  if (mime.startsWith('video/')) return 'video'
  if (mime.startsWith('audio/')) return 'audio'
  return ''
})

/** 图片地址：取原始字节（缩略图只有 160px 高，放大后糊成一片）。 */
const imageUrl = computed(() => {
  if (mediaKind.value !== 'image' || !selected.value || mediaBroken.value) return ''
  return driveApi.rawUrl(selected.value.id)
})

/** 音视频地址。 */
const mediaUrl = computed(() => {
  if (!['video', 'audio'].includes(mediaKind.value) || !selected.value || mediaBroken.value) return ''
  return driveApi.rawUrl(selected.value.id)
})

/** 右栏渲染用类型：媒体按 MIME，其余按内容接口的 kind。 */
const previewKind = computed(() => mediaKind.value || content.value?.kind || 'unsupported')

/** 右栏提示文案（占位 / 损坏 / 不支持 / 媒体缺失）。 */
const previewHint = computed(() => {
  if (mediaBroken.value) return '该文件的真实内容缺失，可下载后用本地应用打开'
  if (previewError.value) return previewError.value
  return content.value?.hint || ''
})

/** 选中项是否值得开大窗（图片/视频要求放大，文档要求看排版）。 */
const canOpenViewer = computed(() => Boolean(selected.value && !selected.value.is_dir))

/**
 * 加载某个文件的预览（详情 + 内容）。
 *
 * 媒体类型只取详情：内容接口对图片/视频返回 `unsupported`，
 * 再请求一次纯属浪费（还会让右栏先闪一下"不支持在线编辑"）。
 *
 * @param {object} row 文件行
 * @param {object|null} [presetDetail] 已经取到的详情（深链场景省一次请求）
 */
async function loadPreview(row, presetDetail = null) {
  previewLoading.value = true
  previewError.value = ''
  mediaBroken.value = false
  content.value = null
  detail.value = presetDetail
  try {
    if (!presetDetail) detail.value = await driveApi.fileDetail(row.id)
    if (mediaKind.value) return // 媒体直接走 `/raw`，不要 content
    content.value = await driveApi.getContent(row.id)
  } catch (error) {
    previewError.value = error.message || '预览失败'
  } finally {
    previewLoading.value = false
  }
}

/**
 * 选中一个文件。
 * @param {object} row 文件行
 */
async function selectFile(row) {
  if (row.is_dir) return
  // 重复选中同一个文件（单击已选行、右键已选行）不再重新拉详情：
  // 否则 `loadPreview` 会先清空 detail，`mediaUrl` 短暂变空再赋值，
  // 正在播放的 `<video>` 被重新挂载，表现为"右键视频就从头刷新"。
  const same =
    selected.value?.id === row.id && !previewError.value && !mediaBroken.value
  selected.value = row
  viewerOpen.value = false
  if (same && (detail.value || content.value || previewLoading.value)) return
  await loadPreview(row)
}

/**
 * 单击行（**非文件名区域**）：只选中，不展开目录、不弹查看窗口。
 *
 * 这是资源管理器语义的核心（R5）：单击 = 选中，展开/打开由文件名按钮、
 * 双击或 Enter 承担。选中是上传/新建落点、重命名与删除的对象，所以
 * 任何单击都必须先落到选中上；而「想删掉一个已展开的目录」时点它不会先收起来。
 *
 * @param {object} row 行
 */
async function onRowClick(row) {
  if (!row.is_dir) {
    await selectFile(row)
    return
  }
  selected.value = row
  viewerOpen.value = false
  content.value = null
  detail.value = null
}

/**
 * 展开目录（幂等：已展开就只补数据，不翻转）。
 *
 * 双击必然先派发两次 `click`；若展开与收起都是 `toggle`，双击文件名会变成
 * 「展开 → 收起 → 再展开」，视觉上闪两下。幂等的「确保展开」让终态稳定，
 * 也省掉 180ms 双击判定（那会让单击变慢）。
 *
 * @param {object} row 目录行
 */
async function ensureExpanded(row) {
  const key = keyOf(row.id)
  expanded.add(key)
  if (!tree[key] || !tree[key].loaded) await loadDir(row.id)
}

/**
 * 打开一行：目录确保展开，文件选中 + 刷新右栏预览 + 打开查看窗口。
 *
 * 双击行任意处、以及点文件名（文件行）都走这里。
 *
 * @param {object} row 行
 */
async function onRowOpen(row) {
  if (row.is_dir) {
    selected.value = row
    viewerOpen.value = false
    content.value = null
    detail.value = null
    await ensureExpanded(row)
    return
  }
  await selectFile(row)
  openViewer()
}

/**
 * 点文件名（`.tree-row__name-btn`）：目录展开/收起，文件打开查看窗口。
 *
 * @param {object} row 行
 */
async function onRowNameClick(row) {
  if (row.is_dir) {
    selected.value = row
    viewerOpen.value = false
    content.value = null
    detail.value = null
    await toggleDir(row)
    return
  }
  await onRowOpen(row)
}

/**
 * 行内键盘：`Enter` = 打开，`空格` = 只选中。
 *
 * 两者都要 `preventDefault`：空格默认会滚动容器，回车在部分浏览器会触发
 * 外层表单/按钮的默认行为。行本身是 `tabindex="0"` 的 `role="treeitem"`，
 * 能 Tab 到、也能被读屏识别。
 *
 * @param {KeyboardEvent} event 键盘事件
 * @param {object} row 行
 */
async function onRowKeydown(event, row) {
  if (event.key === 'Enter') {
    event.preventDefault()
    await onRowOpen(row)
    return
  }
  if (event.key === ' ' || event.key === 'Spacebar') {
    event.preventDefault()
    await onRowClick(row)
  }
}

/**
 * 树区 `Esc`：清空选中、右栏回空态。
 *
 * 查看窗口/弹层开着时不接管——用户此刻按 Esc 是想关窗口，不该顺手清掉选中。
 */
function onEscape() {
  if (viewerOpen.value || newDocOpen.value || renameModal.value.open) return
  clearSelection()
}

/** 清空右栏（回到根落点）。 */
function clearSelection() {
  selected.value = null
  detail.value = null
  content.value = null
  previewError.value = ''
  mediaBroken.value = false
  viewerOpen.value = false
  viewerFile.value = null
  viewerStartEdit.value = false
}

/**
 * 左栏空白处单击 → 清空选中（落点回到根目录，才能在根上新建/上传）。
 *
 * 不能用 `.explorer__scroll` 的 `@click.self`：点树列表下方的空白时 target 可能是
 * 内层 hint、行容器的 padding 或滚动条轨道，`self` 不成立就完全没反应。
 * 所以挂在整个 `<aside>` 上，再用 `closest()` 排除"有自己意图"的子元素。
 *
 * @param {MouseEvent} event 点击事件
 */
function onTreeClick(event) {
  // 行、按钮、输入框、下拉都不动；只有真正的空白才清选中
  if (event.target.closest('.tree-row, button, a, input, select, textarea, .explorer__toolbar')) return
  clearSelection()
}

/**
 * 按 id 直接预览（深链 `?panel=`）：该文件可能不在已加载的树里，
 * 但预览只需要 id，所以用详情拼一行"虚拟行"即可。
 * @param {number} id 节点 id
 */
async function previewById(id) {
  try {
    const data = await driveApi.fileDetail(id)
    if (data.is_dir) return
    const row = {
      id: data.id,
      name: data.name,
      is_dir: false,
      size_text: data.size_text,
      icon: data.icon,
      depth: 0,
      parentId: null,
      parentName: props.rootLabel,
    }
    selected.value = row
    await loadPreview(row, data)
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 展开到某个目录（深链 `?folder=`）。
 *
 * 详情接口的面包屑里带着每层目录 id（`href` 形如 `/drive?folder=12`），
 * 所以一次请求就能拿到整条路径，再逐层装载——父行必须先出现，
 * 否则子行会浮在半空。
 *
 * @param {number} folderId 目标目录 id
 */
async function revealFolder(folderId) {
  try {
    const data = await driveApi.fileDetail(folderId)
    const ids = (data.breadcrumb || [])
      .map((crumb) => /[?&]folder=(\d+)/.exec(crumb.href || ''))
      .filter(Boolean)
      .map((match) => Number(match[1]))
    for (const id of ids) {
      expanded.add(keyOf(id))
      await loadDir(id)
    }
    selected.value = {
      id: data.id,
      name: data.name,
      is_dir: true,
      size_text: data.size_text,
      icon: 'folder',
      depth: 0,
      parentId: null,
      parentName: props.rootLabel,
    }
  } catch (error) {
    toast.error(error)
  }
}

/** 媒体取不到真实字节时退到提示面板（占位视频/图片不再显示破图）。 */
function onMediaError() {
  mediaBroken.value = true
}

/**
 * 打开查看/编辑窗口（把当前预览的快照交给窗口）。
 *
 * @param {boolean} [startEditing] 是否一打开就进编辑态（右栏「在线编辑」用）。
 *   注意模板里必须写成 `@click="openViewer()"`：`@click="openViewer"` 会把
 *   MouseEvent 当第一个实参传进来（事件对象为真值 → 误进编辑态）。
 */
function openViewer(startEditing = false) {
  if (!canOpenViewer.value) return
  viewerFile.value = {
    id: selected.value.id,
    name: selected.value.name,
    mime_label: detail.value?.mime_label || selected.value.mime_label || '',
    size_text: detail.value?.size_text || selected.value.size_text || '',
    kind: previewKind.value,
    text: content.value?.text || '',
    html: content.value?.html || '',
    hint: previewHint.value,
    truncated: Boolean(content.value?.truncated),
    editable: Boolean(content.value?.editable),
    imageUrl: imageUrl.value,
    mediaUrl: mediaUrl.value,
  }
  viewerStartEdit.value = startEditing === true
  viewerOpen.value = true
}

/** 关闭查看窗口（不清选中项，右栏预览继续留着）。 */
function closeViewer() {
  viewerOpen.value = false
  // 「在线编辑」只是一次性意图：关窗后必须复位，否则下次从「预览」进来又会直接进编辑态
  viewerStartEdit.value = false
}

/**
 * 窗口里保存成功：同步右栏内容与体积，并刷新父目录（体积列会变）。
 *
 * Word 保存的是富文本：`payload.html` 是新版 HTML，`payload.text` 是同一内容的
 * 纯文本视图（右栏字数、无富文本时的降级渲染都用它），两者一起同步。
 *
 * @param {{text?: string, html?: string, size_text: string}} payload 保存结果
 */
async function onViewerSaved(payload) {
  if (content.value) {
    content.value = {
      ...content.value,
      text: payload.text ?? content.value.text,
      html: payload.html ?? content.value.html,
      size_text: payload.size_text,
    }
  }
  if (viewerFile.value) {
    viewerFile.value = {
      ...viewerFile.value,
      text: payload.text ?? viewerFile.value.text,
      html: payload.html ?? viewerFile.value.html,
      size_text: payload.size_text,
    }
  }
  if (selected.value) {
    selected.value = { ...selected.value, size_text: payload.size_text }
  }
  if (detail.value) detail.value = { ...detail.value, size_text: payload.size_text }
  await loadDir(selected.value?.parentId ?? null)
  emit('changed')
}

/**
 * 打开右键菜单。
 *
 * 行上的右键**会顺带选中该行**（资源管理器的惯例）：菜单里的"重命名 / 删除"
 * 作用于什么，用户心里得先有个高亮对象。空白处右键则清空选中（作用于根/落点）。
 *
 * @param {MouseEvent} event 右键事件
 * @param {object|null} row 行（null = 空白处）
 */
function openMenu(event, row) {
  event.preventDefault()
  event.stopPropagation()
  if (row?.is_dir) {
    selected.value = row
    detail.value = null
    content.value = null
    previewError.value = ''
    mediaBroken.value = false
  } else if (row) {
    // 不能只设 selected：右栏靠 `content` 判断类型，没有 content 的 docx 会
    // 被当成"不支持预览"。这里顺手把预览取上（异步，不阻塞菜单弹出）。
    selectFile(row)
  } else {
    clearSelection()
  }
  menu.value = { open: true, x: event.clientX, y: event.clientY, row: row || null }
}

/** 右键菜单项（按"空白 / 目录 / 文件"三种上下文生成）。 */
const menuItems = computed(() => {
  const row = menu.value.row
  const canPaste = Boolean(clipboard.value)

  if (!row) {
    return [
      { key: 'new', label: '新建…', icon: 'plus', disabled: !masks.value.can_upload },
      { key: 'upload', label: '上传文件', icon: 'upload', disabled: !masks.value.can_upload },
      { key: 'paste', label: '粘贴', icon: 'paste', disabled: !canPaste, hint: canPaste ? 'Ctrl V' : '' },
      { separator: true },
      { key: 'refresh', label: '刷新', icon: 'clock' },
      { key: 'collapse', label: '全部折叠', icon: 'list' },
    ]
  }

  if (row.is_dir) {
    return [
      {
        key: 'toggle',
        label: expanded.has(keyOf(row.id)) ? '收起文件夹' : '展开文件夹',
        icon: 'folder',
      },
      { key: 'paste', label: '粘贴到此处', icon: 'paste', disabled: !canPaste },
      { separator: true },
      { key: 'new', label: '新建到此文件夹…', icon: 'plus', disabled: !masks.value.can_upload },
      { key: 'rename', label: '重命名', icon: 'pencil', disabled: !masks.value.can_edit },
      { key: 'copy', label: '复制', icon: 'copy', hint: 'Ctrl C' },
      { separator: true },
      {
        key: 'delete',
        label: '删除',
        icon: 'trash',
        danger: true,
        disabled: !masks.value.can_delete,
      },
    ]
  }

  return [
    { key: 'preview', label: '预览', icon: 'eye' },
    { key: 'download', label: '下载', icon: 'download' },
    { separator: true },
    { key: 'copy', label: '复制', icon: 'copy', hint: 'Ctrl C' },
    {
      key: 'paste',
      label: '粘贴到同一目录',
      icon: 'paste',
      disabled: !canPaste,
    },
    { key: 'rename', label: '重命名', icon: 'pencil', disabled: !masks.value.can_edit },
    { separator: true },
    {
      key: 'delete',
      label: '删除',
      icon: 'trash',
      danger: true,
      disabled: !masks.value.can_delete,
    },
  ]
})

/** 当前选中节点的落点：目录 = 自身；文件 = 所在目录；没选 = 根。 */
const pasteTarget = computed(() => targetDirId.value)

/** 文件夹选中时的副标题：已加载就用实时项数，否则用列表接口给的「N 项」。 */
const folderMeta = computed(() => {
  const row = selected.value
  if (!row?.is_dir) return ''
  const entry = tree[keyOf(row.id)]
  const countText = entry?.items ? `${entry.items.length} 项` : row.size_text || '文件夹'
  return row.parentName ? `${countText} · 位于 ${row.parentName}` : countText
})

/** 复制选中项到应用内剪贴板。 */
function copySelected() {
  const row = selected.value
  if (!row) return
  clipboard.value = { id: row.id, name: row.name }
  toast.success(`已复制「${row.name}」，到目标文件夹右键「粘贴」或按 Ctrl V`)
}

/**
 * 粘贴（生成副本）。
 * @param {number|null} target 目标目录 id（null = 根）
 */
async function pasteInto(target) {
  const clip = clipboard.value
  if (!clip) {
    toast.push({ message: '剪贴板是空的，先右键复制一个文件', tone: 'warn' })
    return
  }
  busy.value = true
  try {
    const created = await driveApi.copyNode(clip.id, target ?? null)
    toast.success(`已粘贴「${created.name}」`)
    if (target !== null) expanded.add(keyOf(target))
    await loadDir(target ?? null)
    const items = tree[keyOf(target ?? null)]?.items || []
    const item = items.find((row) => row.id === created.node_id)
    if (item) {
      const row = { ...item, depth: 0, parentId: target ?? null, parentName: targetLabel.value }
      if (item.is_dir) {
        selected.value = row
      } else {
        await selectFile(row)
      }
    }
    emit('changed')
  } catch (error) {
    toast.error(error)
  } finally {
    busy.value = false
  }
}

/**
 * 菜单项分发。
 * @param {string} key 菜单项 key
 */
async function onMenuSelect(key) {
  const row = menu.value.row
  switch (key) {
    case 'new':
      newDocOpen.value = true
      break
    case 'upload':
      pickFiles()
      break
    case 'refresh':
      await refresh()
      break
    case 'collapse':
      collapseAll()
      break
    case 'toggle':
      if (row) await toggleDir(row)
      break
    case 'preview':
      if (row) {
        await selectFile(row)
        openViewer()
      }
      break
    case 'download':
      if (row) window.location.href = driveApi.downloadUrl(row.id)
      break
    case 'copy':
      copySelected()
      break
    case 'paste':
      await pasteInto(row ? (row.is_dir ? row.id : row.parentId ?? null) : pasteTarget.value)
      break
    case 'rename':
      openRename()
      break
    case 'delete':
      await deleteSelected()
      break
    default:
      break
  }
}

/** 事件目标是不是输入控件（快捷键在输入框里要留给打字）。 */
function isTypingTarget(event) {
  const el = event.target
  if (!el || !el.tagName) return false
  const tag = el.tagName.toLowerCase()
  return ['input', 'textarea', 'select'].includes(tag) || el.isContentEditable
}

/**
 * 全局快捷键：Ctrl+C / Ctrl+V / Delete / F2。
 *
 * 窗口打开或有弹层时一律不接管——用户在窗口里按 Delete 是想删字符，
 * 不是想删掉整个文件。
 *
 * @param {KeyboardEvent} event 键盘事件
 */
async function onKeydown(event) {
  if (viewerOpen.value || newDocOpen.value || renameModal.value.open) return
  if (isTypingTarget(event)) return
  const mod = event.ctrlKey || event.metaKey
  const key = (event.key || '').toLowerCase()

  if (mod && key === 'c') {
    if (!selected.value) return
    event.preventDefault()
    copySelected()
    return
  }
  if (mod && key === 'v') {
    event.preventDefault()
    await pasteInto(pasteTarget.value)
    return
  }
  if (event.key === 'Delete') {
    if (!selected.value) return
    event.preventDefault()
    await deleteSelected()
    return
  }
  if (event.key === 'F2') {
    if (!selected.value) return
    event.preventDefault()
    openRename()
  }
}

/** 触发文件选择框。 */
function pickFiles() {
  uploadInput.value?.click()
}

/**
 * 上传（可多选，串行）。
 * @param {Event} event change 事件
 */
async function onFilesChosen(event) {
  const files = Array.from(event.target.files || [])
  event.target.value = ''
  if (!files.length) return
  const target = targetDirId.value
  busy.value = true
  let ok = 0
  try {
    for (const file of files) {
      try {
        await driveApi.upload(file, {
          ownerType: props.ownerType,
          ownerId: props.ownerId,
          parentId: target,
        })
        ok += 1
      } catch (error) {
        toast.error(error)
      }
    }
    if (ok) toast.success(`已上传 ${ok} 个文件`)
  } finally {
    busy.value = false
    if (target !== null) expanded.add(keyOf(target))
    await loadDir(target)
    emit('changed')
  }
}

/**
 * 新建（文件夹 / 四种文档）。
 * @param {{kind: string, name: string}} payload 表单
 */
async function submitNewDoc({ kind, name }) {
  const target = targetDirId.value
  creating.value = true
  try {
    let created
    if (kind === 'folder') {
      created = await driveApi.createFolder({
        owner_type: props.ownerType,
        owner_id: ownerIdPayload(),
        parent_id: target,
        name,
      })
    } else {
      created = await driveApi.createDoc({
        owner_type: props.ownerType,
        owner_id: ownerIdPayload(),
        parent_id: target,
        kind,
        name,
      })
    }
    newDocOpen.value = false
    toast.success(kind === 'folder' ? '文件夹已创建' : '文档已创建')
    if (target !== null) expanded.add(keyOf(target))
    await loadDir(target)

    if (kind !== 'folder') {
      const items = tree[keyOf(target)]?.items || []
      const item = items.find((row) => row.id === created.node_id)
      if (item) {
        await selectFile({
          ...item,
          depth: 0,
          parentId: target,
          parentName: targetLabel.value,
        })
      }
    }
    emit('changed')
  } catch (error) {
    toast.error(error)
  } finally {
    creating.value = false
  }
}

/** 打开重命名弹层。 */
function openRename() {
  if (!selected.value) return
  renameModal.value = { open: true, name: selected.value.name, saving: false }
}

/** 提交重命名。 */
async function submitRename() {
  const row = selected.value
  const name = renameModal.value.name.trim()
  if (!row) return
  if (!name) {
    toast.push({ message: '名称不能为空', tone: 'warn' })
    return
  }
  renameModal.value.saving = true
  busy.value = true
  try {
    await driveApi.renameNode(row.id, name)
    renameModal.value.open = false
    toast.success('已重命名')
    await loadDir(row.parentId ?? null)
    selected.value = { ...row, name }
    if (viewerFile.value) viewerFile.value = { ...viewerFile.value, name }
    emit('changed')
  } catch (error) {
    toast.error(error)
  } finally {
    renameModal.value.saving = false
    busy.value = false
  }
}

/** 删除选中文件（云空间进回收站；共享空间没有回收站，删除后无法还原）。 */
async function deleteSelected() {
  const row = selected.value
  if (!row) return
  // 共享空间的回收站暂未开放，提示语不能再承诺"可在回收站里还原"
  const inSpace = props.ownerType === 'space'
  const accepted = await ui.ask({
    title: `删除「${row.name}」？`,
    desc: row.is_dir
      ? inSpace
        ? '文件夹连同里面的所有文件都会被删除，且不会进入回收站，无法还原。'
        : '文件夹连同里面的所有文件都会进回收站，可在回收站里还原。'
      : inSpace
        ? '文件会被删除，且不会进入回收站，无法还原。'
        : '文件仍占用配额，可在回收站里还原或彻底删除。',
    okLabel: '删除',
    tone: 'danger',
  })
  if (!accepted) return
  busy.value = true
  try {
    await driveApi.softDelete(row.id)
    // 就地摘掉这一行：整棵树重载会让用户的展开状态与滚动位置全部丢失
    const parentKey = keyOf(row.parentId ?? null)
    if (tree[parentKey]?.items) {
      tree[parentKey].items = tree[parentKey].items.filter((item) => item.id !== row.id)
    }
    if (row.is_dir) {
      delete tree[keyOf(row.id)]
      expanded.delete(keyOf(row.id))
    }
    toast.success(inSpace ? '已删除' : '已移入回收站')
    clearSelection()
    emit('changed')
  } catch (error) {
    toast.error(error)
  } finally {
    busy.value = false
  }
}

/** 刷新：根 + 所有已展开且已加载的目录。 */
async function refresh() {
  const keys = Object.keys(tree).filter(
    (key) => key === ROOT_KEY || (expanded.has(key) && tree[key]?.loaded),
  )
  busy.value = true
  try {
    for (const key of keys) {
      await loadDir(key === ROOT_KEY ? null : Number(key))
    }
    toast.success('已刷新')
  } finally {
    busy.value = false
  }
}

/** 全部折叠（根的子节点仍然可见，否则树会变成一片空白）。 */
function collapseAll() {
  Array.from(expanded).forEach((key) => {
    if (key !== ROOT_KEY) expanded.delete(key)
  })
}

/** 切换归属（空间切换 / 个人 ↔ 空间）时整棵树重建。 */
function reset() {
  Object.keys(tree).forEach((key) => delete tree[key])
  Array.from(expanded).forEach((key) => expanded.delete(key))
  expanded.add(ROOT_KEY)
  masks.value = { can_upload: true, can_edit: true, can_delete: true }
  filter.value = ''
  loadingRoot.value = true
  clearSelection()
}

onMounted(async () => {
  window.addEventListener('keydown', onKeydown)
  await loadDir(null)
  if (props.initialFolderId) await revealFolder(props.initialFolderId)
  else if (props.initialFileId) await previewById(props.initialFileId)
})

onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))

watch(
  () => [props.ownerType, props.ownerId],
  async () => {
    reset()
    await loadDir(null)
  },
)

defineExpose({ refresh })
</script>

<template>
  <div class="explorer">
    <!-- 左：文件树 -->
    <aside class="explorer__tree" aria-label="文件树" @click="onTreeClick">
      <!-- 工具栏固定，只有下面的树区滚动：滚动时按钮不该被卷走 -->
      <div class="explorer__toolbar">
        <button
          v-if="masks.can_upload"
          type="button"
          class="btn btn--primary btn--sm"
          :disabled="busy"
          @click="pickFiles"
        >
          <Icon name="upload" :size="14" />上传
        </button>
        <button
          v-if="masks.can_upload"
          type="button"
          class="btn btn--ghost btn--sm"
          :disabled="busy"
          @click="newDocOpen = true"
        >
          <Icon name="plus" :size="14" />新建 ▾
        </button>
        <span v-if="!masks.can_upload" class="badge badge--muted">只读成员</span>
        <span class="explorer__toolbar-gap"></span>
        <button
          type="button"
          class="btn btn--quiet btn--icon"
          title="刷新"
          aria-label="刷新"
          :disabled="busy"
          @click="refresh"
        >
          <Icon name="clock" :size="15" />
        </button>
        <button
          type="button"
          class="btn btn--quiet btn--icon"
          title="全部折叠"
          aria-label="全部折叠"
          @click="collapseAll"
        >
          <Icon name="list" :size="15" />
        </button>
        <input ref="uploadInput" class="is-hidden" type="file" multiple @change="onFilesChosen" />
      </div>

      <div class="explorer__filter">
        <input
          v-model="filter"
          class="input explorer__filter-input"
          type="search"
          placeholder="筛选已加载的文件"
        />
      </div>

      <!-- 树形浏览器没有「当前目录」锚点，必须显式写出落点 -->
      <p class="meta explorer__target truncate">→ {{ targetLabel }}</p>

      <div
        class="explorer__scroll"
        @keydown.esc="onEscape"
        @contextmenu.prevent="openMenu($event, null)"
      >
        <p v-if="loadingRoot" class="meta explorer__hint">载入中…</p>
        <p v-else-if="!rows.length" class="meta explorer__hint">{{ emptyText }}</p>

        <!-- 行容器必须是 div：`<button>` 里不能再嵌 `<button>`（同一个控件里出现两个
             点击意图，且非法 HTML / Tab 走两遍）。可聚焦 + role="treeitem" 承担"
             这一行是一个可选中的树节点"，"名字即打开"由内部唯一的按钮承担。 -->
        <div
          v-for="row in rows"
          :key="row.id"
          class="tree-row"
          :class="{
            'tree-row--active': selected && selected.id === row.id,
            'tree-row--dir': row.is_dir,
          }"
          :style="{ paddingLeft: `${6 + row.depth * 12}px` }"
          role="treeitem"
          tabindex="0"
          :aria-selected="Boolean(selected && selected.id === row.id)"
          :aria-expanded="row.is_dir ? expanded.has(keyOf(row.id)) : undefined"
          @click="onRowClick(row)"
          @dblclick="onRowOpen(row)"
          @keydown="onRowKeydown($event, row)"
          @contextmenu.prevent.stop="openMenu($event, row)"
        >
          <!-- chevron 是独立热区：点它只展开/收起，不改变选中（想删掉一个已展开的目录时，
               点行不会先把它收起来，找不到删除对象） -->
          <span
            v-if="row.is_dir"
            class="tree-row__chevron"
            :title="expanded.has(keyOf(row.id)) ? '收起' : '展开'"
            @click.stop="toggleDir(row)"
          >
            <Icon :name="expanded.has(keyOf(row.id)) ? 'chevron-down' : 'chevron-right'" :size="12" />
          </span>
          <span v-else class="tree-row__spacer"></span>
          <Icon class="tree-row__icon" :name="iconOf(row)" :size="13" />
          <!-- `.tree-row__name` 的类名与文本结构必须原样保留（多处按它取文本） -->
          <button type="button" class="tree-row__name-btn" @click.stop="onRowNameClick(row)">
            <span class="tree-row__name truncate">{{ row.name }}</span>
          </button>
        </div>
      </div>
    </aside>

    <!-- 右：预览（只读"瞄一眼"；放大/播放/编辑都在弹窗里） -->
    <aside class="explorer__preview" aria-label="预览" @click.self="clearSelection">
      <div v-if="!selected" class="explorer__preview-empty">
        <Icon name="eye" :size="22" />
        <p class="meta">选择左侧的文件预览，或右键空白处新建</p>
      </div>

      <!-- 选中文件夹：给"往这里新建/上传"和"删除这个文件夹"一个落点 -->
      <template v-else-if="selected.is_dir">
        <div class="explorer__folder">
          <span class="explorer__folder-icon"><Icon name="folder" :size="26" /></span>
          <p class="explorer__folder-name truncate">{{ selected.name }}</p>
          <p class="meta truncate">{{ folderMeta }}</p>
          <p class="meta explorer__folder-hint">
            {{ masks.can_upload ? '新建与上传都会落在这个文件夹里' : '你没有这个文件夹的写权限' }}
          </p>
        </div>

        <div class="explorer__preview-actions">
          <button
            v-if="masks.can_upload"
            type="button"
            class="btn btn--primary btn--sm"
            :disabled="busy"
            @click="newDocOpen = true"
          >
            <Icon name="plus" :size="14" />新建
          </button>
          <button
            v-if="masks.can_upload"
            type="button"
            class="btn btn--ghost btn--sm"
            :disabled="busy"
            @click="pickFiles"
          >
            <Icon name="upload" :size="14" />上传
          </button>
          <button
            v-if="clipboard"
            type="button"
            class="btn btn--ghost btn--sm"
            :disabled="busy"
            @click="pasteInto(selected.id)"
          >
            <Icon name="paste" :size="14" />粘贴
          </button>
          <button
            v-if="masks.can_edit"
            type="button"
            class="btn btn--ghost btn--sm"
            :disabled="busy"
            @click="openRename"
          >
            重命名
          </button>
          <button
            v-if="masks.can_delete"
            type="button"
            class="btn btn--danger btn--sm"
            :disabled="busy"
            @click="deleteSelected"
          >
            <Icon name="trash" :size="14" />删除
          </button>
        </div>
      </template>

      <template v-else>
        <div class="explorer__preview-head">
          <h3 class="explorer__preview-title truncate">{{ selected.name }}</h3>
          <p class="meta explorer__preview-meta truncate">
            {{ detail ? detail.mime_label : '—' }} · {{ detail ? detail.size_text : selected.size_text }}
          </p>
        </div>

        <p v-if="previewLoading" class="meta explorer__hint">载入中…</p>

        <div v-else class="explorer__preview-body">
          <FilePreview
            :kind="previewKind"
            :name="selected.name"
            :text="content ? content.text : ''"
            :html="content ? content.html : ''"
            :image-url="imageUrl"
            :media-url="mediaUrl"
            :hint="previewHint"
            @media-error="onMediaError"
          />
          <!-- 图片/视频在小栏里只能看个大概，给一个"放大"入口 -->
          <button
            v-if="['image', 'video'].includes(previewKind) && !mediaBroken"
            type="button"
            class="explorer__zoom"
            @click="openViewer()"
          >
            <Icon name="expand" :size="13" />放大查看
          </button>
        </div>

        <div class="explorer__preview-actions">
          <!-- 主按钮只有一个：「在线编辑」直接进编辑态；「预览」只是只读瞄一眼 -->
          <button
            v-if="canStartEdit"
            type="button"
            class="btn btn--primary btn--sm"
            :disabled="busy"
            title="在线编辑"
            @click="openViewer(true)"
          >
            <Icon name="pencil" :size="14" />在线编辑
          </button>
          <button
            v-if="canStartEdit"
            type="button"
            class="btn btn--ghost btn--sm share-file-trigger"
            :disabled="busy"
            title="生成一个打开即可编辑的链接（无需登录）"
            @click="shareFileOpen = true"
          >
            <Icon name="link" :size="14" />分享编辑
          </button>
          <button
            type="button"
            class="btn btn--ghost btn--sm"
            :disabled="busy"
            @click="openViewer()"
          >
            <Icon name="eye" :size="14" />预览
          </button>
          <a class="btn btn--ghost btn--sm" :href="driveApi.downloadUrl(selected.id)">
            <Icon name="download" :size="14" />下载
          </a>
          <button
            v-if="masks.can_edit"
            type="button"
            class="btn btn--ghost btn--sm"
            :disabled="busy"
            @click="openRename"
          >
            重命名
          </button>
          <button
            v-if="masks.can_delete"
            type="button"
            class="btn btn--danger btn--sm"
            :disabled="busy"
            @click="deleteSelected"
          >
            <Icon name="trash" :size="14" />删除
          </button>
        </div>

        <p v-if="content && content.truncated" class="meta explorer__preview-note">
          仅载入前 256 KB，保存会覆盖整份文件
        </p>
      </template>
    </aside>

    <ContextMenu
      :open="menu.open"
      :x="menu.x"
      :y="menu.y"
      :items="menuItems"
      @select="onMenuSelect"
      @close="menu.open = false"
    />

    <FileViewer
      :open="viewerOpen"
      :file="viewerFile"
      :initial-editing="viewerStartEdit"
      @close="closeViewer"
      @saved="onViewerSaved"
    />

    <NewDocModal
      :open="newDocOpen"
      :target="targetLabel"
      :busy="creating"
      @close="newDocOpen = false"
      @submit="submitNewDoc"
    />

    <ShareFileModal
      :open="shareFileOpen"
      :node-id="selected ? selected.id : 0"
      :space-id="props.ownerType === 'space' ? props.ownerId : null"
      :file-name="selected ? selected.name : ''"
      @close="shareFileOpen = false"
    />

    <Modal
      :open="renameModal.open"
      title="重命名"
      ok-label="保存"
      :ok-disabled="renameModal.saving"
      @close="renameModal.open = false"
      @ok="submitRename"
    >
      <label class="field">
        <span class="field__label">新的名称</span>
        <span class="field__row">
          <input
            v-model="renameModal.name"
            class="field__input"
            type="text"
            maxlength="200"
            @keyup.enter="submitRename"
          />
        </span>
      </label>
    </Modal>
  </div>
</template>

<style scoped>
.explorer {
  display: grid;
  /* 树只占一条窄栏（文件名很少超过 240px），把宽度让给预览：
     预览里现在放的是"纸"，太窄的话 Word 排版会挤成一段 */
  grid-template-columns: clamp(196px, 24%, 300px) minmax(0, 1fr);
  /* 行轨必须可收缩，否则子栏的 overflow 永远不生效、卡片会被内容顶高 */
  grid-template-rows: minmax(0, 1fr);
  min-height: 480px;
  max-height: min(720px, 78vh);
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: 12px;
  overflow: hidden;
}

.explorer__tree {
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--color-border);
  /* 三段式：工具栏与筛选行固定，只有树区滚动 */
  min-width: 0;
  min-height: 0;
}

.explorer__toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
  padding: 8px 10px;
}

.explorer__toolbar-gap {
  flex: 1;
}

.explorer__filter {
  flex: 0 0 auto;
  padding: 0 10px 6px;
}

.explorer__filter-input {
  width: 100%;
  font-size: 12.5px;
}

.explorer__target {
  flex: 0 0 auto;
  padding: 0 12px 6px;
  font-size: 12px;
}

.explorer__scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: 2px 6px 8px;
}

.explorer__hint {
  padding: 10px 8px;
}

.tree-row {
  display: flex;
  align-items: center;
  /* 行内留白全部收紧：树是"索引"，一寸宽度都不该浪费在装饰上 */
  gap: 4px;
  width: 100%;
  padding: 5px 6px;
  border: 0;
  background: none;
  border-radius: 5px;
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
  color: inherit;
  /* 长文件名必须能被 truncate 裁掉，否则会把左栏撑出横向滚动条 */
  min-width: 0;
  transition: background 120ms ease;
}

.tree-row:hover {
  background: var(--color-surface-3);
}

.tree-row--active {
  background: var(--color-success-bg);
  /* inset 阴影画左强调条：不占布局宽度，选中前后文字不会左右抖一下 */
  box-shadow: inset 2px 0 0 var(--color-success);
  font-weight: 600;
}

/* 目录行给 chevron，文件行用等宽空位占位——图标因此能竖着对齐成一条线 */
.tree-row__chevron,
.tree-row__spacer {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 10px;
  flex: 0 0 10px;
  color: var(--color-text-muted);
}

.tree-row__icon {
  flex: 0 0 auto;
  color: var(--color-text-muted);
}

.tree-row--active .tree-row__icon {
  color: var(--color-success);
}

.tree-row__name {
  min-width: 0;
}

/* 名称按钮：视觉上仍是文字，语义上是"打开"热区（现在允许双击打开 / Enter 打开）。
   `display:flex` 不是装饰：`<button>` 默认 `inline-block`，里面的 `.tree-row__name`
   会退化成**行内元素**，`text-overflow: ellipsis` 对它失效、长文件名会把左栏撑出
   横向滚动条。改成 flex 后 span 重新被块级化，`.truncate` 的裁切与原先一致。

   `flex: 0 1 auto`（**不是** `1 1 auto`）是 R5-① 的关键：`1 1 auto` 会让按钮撑满整行
   剩余宽度，于是「行尾空白」也成了文件名热区——点目录行尾会展开、点文件行尾会弹查看器，
   直接违背"点行尾只选中"。改成内容宽度后：短名字只占自己那点宽度，行尾空白还回
   `.tree-row` 的 `@click`（只选中）；长名字靠 `flex-shrink: 1` + `min-width: 0`
   缩到可用宽度，再由 `.tree-row__name` 的 `.truncate` 打省略号。 */
.tree-row__name-btn {
  display: flex;
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  padding: 0;
  border: 0;
  background: none;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.tree-row__name-btn:hover .tree-row__name {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.explorer__preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  border-left: 1px solid var(--color-border);
  padding: 12px;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* 未选中时画成虚线"预览槽位"并撑满右栏，否则图标浮在顶部、下方一片空白 */
.explorer__preview > .explorer__preview-empty {
  flex: 1;
  justify-content: center;
  border: 1px dashed var(--color-border);
  border-radius: 10px;
  padding: 24px 16px;
}

.explorer__preview-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  color: var(--color-text-muted);
  text-align: center;
}

.explorer__preview-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 0 0 auto;
}

/* 选中文件夹时的"卡片"：明确告诉用户当前落点在哪，以及往这里新建会发生什么 */
.explorer__folder {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 0;
  padding: 24px 16px;
  border: 1px dashed var(--color-border);
  border-radius: 10px;
  color: var(--color-text-muted);
  text-align: center;
}

.explorer__folder-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  border-radius: 12px;
  background: var(--color-surface-3);
  color: var(--color-text-muted);
  margin-bottom: 2px;
}

.explorer__folder-name {
  max-width: 100%;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text);
}

.explorer__folder-hint {
  max-width: 260px;
  font-size: 11.5px;
}

.explorer__preview-title {
  /* flex 子项默认 min-width:auto，不显式归零的话省略号不会出现 */
  min-width: 0;
  font-size: 13px;
  font-weight: 600;
}

.explorer__preview-meta {
  font-size: 12px;
}

.explorer__preview-body {
  position: relative;
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  min-width: 0;
  border-radius: 8px;
  /* 与查看窗口同一张"桌面"：同一份文档在小预览和大窗口里底色一致 */
  background: var(--color-desk);
  overflow: hidden;
}

/* 悬在预览右下角的"放大查看"：只在媒体上出现，不抢正文注意力 */
.explorer__zoom {
  position: absolute;
  right: 8px;
  bottom: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-pill, 100px);
  background: var(--color-surface);
  color: var(--color-text-muted);
  font-size: 11px;
  cursor: pointer;
  box-shadow: 0 1px 4px var(--color-shadow);
}

.explorer__zoom:hover {
  color: var(--color-text);
  border-color: var(--color-border-strong);
}

.explorer__preview-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 6px;
}

.explorer__preview-note {
  font-size: 12px;
}

@media (max-width: 960px) {
  .explorer {
    grid-template-columns: minmax(0, 1fr);
    /* 单列后高度交给页面滚动，两栏各自给自己一个可读的下限 */
    grid-template-rows: none;
    max-height: none;
  }

  .explorer__tree {
    border-right: 0;
    border-bottom: 1px solid var(--color-border);
    max-height: 320px;
  }

  .explorer__preview {
    border-left: 0;
    min-height: 320px;
  }
}
</style>
