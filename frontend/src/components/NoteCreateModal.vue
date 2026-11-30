<script setup>
/**
 * 新建笔记弹窗（R2-③）。
 *
 * 与旧的"点一下直接 POST 一篇无标题笔记"相比，这里多了三件事：
 * 1. **正文**：`content_md` 一次性带上，不必新建后再写一次；
 * 2. **标签多选**：`tags` 取父层 `GET /api/tags` 的 `items`（含 `count = 0` 的新标签）；
 * 3. **现场新建标签**：输入框回车 → `POST /api/tags`（幂等）。`created:false` 时
 *    提示「已有同名标签，已为你选中」，两种情况都把名字塞进已选集合。
 *
 * 规范化只在**本地做一遍"能省一次往返"的前置判空**（剥 `#`、1–32 字、保留名），
 * 真正的规则仍以后端 422 为准；命中本地拦截时**不发请求**，文案与后端逐字一致，
 * 避免两套措辞漂移。
 *
 * `⌘/Ctrl + Enter` 提交、`Esc` 关闭。标签一个都没选时**不带 `tags` 字段**，
 * 让后端走"无标签"分支（该篇直接落在「其他」）。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

import Chip from '@/components/Chip.vue'
import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import * as notesApi from '@/api/notes'
import { useToastStore } from '@/stores/toast'

/** 与后端 `RESERVED_TAG_NAMES` 同源（系统的固定槽位，不许落成真标签）。 */
const RESERVED_TAG_NAMES = ['全部', '其他', '置顶', '回收站']
/** 与后端 `TAG_NAME_MAX_LENGTH` 同源。 */
const TAG_NAME_MAX_LENGTH = 32
/** `Note.title` 是 `String(200)`，前端留一半余量。 */
const TITLE_MAX_LENGTH = 100

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 可选的标签来源（`GET /api/tags` 的 `items`）。 */
  tags: { type: Array, default: () => [] },
})

const emit = defineEmits(['close', 'created', 'tags-changed'])

const toast = useToastStore()

const title = ref('')
const content = ref('')
/** 已选标签名（存名字而不是 id：`POST /api/notes` 收的就是名字数组）。 */
const selected = ref([])
/** 现场新建标签的输入框。 */
const draftTag = ref('')
const saving = ref(false)
/** 弹窗内红字（本地校验 / 后端 422 原文）。 */
const error = ref('')

const titleInput = ref(null)

/** 还没被选中的候选标签（已选的从候选里消失，避免重复点）。 */
const availableTags = computed(() =>
  props.tags.filter(
    (tag) => !selected.value.some((name) => String(name).toLowerCase() === String(tag.name).toLowerCase()),
  ),
)

/** 打开时重置表单并聚焦标题。 */
watch(
  () => props.open,
  (open) => {
    if (!open) return
    title.value = ''
    content.value = ''
    selected.value = []
    draftTag.value = ''
    saving.value = false
    error.value = ''
    nextTick(() => {
      if (titleInput.value) titleInput.value.focus()
    })
  },
)

/** 关闭（提交中不再响应，避免半途丢表单）。 */
function close() {
  if (saving.value) return
  emit('close')
}

/**
 * 本地规范化标签名（与后端 `normalize_tag_name` 同规则）。
 * @param {string} raw 原始输入
 * @returns {string} 规范化后的名字（可能为空串 = 什么都不用做）
 */
function normalizeTagName(raw) {
  let name = String(raw == null ? '' : raw).trim()
  while (name.startsWith('#')) name = name.slice(1).trim()
  return name
}

/**
 * 选中一个标签名（大小写不敏感去重）。
 * @param {string} name 标签名
 */
function select(name) {
  const key = String(name).toLowerCase()
  if (selected.value.some((item) => String(item).toLowerCase() === key)) return
  selected.value = [...selected.value, name]
}

/**
 * 取消选中。
 * @param {string} name 标签名
 */
function deselect(name) {
  const key = String(name).toLowerCase()
  selected.value = selected.value.filter((item) => String(item).toLowerCase() !== key)
}

/**
 * 现场新建标签：`POST /api/tags`（幂等）→ 无论 `created` 真假都选中。
 */
async function addDraftTag() {
  if (saving.value) return
  const name = normalizeTagName(draftTag.value)
  if (!name) return
  // 本地先拦三种必 422 的情况（文案与后端逐字一致，省一次往返）
  if (name.length > TAG_NAME_MAX_LENGTH) {
    error.value = `标签名最多 ${TAG_NAME_MAX_LENGTH} 个字符`
    return
  }
  if (RESERVED_TAG_NAMES.includes(name)) {
    error.value = '这是系统保留的名称'
    return
  }
  error.value = ''
  try {
    const data = await notesApi.createTag(name)
    draftTag.value = ''
    select(data.tag.name)
    if (!data.created) {
      toast.push({ message: '已有同名标签，已为你选中', tone: 'warn' })
    }
    // 新建出来的标签要进父层的候选列表（否则取消选中后就再也点不回来了）
    emit('tags-changed')
  } catch (err) {
    error.value = err && err.message ? String(err.message) : '新建标签失败'
  }
}

