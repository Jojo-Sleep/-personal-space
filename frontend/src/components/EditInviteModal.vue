<script setup>
/**
 * 编辑邀请码：加入后的角色 / 有效期 / 可加入人数。
 *
 * 三个"坑"决定了这个弹窗的写法：
 * - **只发真的改过的字段**：后端省略即不改，所以"打开弹窗、什么都不改、
 *   直接保存"不会顺手把过期时间往后推、也不会把已用次数清零。
 * - **有效期没有原始天数**：`/api/invites` 只回 `expires_at`（ISO）与
 *   `expiry_text`（"7 天后失效"），所以回填只能反推——拿剩余天数与
 *   1 / 7 / 30 比距离，取最近的一档；`null` 就是「永久」。
 * - **次数可能是任意值**：列表里能出现 5 次、20 次这种非预设值，
 *   下拉里必须额外补一个 `<option>`，否则打开弹窗就会把它悄悄改成 10 次。
 *
 * 保存成功后由本组件 `Object.assign` 回那一行（父层的列表与"刚生成"卡片
 * 是同一个对象引用，会一起刷新），再 `emit('changed')` 让父层提示。
 */
import { ref, watch } from 'vue'

import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'

/** 加入后的角色（与 `app/api/space.py` 的 `ROLE_OPTIONS` 同源）。 */
const ROLES = [
  { value: 'viewer', label: '只读' },
  { value: 'editor', label: '可编辑' },
  { value: 'admin', label: '管理员' },
]

/** 有效期四选一，`0` = 永久，其余单位是天。 */
const EXPIRY_OPTIONS = [
  { value: 1, label: '1 天' },
  { value: 7, label: '7 天' },
  { value: 30, label: '30 天' },
  { value: 0, label: '永久' },
]

/** 可加入人数，`0` = 不限（提交时转成 `null`）。 */
const USE_OPTIONS = [
  { value: 1, label: '仅 1 次' },
  { value: 10, label: '10 次' },
  { value: 0, label: '不限次数' },
]

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 待编辑的邀请（`GET /api/spaces/{id}/invites` 的 `invites[i]`）。 */
  invite: { type: Object, default: null },
})

const emit = defineEmits(['close', 'changed'])

const role = ref('editor')
const expiry = ref(7)
const maxUses = ref(0)
/** 打开时的基准值：提交时逐项比较，一样就不发。 */
const initial = ref({ role: 'editor', expiry: 7, maxUses: 0 })
/** 非 1 / 10 的自定义次数，需要在 select 里补一项才不会被改写。 */
const customUses = ref(null)
const saving = ref(false)
/** 行内红字（后端原文）。 */
const error = ref('')

/**
 * 由 `expires_at` 反推最接近的有效期档位。
 * @param {string|null} expiresAt ISO 时间；`null` 表示永久有效
 * @returns {number} `1` | `7` | `30` | `0`（永久）
 */
function closestExpiry(expiresAt) {
  if (!expiresAt) return 0
  const target = new Date(expiresAt).getTime()
  if (!Number.isFinite(target)) return 0
  const leftDays = (target - Date.now()) / 86400000
  let best = 1
  let bestDelta = Math.abs(leftDays - best)
  for (const days of [7, 30]) {
    const delta = Math.abs(leftDays - days)
    if (delta < bestDelta) {
      best = days
      bestDelta = delta
    }
  }
  return best
}

/** 打开时按邀请回填（并记下基准值）。 */
watch(
  () => props.open,
  (open) => {
    if (!open) return
    const row = props.invite
    const backfillExpiry = closestExpiry(row ? row.expires_at : null)
    const backfillUses = row && row.max_uses != null ? Number(row.max_uses) : 0
    role.value = row && row.role ? row.role : 'editor'
    expiry.value = backfillExpiry
    maxUses.value = backfillUses
    customUses.value =
      backfillUses && backfillUses !== 1 && backfillUses !== 10 ? backfillUses : null
    initial.value = { role: role.value, expiry: backfillExpiry, maxUses: backfillUses }
    saving.value = false
    error.value = ''
  },
)

/** 关闭（保存中不响应，避免半途丢改动）。 */
function close() {
  if (saving.value) return
  emit('close')
}

/** 保存：只把改过的字段发出去；一项没改就直接关，不发空请求。 */
async function submit() {
  if (saving.value || !props.invite) return
  const row = props.invite

  const payload = {}
  if (role.value !== initial.value.role) payload.role = role.value
  if (expiry.value !== initial.value.expiry) payload.expires_in_days = expiry.value
  if (maxUses.value !== initial.value.maxUses) payload.max_uses = maxUses.value || null

  if (!Object.keys(payload).length) {
    emit('close')
    return
  }

  error.value = ''
  saving.value = true
  try {
    const data = await spacesApi.updateInvite(row.id, payload)
    if (data && data.invite) Object.assign(row, data.invite)
    emit('changed')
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
    title="编辑邀请码"
    ok-label="保存"
    :ok-disabled="saving"
    @close="close"
    @ok="submit"
  >
    <div v-if="invite" class="edit-invite">
      <div class="edit-invite__code">
        <span class="field__label">邀请码</span>
        <code class="edit-invite__code-value mono">{{ invite.code }}</code>
        <span class="field__hint">码本身不可修改；需要新码请删掉这条重新生成。</span>
      </div>

      <div class="field">
        <span class="field__label">加入后的角色</span>
        <div class="segmented">
          <button
            v-for="item in ROLES"
            :key="item.value"
            type="button"
            class="segmented__item"
            :class="{ 'segmented__item--active': role === item.value }"
            :aria-pressed="role === item.value ? 'true' : 'false'"
            @click="role = item.value"
          >
            {{ item.label }}
          </button>
        </div>
        <span class="field__hint">只影响之后用这个码加入的人，已有成员的角色不变。</span>
      </div>

      <label class="field">
        <span class="field__label">有效期</span>
        <span class="field__row">
          <select v-model.number="expiry" class="select">
            <option v-for="item in EXPIRY_OPTIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </span>
        <span class="field__hint">当前：{{ invite.expiry_text }} · 改动后从保存那一刻重新计算</span>
      </label>

      <label class="field">
        <span class="field__label">可加入人数</span>
        <span class="field__row">
          <select v-model.number="maxUses" class="select">
            <option v-for="item in USE_OPTIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
            <option v-if="customUses" :value="customUses">{{ customUses }} 次</option>
          </select>
        </span>
        <span class="field__hint">当前：{{ invite.uses_text }} · 已用过的人不占改后的额度</span>
      </label>

      <p v-if="error" class="field__error">{{ error }}</p>
    </div>
  </Modal>
</template>

<style scoped>
.edit-invite {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
}

/* 码是只读展示：与列表里的码同一套字距与等宽字体 */
.edit-invite__code {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-2, 8px) var(--space-3, 12px);
  border-radius: var(--radius-control, 10px);
  background: var(--color-surface-2);
}

.edit-invite__code-value {
  font-size: var(--text-body, 15px);
  font-weight: 600;
  letter-spacing: 0.14em;
  word-break: break-all;
}
</style>
