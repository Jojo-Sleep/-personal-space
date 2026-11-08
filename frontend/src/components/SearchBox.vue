/**
 * 顶栏全局搜索：`Ctrl/⌘ + K` 聚焦、300ms 防抖、取消上一次请求。
 *
 * 结果结构与 `GET /api/search` 一致：`{q, files[], notes[], tags[]}`。
 * `components/*` 里只有本组件自己发请求（见 §4.2 的约定）。
 */
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import Icon from './Icon.vue'
import * as miscApi from '@/api/misc'
import { escapeHtml } from '@/utils/format'

const router = useRouter()

const keyword = ref('')
const result = ref({ q: '', files: [], notes: [], tags: [] })
const loading = ref(false)
const open = ref(false)
const inputRef = ref(null)

let timer = null
let controller = null

const hasResult = computed(
  () =>
    (result.value.files && result.value.files.length > 0) ||
    (result.value.notes && result.value.notes.length > 0) ||
    (result.value.tags && result.value.tags.length > 0),
)

/** 收起结果面板并清空关键词。 */
function reset() {
  open.value = false
  keyword.value = ''
  result.value = { q: '', files: [], notes: [], tags: [] }
}

/**
 * 执行搜索（300ms 防抖后调用）。
 * @param {string} value 关键词
 */
async function runSearch(value) {
  const text = value.trim()
  if (!text) {
    result.value = { q: '', files: [], notes: [], tags: [] }
    open.value = false
    return
  }
  if (controller) controller.abort()
  controller = new AbortController()
  loading.value = true
  try {
    const data = await miscApi.search(text, controller.signal)
    result.value = data || { q: text, files: [], notes: [], tags: [] }
    open.value = true
  } catch (error) {
    if (error && error.name === 'AbortError') return
    result.value = { q: text, files: [], notes: [], tags: [] }
    open.value = true
  } finally {
    loading.value = false
  }
}

/** 输入变化：防抖 300ms。 */
function onInput() {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => runSearch(keyword.value), 300)
}

/**
 * 跳到搜索结果。
 * @param {string} href 目标路径
 */
async function go(href) {
  reset()
  await router.push(href)
}

/**
 * 全局快捷键：Ctrl/⌘ + K 聚焦搜索框；Esc 收起。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  const meta = event.metaKey || event.ctrlKey
  if (meta && (event.key === 'k' || event.key === 'K')) {
    event.preventDefault()
    if (inputRef.value) inputRef.value.focus()
    return
  }
  if (event.key === 'Escape' && open.value) {
    open.value = false
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  window.clearTimeout(timer)
  if (controller) controller.abort()
})

defineExpose({ reset })
</script>

<template>
  <div class="search-box" data-search-root>
    <Icon name="search" :size="16" />
    <input
      ref="inputRef"
      v-model="keyword"
      type="search"
      placeholder="搜索文件、笔记、标签 · Ctrl K"
      aria-label="全局搜索"
      autocomplete="off"
      @input="onInput"
      @focus="open = Boolean(result.q)"
    />
    <kbd>Ctrl K</kbd>

    <div v-if="open" class="search-results">
      <p v-if="loading" class="meta search-results__title">搜索中…</p>

      <template v-if="!loading">
        <template v-if="result.files && result.files.length">
          <p class="search-results__title">文件</p>
          <button
            v-for="item in result.files"
            :key="`file-${item.id}`"
            type="button"
            class="search-results__item"
            @click="go(item.href)"
          >
            <span class="search-results__icon">◆</span>
            <span class="truncate">{{ item.name }}</span>
            <span class="search-results__meta">{{ item.meta }}</span>
          </button>
        </template>

        <template v-if="result.notes && result.notes.length">
          <p class="search-results__title">笔记</p>
          <button
            v-for="item in result.notes"
            :key="`note-${item.id}`"
            type="button"
            class="search-results__item"
            @click="go(item.href)"
          >
            <span class="search-results__icon">✎</span>
            <span class="truncate">{{ item.title }}</span>
          </button>
        </template>

        <template v-if="result.tags && result.tags.length">
          <p class="search-results__title">标签</p>
          <button
            v-for="tag in result.tags"
            :key="`tag-${tag}`"
            type="button"
            class="search-results__item"
            @click="go(`/notes?tag=${encodeURIComponent(tag)}`)"
          >
            <span class="search-results__icon">#</span>
            <span class="truncate">{{ tag }}</span>
          </button>
        </template>

        <p v-if="!hasResult" class="meta search-results__title">
          没有匹配「{{ escapeHtml(result.q) }}」的结果
        </p>
      </template>
    </div>
  </div>
</template>
