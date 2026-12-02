<script setup>
/**
 * 编辑分享设置（R9）。
 *
 * 关键设计（`docs/13-UI-FIXES-DESIGN.md` §5.3）：
 * - **只发真的改过的字段**：把回填值和当前值逐项比较，一样就不发。这样
 *   「打开弹窗、什么都不改、直接保存」= 一次幂等的 PATCH，不会误把码重置、
 *   也不会把已过期链接顺手续期。
 * - **有效期默认 `keep`**：下拉里第一项是「保持当前（7 天后过期）」，
 *   只有用户主动选了 1/7/30/永久 才会发 `expires_in`。
 * - **重置提取码是独立动作**：勾了「需要提取码」才能点；点完只是把
 *   `regenerate_code` 置 true，真正的换码发生在保存时（后端返回新码）。
 *   勾选时若原本没有码，后端会自动生成，前端只需回显返回值。
 * - 演示数据里 `hw-3k9d` 属于空间 2 却挂在空间 1 的列表上：这种卡
 *   `link.space_id !== spaceId`，弹窗整体只读，避免对着别人的链接做无效修改。
 */
import { computed, nextTick, ref, watch } from 'vue'

import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'

/** 权限选项（与 `app/models/share.py` 的 `MODE_LABELS` 同源）。 */
const MODE_OPTIONS = [
  { value: 'preview', label: '仅预览不可下载' },
  { value: 'download', label: '可下载' },
  { value: 'upload', label: '仅上传（投递箱）' },
  { value: 'edit', label: '可在线编辑' },
]

/** 有效期四选一 + 「保持当前」。`0` = 不限期，其余单位是天。 */
const EXPIRY_OPTIONS = [
  { value: 'keep', label: '保持当前' },
  { value: '0', label: '永久' },
  { value: '1', label: '1 天' },
  { value: '7', label: '7 天' },
  { value: '30', label: '30 天' },
]

const TITLE_MIN = 1
const TITLE_MAX = 120

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 待编辑的链接（`/api/spaces/{id}` 的 `links[i]`），`null` 表示还没选。 */
  link: { type: Object, default: null },
  /** 当前空间 id，用来判断这条链接是不是"别人的演示数据"。 */
  spaceId: { type: Number, default: 0 },
})

const emit = defineEmits(['close', 'saved'])

const title = ref('')
const mode = ref('preview')
const expiry = ref('keep')
const needCode = ref(false)
const regenerate = ref(false)
const saving = ref(false)
/** 行内红字（本地校验或后端原文）。 */
const error = ref('')

const titleInput = ref(null)

/** 链接不属于当前空间 → 只读（演示数据跨空间挂载）。 */
const readOnly = computed(() => {
  const link = props.link
  if (!link || !link.space_id) return false
  return Number(link.space_id) !== Number(props.spaceId)
})

/** 当前是否已持有提取码（决定「重置」按钮的可用性与文案）。 */
const hasCode = computed(() => Boolean(props.link && props.link.access_code))

/** 打开时按链接回填（`expiry` 恒为 `keep`：不主动改有效期）。 */
watch(
  () => props.open,
  (open) => {
    if (!open) return
    const link = props.link
    title.value = link ? String(link.title || '') : ''
    mode.value = link ? String(link.mode || 'preview') : 'preview'
    expiry.value = 'keep'
    needCode.value = Boolean(link && link.need_code)
    regenerate.value = false
    saving.value = false
    error.value = ''
    nextTick(() => {
      if (titleInput.value && !readOnly.value) titleInput.value.focus()
    })
  },
)

/** 关闭（保存中不响应，避免半途丢改动）。 */
function close() {
  if (saving.value) return
  emit('close')
}

/** 点「重置提取码」：只置标志，真正换码在保存时发生。 */
function resetCode() {
  if (!needCode.value) return
  regenerate.value = true
  error.value = ''
}

/**
 * 保存：逐字段比较，只把改过的发出去。
 */
