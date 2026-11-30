<script setup>
/**
 * 标签管理器（R2-②）。
 *
 * 三个动作各自的口径（与后端契约一一对应）：
 * - **新建**：`POST /api/tags` 是**幂等**的（200 + `created:false`），不是 409。
 *   `created:false` 时提示「已有同名标签，已为你选中」并把那一行高亮，不弹错误。
 * - **改名**：`PATCH /api/tags/{id}`；`note_tag` 一行都不动，引用它的笔记自动跟着改名。
 *   冲突（`lower()` 撞上另一个标签）→ 409，红字原样展示后端文案，**不做自动合并**。
 * - **删除**：`affected_notes` / `orphan_notes` 只有**删完**返回体里才有，
 *   所以先用 `tags` prop 里的 `count` 做第一层提示，`DELETE` 返回后再用精确数字
 *   在提示条里补一句（「11 篇仍保留其他标签」/「3 篇已归入「其他」」）。
 *
 * 422 文案（保留名 / 超长 / 空名）一律**原样展示**，不在前端改写措辞——
 * 规范化规则只有后端一份（§3.2），前端复述一遍迟早会漂移。
 */
import { computed, nextTick, ref, watch } from 'vue'

import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import * as notesApi from '@/api/notes'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 标签来源（父层 `GET /api/tags` 的 `items`，含 `count = 0` 的空标签）。 */
  tags: { type: Array, default: () => [] },
})

const emit = defineEmits(['close', 'changed'])

const toast = useToastStore()
const ui = useUiStore()

/** 新建输入框。 */
const draft = ref('')
/** 正在改名的标签 id（`null` = 没有行处于编辑态）。 */
const renamingId = ref(null)
/** 改名输入框的草稿。 */
const renameDraft = ref('')
/** 行内红字（422 / 409 的后端原文）。 */
const error = ref('')
/** 请求进行中（防重复提交）。 */
const busy = ref(false)
/** 刚被"选中"的标签 id（`created:false` 时高亮一下，让人知道为什么没新建成功）。 */
const hotId = ref(null)

const renameInput = ref(null)
const newInput = ref(null)

/** 按 count 降序、同 count 按名字升序——与 `GET /api/tags` 顺序一致且不依赖父层已排序。 */
const rows = computed(() =>
  [...props.tags].sort((a, b) => (b.count || 0) - (a.count || 0) || String(a.name).localeCompare(String(b.name), 'zh')),
)

/** 打开时清空全部临时状态（避免上次的报错留到下次）。 */
watch(
  () => props.open,
  (open) => {
    if (!open) return
    draft.value = ''
    renamingId.value = null
    renameDraft.value = ''
    error.value = ''
    busy.value = false
    hotId.value = null
    nextTick(() => {
      if (newInput.value) newInput.value.focus()
    })
  },
)

/** 关闭弹窗。 */
function close() {
  emit('close')
}

/**
 * 提示"已有同名标签，已为你选中"并高亮那一行。
 * @param {string} name 标签名
 */
function flashExisting(name) {
  const hit = props.tags.find((tag) => String(tag.name).toLowerCase() === String(name).toLowerCase())
  hotId.value = hit ? hit.id : null
  toast.push({ message: '已有同名标签，已为你选中', tone: 'warn' })
  if (hit) {
    window.setTimeout(() => {
      if (hotId.value === hit.id) hotId.value = null
    }, 2000)
  }
}

/** 新建标签（幂等；`created:false` 视为"选中已存在的那个"）。 */
async function createTag() {
  const name = draft.value.trim()
  if (!name || busy.value) return
  error.value = ''
  busy.value = true
  try {
    const data = await notesApi.createTag(name)
    draft.value = ''
    if (data.created) {
      toast.success(`已新建标签「${data.tag.name}」`)
      emit('changed')
    } else {
      flashExisting(data.tag.name)
    }
    nextTick(() => {
      if (newInput.value) newInput.value.focus()
    })
  } catch (err) {
    // 422（保留名 / 超长 / 空名）：后端文案原样留在行内，不吞进 toast
    error.value = err && err.message ? String(err.message) : '新建标签失败'
  } finally {
    busy.value = false
  }
}

/**
 * 函数式 `ref`：改名输入框渲染在 `v-for` 里，用字符串 ref 会变成数组，故单独绑定。
 * @param {HTMLInputElement|null} el 元素
 */
function bindRenameInput(el) {
  renameInput.value = el
}

/**
 * 进入某一行的改名态。
 * @param {{id: number, name: string}} tag 标签
 */
function startRename(tag) {
  error.value = ''
  renamingId.value = tag.id
  renameDraft.value = tag.name
  nextTick(() => {
    if (renameInput.value) {
      renameInput.value.focus()
      renameInput.value.select()
    }
  })
}

/** 退出改名态（不发请求）。 */
function cancelRename() {
  renamingId.value = null
  renameDraft.value = ''
  error.value = ''
}

/**
 * 提交改名。
 * @param {{id: number, name: string}} tag 原标签
 */
async function submitRename(tag) {
  const name = renameDraft.value.trim()
  if (!name || busy.value) return
  if (name === tag.name) {
    cancelRename()
    return
  }
  error.value = ''
  busy.value = true
  try {
    const data = await notesApi.renameTag(tag.id, name)
    cancelRename()
    if (data.tag.name === tag.name) {
      // 只是大小写变化：后端 `renamed:false`，界面上看不出"改了"，就不再吹一次
      toast.success(`标签名已更新为「${data.tag.name}」`)
    } else {
      toast.success(`「${tag.name}」已改名为「${data.tag.name}」`)
    }
    emit('changed')
  } catch (err) {
    // 409 冲突 / 422 非法：后端原文（例如「已有同名标签「例会」」）留在行内
    error.value = err && err.message ? String(err.message) : '改名失败'
  } finally {
    busy.value = false
  }
}