/** 提交新建。 */
async function submit() {
  if (saving.value) return
  const clean = title.value.trim()
  if (clean.length > TITLE_MAX_LENGTH) {
    error.value = `标题最多 ${TITLE_MAX_LENGTH} 个字符`
    return
  }
  if (!clean) {
    error.value = '请填写标题'
    return
  }
  error.value = ''
  saving.value = true
  try {
    const payload = { title: clean, content_md: content.value }
    // 一个标签都没选就**不发** `tags`：让后端走"无标签"分支（该篇落在「其他」）
    if (selected.value.length) payload.tags = [...selected.value]
    const created = await notesApi.createNote(payload)
    toast.success(`已新建笔记「${created.title}」`)
    emit('created', created)
    emit('close')
  } catch (err) {
    error.value = err && err.message ? String(err.message) : '新建笔记失败'
    toast.error(err)
  } finally {
    saving.value = false
  }
}

/**
 * 弹窗内键盘：`⌘/Ctrl + Enter` 提交（正文多行输入下 Enter 是换行，不能抢）。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
    event.preventDefault()
    submit()
  }
}

/**
 * `Esc` 关闭。App.vue 的全局 Esc 只管确认框/搜索，弹窗要自己收。
 * @param {KeyboardEvent} event 键盘事件
 */
function onEscape(event) {
  if (event.key !== 'Escape') return
  event.preventDefault()
  close()
}

watch(
  () => props.open,
  (open) => {
    if (open) window.addEventListener('keydown', onEscape)
    else window.removeEventListener('keydown', onEscape)
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onEscape)
})
</script>

<template>
  <Modal
    :open="open"
    title="新建笔记"
    ok-label="创建"
    :ok-disabled="saving"
    @close="close"
    @ok="submit"
  >
    <div class="note-compose" @keydown="onKeydown">
      <label class="field">
        <span class="field__label">标题</span>
        <span class="field__row">
          <input
            ref="titleInput"
            v-model="title"
            class="field__input"
            type="text"
            maxlength="100"
            placeholder="例如：周会纪要 · 10月18日"
          />
        </span>
      </label>

      <label class="field">
        <span class="field__label">正文</span>
        <span class="field__row field__row--area">
          <textarea
            v-model="content"
            class="field__input"
            rows="6"
            placeholder="支持 Markdown：`# 标题`、`- [ ] 待办`、```代码块```"
          />
        </span>
      </label>

      <div class="field note-compose__tags">
        <span class="field__label">标签</span>
        <div v-if="selected.length" class="note-compose__picked">
          <span v-for="name in selected" :key="name" class="chip chip--active note-compose__picked-chip">
            {{ name }}
            <button
              type="button"
              class="note-compose__remove"
              :aria-label="`取消「${name}」`"
              @click="deselect(name)"
            >
              <Icon name="x" :size="12" />
            </button>
          </span>
        </div>
        <div v-if="availableTags.length" class="note-compose__pickable">
          <button
            v-for="tag in availableTags"
            :key="tag.id"
            type="button"
            class="chip"
            @click="select(tag.name)"
          >
            {{ tag.name }}<span class="chip__count">{{ tag.count }}</span>
          </button>
        </div>
        <span class="field__row">
          <input
            v-model="draftTag"
            class="field__input"
            type="text"
            maxlength="33"
            placeholder="没有合适的？输入新标签名后回车"
            aria-label="新建标签"
            :disabled="saving"
            @keydown.enter.prevent="addDraftTag"
          />
        </span>
        <span class="field__hint">
          一个标签都没选也可以创建，这条笔记会落到「其他」；「其他」不是真标签，不用手填。
        </span>
      </div>

      <p v-if="error" class="field__error">{{ error }}</p>
      <p class="note-compose__hint mono">⌘/Ctrl + Enter 创建 · Esc 关闭</p>
    </div>
  </Modal>
</template>

<style scoped>
.note-compose {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
}

.note-compose__tags {
  gap: var(--space-2, 8px);
}

.note-compose__picked {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

/* 已选标签：沿用 `.chip--active` 的配色，只在内部多一个删除按钮 */
.note-compose__picked-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.note-compose__remove {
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

.note-compose__remove:hover {
  opacity: 1;
}

.note-compose__pickable {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.note-compose__hint {
  margin: 0;
  font-size: var(--text-xs, 11px);
  color: var(--color-text-faint);
}
</style>
