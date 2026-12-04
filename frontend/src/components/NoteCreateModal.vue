<script setup>
/**
 * 新建笔记弹窗（R2-③）。
 *
 * 与旧的"点一下直接 POST 一篇无标题笔记"相比，这里多了三件事：
 * 1. **先建后编**：弹窗只收标题，创建后跳到详情页写正文；
 * 2. **标签选择树**：`tags` 取父层 `GET /api/tags` 的 `items`（含 `count = 0` 的新标签），
 *    根节点「全部标签」支持全选 / 半选；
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
/** 已选标签名（存名字而不是 id：`POST /api/notes` 收的就是名字数组）。 */
const selected = ref([])
/** 现场新建标签的输入框。 */
const draftTag = ref('')
/** 是否展开“新建标签”输入。 */
const draftOpen = ref(false)
const saving = ref(false)
/** 弹窗内红字（本地校验 / 后端 422 原文）。 */
const error = ref('')

const titleInput = ref(null)
const draftInput = ref(null)

/** 可选的标签（排除已选，避免重复选择）。 */
const availableTags = computed(() => {
  const chosen = new Set(selected.value.map((name) => String(name).toLowerCase()))
  return props.tags.filter((tag) => !chosen.has(String(tag.name).toLowerCase()))
})

/** 选中一个标签名（大小写不敏感去重）。 */
function select(name) {
  const key = String(name).toLowerCase()
  if (selected.value.some((item) => String(item).toLowerCase() === key)) return
  selected.value = [...selected.value, name]
}

/** 从下拉框选择标签：选完把 select 复位到占位项。 */
function pickTag(event) {
  const name = event.target.value
  if (!name) return
  select(name)
  event.target.value = ''
}

/** 移除已选标签。 */
function removeTag(name) {
  const key = String(name).toLowerCase()
  selected.value = selected.value.filter((item) => String(item).toLowerCase() !== key)
}

/** 展开“新建标签”输入并聚焦。 */
async function startDraftTag() {
  draftOpen.value = true
  await nextTick()
  if (draftInput.value) draftInput.value.focus()
}

/** 收起“新建标签”输入。 */
function cancelDraftTag() {
  draftOpen.value = false
  draftTag.value = ''
  error.value = ''
}

/** 打开时重置表单并聚焦标题。 */
watch(
  () => props.open,
  (open) => {
    if (!open) return
    title.value = ''
    selected.value = []
    draftTag.value = ''
    draftOpen.value = false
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
    draftOpen.value = false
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
    const payload = { title: clean }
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
 * 弹窗内键盘：`⌘/Ctrl + Enter` 提交；标签输入框的 Enter 由自身拦截用于新建标签。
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
  // 新建标签输入展开时，先收输入，不关整个弹窗
  if (draftOpen.value) {
    cancelDraftTag()
    return
  }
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

      <div class="field note-compose__tags">
        <span class="field__label">标签</span>

        <div v-if="selected.length" class="note-compose__picked">
          <span v-for="name in selected" :key="name" class="chip chip--active note-compose__picked-chip">
            {{ name }}
            <button
              type="button"
              class="note-compose__remove"
              :aria-label="`取消「${name}」`"
              @click="removeTag(name)"
            >
              <Icon name="x" :size="12" />
            </button>
          </span>
        </div>

        <select class="select" :disabled="saving" aria-label="添加标签" @change="pickTag">
          <option value="" hidden>选择标签</option>
          <option v-for="tag in availableTags" :key="tag.id" :value="tag.name">{{ tag.name }}</option>
        </select>

        <div v-if="draftOpen" class="tag-inline-create">
          <input
            ref="draftInput"
            v-model="draftTag"
            class="tag-inline-create__input"
            type="text"
            maxlength="33"
            placeholder="输入新标签名，回车创建"
            aria-label="新建标签"
            :disabled="saving"
            @keydown.enter.prevent="addDraftTag"
            @keydown.esc.stop.prevent="cancelDraftTag"
          />
          <button type="button" class="tag-inline-create__ok" aria-label="创建标签" @click="addDraftTag">
            <Icon name="check" :size="14" />
          </button>
          <button
            type="button"
            class="tag-inline-create__cancel"
            aria-label="取消新建标签"
            @click="cancelDraftTag"
          >
            <Icon name="x" :size="14" />
          </button>
        </div>
        <button v-else type="button" class="tag-inline-create__trigger" @click="startDraftTag">
          <Icon name="plus" :size="12" />
          新建标签
        </button>

        <span class="field__hint">
          从下拉框选择已有标签，或新建标签；一个都不选也可以创建，笔记会落到「其他」。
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

.tag-inline-create {
  display: flex;
  align-items: center;
  gap: 6px;
}

.tag-inline-create__input {
  flex: 1;
  min-width: 0;
  height: 34px;
  padding: 0 2px;
  border: 0;
  border-bottom: 1px dashed var(--color-border-strong);
  background: transparent;
  outline: none;
  color: var(--color-text);
  font: inherit;
  font-size: var(--text-sm);
}

.tag-inline-create__input:focus {
  border-bottom-color: var(--color-text);
}

.tag-inline-create__input::placeholder {
  color: var(--color-text-faint);
}

.tag-inline-create__ok,
.tag-inline-create__cancel {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--color-text-muted);
  cursor: pointer;
}

.tag-inline-create__ok:hover {
  background: var(--color-ink);
  color: var(--color-surface);
}

.tag-inline-create__cancel:hover {
  background: var(--color-surface-2);
  color: var(--color-text);
}

.tag-inline-create__trigger {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  gap: 4px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--color-text-muted);
  font: inherit;
  font-size: var(--text-xs, 11px);
  cursor: pointer;
}

.tag-inline-create__trigger:hover {
  color: var(--color-text);
}

.note-compose__hint {
  margin: 0;
  font-size: var(--text-xs, 11px);
  color: var(--color-text-faint);
}
</style>