/**
 * 删除标签：先按 `count` 给一次确认，删完再用返回体里的精确数字补一句提示。
 * @param {{id: number, name: string, count: number}} tag 标签
 */
async function remove(tag) {
  if (busy.value) return
  error.value = ''
  const accepted = await ui.ask({
    title: `删除标签「${tag.name}」？`,
    desc: tag.count
      ? `该标签下有 ${tag.count} 篇笔记，删除后笔记本身不会丢，只是不再带这个标签。`
      : '这个标签还没有挂任何笔记，删除后不可恢复。',
    okLabel: '删除标签',
    tone: 'danger',
  })
  if (!accepted) return

  busy.value = true
  try {
    const data = await notesApi.deleteTag(tag.id)
    if (data.orphan_notes > 0) {
      toast.warn(
        `已删除「${data.tag.name}」，${data.orphan_notes} 篇笔记已归入「其他」`,
        { timeout: 3600 },
      )
    } else if (data.affected_notes > 0) {
      toast.success(`已删除「${data.tag.name}」，${data.affected_notes} 篇笔记仍保留其他标签`)
    } else {
      toast.success(`已删除「${data.tag.name}」`)
    }
    emit('changed')
  } catch (err) {
    error.value = err && err.message ? String(err.message) : '删除标签失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Modal
    :open="open"
    title="管理标签"
    ok-label="完成"
    :ok-disabled="busy"
    @close="close"
    @ok="close"
  >
    <form class="tag-mgr__new" @submit.prevent="createTag">
      <input
        ref="newInput"
        v-model="draft"
        class="field__input"
        type="text"
        maxlength="32"
        placeholder="新标签名，例如：复盘"
        aria-label="新标签名"
        :disabled="busy"
      />
      <button type="submit" class="btn btn--primary btn--sm" :disabled="busy || !draft.trim()">
        <Icon name="plus" :size="14" />新建
      </button>
    </form>

    <p v-if="error" class="field__error">{{ error }}</p>

    <p class="tag-mgr__hint">
      数字是带这个标签的笔记数（不含回收站），一篇笔记可以同时属于多个标签。
    </p>

    <ul v-if="rows.length" class="tag-mgr__list">
      <li
        v-for="tag in rows"
        :key="tag.id"
        class="tag-mgr__row"
        :class="{ 'tag-mgr__row--hot': hotId === tag.id }"
      >
        <template v-if="renamingId === tag.id">
          <input
            :ref="bindRenameInput"
            v-model="renameDraft"
            class="field__input tag-mgr__rename"
            type="text"
            maxlength="32"
            aria-label="新的标签名"
            :disabled="busy"
            @keydown.enter.prevent="submitRename(tag)"
            @keydown.esc.prevent.stop="cancelRename"
          />
          <button type="button" class="btn btn--primary btn--sm" :disabled="busy" @click="submitRename(tag)">
            保存
          </button>
          <button type="button" class="btn btn--quiet btn--sm" :disabled="busy" @click="cancelRename">
            取消
          </button>
        </template>
        <template v-else>
          <span class="tag-mgr__name truncate">{{ tag.name }}</span>
          <span class="tag-mgr__count mono">{{ tag.count }} 篇</span>
          <button
            type="button"
            class="btn btn--quiet btn--icon"
            :aria-label="`改名「${tag.name}」`"
            :disabled="busy"
            @click="startRename(tag)"
          >
            <Icon name="pencil" :size="14" />
          </button>
          <button
            type="button"
            class="btn btn--quiet btn--icon"
            :aria-label="`删除「${tag.name}」`"
            :disabled="busy"
            @click="remove(tag)"
          >
            <Icon name="trash" :size="14" />
          </button>
        </template>
      </li>
    </ul>

    <EmptyState
      v-else
      title="还没有标签"
      hint="新建笔记时可以直接建标签，也可以在上面输入一个"
      icon="filter"
    />
  </Modal>
</template>

<style scoped>
.tag-mgr__new {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
}

.tag-mgr__new .field__input {
  flex: 1 1 auto;
  min-width: 0;
}

.tag-mgr__hint {
  margin: 0;
  font-size: var(--text-xs, 11px);
  color: var(--color-text-faint);
}

.tag-mgr__list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 320px;
  overflow-y: auto;
  margin: 0;
  padding: 0;
  list-style: none;
}

.tag-mgr__row {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  padding: 6px 8px;
  border-radius: var(--radius-control, 10px);
  border: 1px solid transparent;
}

.tag-mgr__row:hover {
  background: var(--color-surface-2);
}

/* `created:false` 时把"已存在的那个"标出来，解释为什么没产生新行 */
.tag-mgr__row--hot {
  background: var(--color-success-bg);
  border-color: var(--color-moss);
}

.tag-mgr__name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: var(--text-sm, 13px);
  color: var(--color-text);
}

.tag-mgr__count {
  flex: 0 0 auto;
  font-size: var(--text-xs, 11px);
  color: var(--color-text-faint);
}

.tag-mgr__rename {
  flex: 1 1 auto;
  min-width: 0;
}
</style>
