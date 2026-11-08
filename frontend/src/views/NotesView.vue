<script setup>
/**
 * D3 备忘录 / M3。
 *
 * 三条硬约束（PRD AC-05 / 迁移文档 §10 风险 5）：
 * 1. **时间与体积一律用后端 `*_text` / `meta_line`**，前端不算相对时间（演示时钟锚定 2026-10-18）；
 * 2. 保存走 `PUT /api/notes/{id}`，响应里已带 `html` + `meta_line` + `word_count`，
 *    **拿返回值直接更新右侧**，不再发第二次请求；
 * 3. 编辑区是 `contenteditable` 的**渲染结果**，保存前用 `htmlToMarkdown()` 还原 Markdown，
 *    这样"写得进"与"能渲染 H1 / 待办 / 代码块"同时成立（与 SSR 版行为一致）。
 *
 * 移动端复用 `app.css` 的 `.notes-shell--detail` 机制：列表与编辑器互斥显示，不另写一套布局。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Chip from '@/components/Chip.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as notesApi from '@/api/notes'
import { TAG_CHIPS_FALLBACK } from '@/utils/brand'
import { htmlToMarkdown } from '@/utils/markdown'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const SAVE_DEBOUNCE_MS = 1000
const SEARCH_DEBOUNCE_MS = 300

const route = useRoute()
const router = useRouter()
const toast = useToastStore()
const ui = useUiStore()

const items = ref([])
const counts = ref({})
const active = ref(null)
const metaLine = ref('')
const loading = ref(true)
const saving = ref(false)
const dirty = ref(false)
const statusText = ref('已同步')
const statusTone = ref('')

const keyword = ref('')
const tagValue = ref('')

const titleNode = ref(null)
const bodyNode = ref(null)

let saveTimer = 0
let searchTimer = 0
/** 保存响应里的规范化 HTML：等编辑区失焦后再回填，避免打断输入。 */
let pendingHtml = ''

const chips = computed(() =>
  TAG_CHIPS_FALLBACK.map((name) => ({
    name,
    label: name,
    count: Number(counts.value[name] || 0),
    active: name === '全部' ? !tagValue.value : name === tagValue.value,
  })),
)

/** 有 `?note=` 才算"在看详情"（移动端据此切换到编辑区）。 */
const detailMode = computed(() => Boolean(route.query.note))

const crumbs = computed(() => {
  const trail = [{ name: '备忘录', href: '/notes' }]
  if (tagValue.value) trail.push({ name: tagValue.value, href: `/notes?tag=${encodeURIComponent(tagValue.value)}` })
  return trail
})

/** 编辑区是否处于聚焦状态（决定能否安全回填 HTML）。 */
function editorFocused() {
  const element = document.activeElement
  return Boolean(
    element && (element === titleNode.value || (bodyNode.value && bodyNode.value.contains(element))),
  )
}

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
  if (bodyNode.value) bodyNode.value.innerHTML = note.html || ''
  metaLine.value = note.meta_line || ''
  pendingHtml = ''
  dirty.value = false
  setStatus('已同步')
}

/** 清空编辑器（无笔记时）。 */
function clearEditor() {
  active.value = null
  metaLine.value = ''
  if (titleNode.value) titleNode.value.textContent = ''
  if (bodyNode.value) bodyNode.value.innerHTML = ''
  pendingHtml = ''
  dirty.value = false
  setStatus('')
}

/**
 * 刷新左侧列表与标签计数。
 * @returns {Promise<number|null>} 服务端建议的默认笔记 id
 */
async function refreshList() {
  const data = await notesApi.listNotes({
    tag: tagValue.value || undefined,
    q: keyword.value || undefined,
  })
  items.value = data.items || []
  counts.value = data.counts_by_tag || {}
  return data.active_default_id ?? null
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
  try {
    const data = await notesApi.saveNote(active.value.id, { title, content_md: markdown })
    // 用响应直接更新右侧（不再请求详情）
    active.value.title = data.title
    active.value.word_count = data.word_count
    active.value.html = data.html
    metaLine.value = data.meta_line || metaLine.value
    pendingHtml = data.html || ''
    dirty.value = false
    setStatus('已保存 · 刚刚')
    if (!editorFocused() && bodyNode.value && pendingHtml) {
      bodyNode.value.innerHTML = pendingHtml
      pendingHtml = ''
    }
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
 * 失焦时立刻落盘一次（并把保存响应里的规范化 HTML 回填）。
 */
async function flushOnBlur() {
  if (!active.value) return
  if (saveTimer) {
    await save()
  } else if (pendingHtml && bodyNode.value && !editorFocused() && dirty.value === false) {
    bodyNode.value.innerHTML = pendingHtml
    pendingHtml = ''
  }
}

/**
 * 待办勾选：切换删除线 + 立即写库。
 * @param {Event} event change 事件
 */
function onBodyChange(event) {
  const target = event.target
  if (!(target instanceof HTMLInputElement) || target.type !== 'checkbox') return
  const item = target.closest('li')
  if (item) item.classList.toggle('task--done', target.checked)
  dirty.value = true
  save(true)
}

/**
 * 切换标签。
 * @param {string} name 标签名（`全部` 表示清除）
 */
async function selectTag(name) {
  const next = name === '全部' ? undefined : name
  keyword.value = ''
  await router.replace({ name: 'notes', query: next ? { tag: next } : {} })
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

/** 新建笔记。 */
async function createNote() {
  try {
    if (active.value && dirty.value) await save()
    const created = await notesApi.createNote({ title: '无标题笔记' })
    await router.replace({ name: 'notes', query: { ...route.query, note: String(created.id) } })
    toast.success('已新建笔记')
  } catch (error) {
    toast.error(error)
  }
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
    await notesApi.deleteNote(target.id)
    const query = { ...route.query }
    delete query.note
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

      <div class="notes-chips" role="tablist">
        <Chip
          v-for="chip in chips"
          :key="chip.name"
          :label="chip.label"
          :count="chip.count"
          :active="chip.active"
          @click="selectTag(chip.name)"
        />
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
        </template>
      </div>

      <div class="notes-list__foot">
        <button type="button" class="btn btn--primary btn--block" @click="createNote">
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
          <button type="button" class="btn btn--primary btn--sm note-create" @click="createNote">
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
        <div
          ref="bodyNode"
          class="note-body"
          contenteditable="true"
          spellcheck="false"
          @input="scheduleSave"
          @change="onBodyChange"
          @blur="flushOnBlur"
        ></div>
      </article>
      <div v-else class="note-doc">
        <EmptyState title="还没有笔记" hint="点击「新建笔记」写下第一条" icon="doc" />
      </div>
    </section>
  </div>
</template>