async function submit() {
  if (saving.value || !props.link || readOnly.value) return
  const link = props.link
  const clean = title.value.trim()
  if (clean.length < TITLE_MIN || clean.length > TITLE_MAX) {
    error.value = `标题需 ${TITLE_MIN}–${TITLE_MAX} 个字符`
    return
  }

  const payload = {}
  if (clean !== String(link.title || '')) payload.title = clean
  if (mode.value !== String(link.mode || '')) payload.mode = mode.value
  if (expiry.value !== 'keep') payload.expires_in = Number(expiry.value)
  if (needCode.value !== Boolean(link.need_code)) payload.need_code = needCode.value
  // 「重置」只在需要提取码时有意义；关掉提取码时后端本来就会清空旧码
  if (regenerate.value && needCode.value) payload.regenerate_code = true

  error.value = ''
  saving.value = true
  try {
    // 什么都没改也照发一次空 PATCH：后端「省略即不改」，是幂等的
    const data = await spacesApi.updateShare(link.id, payload)
    emit('saved', data.share)
    emit('close')
  } catch (err) {
    error.value = err && err.message ? String(err.message) : '保存失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Modal
    :open="open"
    title="编辑分享设置"
    ok-label="保存"
    :ok-disabled="saving || readOnly"
    @close="close"
    @ok="submit"
  >
    <div v-if="link" class="edit-share">
      <p v-if="readOnly" class="edit-share__notice">
        <Icon name="lock" :size="13" />
        这条链接属于其他空间（演示数据），只能查看，无法在此修改。
      </p>

      <label class="field">
        <span class="field__label">链接标题</span>
        <span class="field__row">
          <input
            ref="titleInput"
            v-model="title"
            class="field__input"
            type="text"
            maxlength="120"
            :disabled="readOnly"
            placeholder="例如：设计共建 · 只读分享"
          />
        </span>
        <span class="field__hint">访客在分享页顶部看到的标题</span>
      </label>

      <label class="field">
        <span class="field__label">访问权限</span>
        <span class="field__row">
          <select v-model="mode" class="select" :disabled="readOnly">
            <option v-for="item in MODE_OPTIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </span>
      </label>

      <label class="field">
        <span class="field__label">有效期</span>
        <span class="field__row">
          <select v-model="expiry" class="select" :disabled="readOnly">
            <option
              v-for="item in EXPIRY_OPTIONS"
              :key="item.value"
              :value="item.value"
            >
              {{ item.value === 'keep' ? `保持当前（${link.expiry_text}）` : item.label }}
            </option>
          </select>
        </span>
        <span class="field__hint">不选「永久」就从保存那一刻重新计算</span>
      </label>

      <div class="field">
        <span class="field__label">提取码</span>
        <label class="edit-share__switch">
          <input v-model="needCode" type="checkbox" :disabled="readOnly" />
          <span>需要提取码才能访问</span>
        </label>
        <div v-if="needCode" class="edit-share__code">
          <span v-if="hasCode && !regenerate" class="edit-share__code-value mono">
            当前提取码 {{ link.access_code }}
          </span>
          <span v-else-if="regenerate" class="edit-share__code-value edit-share__code-value--new">
            保存后生成新的 4 位码
          </span>
          <span v-else class="edit-share__code-value">保存后自动生成一个 4 位码</span>
          <button
            type="button"
            class="btn btn--quiet btn--sm"
            :disabled="readOnly || regenerate || !hasCode"
            @click="resetCode"
          >
            重置提取码
          </button>
        </div>
        <span class="field__hint">关掉后旧码立即失效；访客再打开时会直接进入内容页。</span>
      </div>

      <p v-if="error" class="field__error">{{ error }}</p>
    </div>
  </Modal>
</template>

<style scoped>
.edit-share {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
}

.edit-share__notice {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: var(--space-2, 8px) var(--space-3, 12px);
  border-radius: var(--radius-control, 10px);
  background: var(--color-warn-bg);
  color: var(--color-warn);
  font-size: var(--text-xs, 11px);
}

.edit-share__switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm, 13px);
  color: var(--color-text);
  cursor: pointer;
}

.edit-share__code {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  padding: var(--space-1, 4px) var(--space-3, 12px);
  border-radius: var(--radius-control, 10px);
  background: var(--color-surface-2);
}

.edit-share__code-value {
  flex: 1;
  min-width: 0;
  font-size: var(--text-xs, 11px);
  color: var(--color-text-muted);
}

.edit-share__code-value--new {
  color: var(--color-warn);
}
</style>
