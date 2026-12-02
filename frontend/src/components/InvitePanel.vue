<script setup>
/**
 * 邀请码面板（替代原来的"团队目录与邀请邮件服务"占位层）。
 *
 * 不发邮件、不接入企业目录：生成一个带角色/有效期/次数的**邀请码**，
 * 对方在「加入空间」里粘贴该码就成为成员，立刻能操作空间里的文件。
 * 后端仍会回传 `url`（`/join/<code>`，分享链接与直链都用它），
 * 但界面只展示**码本身**——短、可口头传递、复制不会带域名。
 */
import { ref, watch } from 'vue'

import EditInviteModal from '@/components/EditInviteModal.vue'
import Icon from '@/components/Icon.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const props = defineProps({
  /** 空间 id。 */
  spaceId: { type: Number, required: true },
  /** 是否有权生成/停用（`MANAGE_MEMBERS`）。 */
  canManage: { type: Boolean, default: false },
})

const toast = useToastStore()
const ui = useUiStore()

const ROLES = [
  { value: 'viewer', label: '只读' },
  { value: 'editor', label: '可编辑' },
  { value: 'admin', label: '管理员' },
]

const EXPIRY = [
  { value: 1, label: '1 天' },
  { value: 7, label: '7 天' },
  { value: 30, label: '30 天' },
  { value: 0, label: '永久' },
]

const USES = [
  { value: 1, label: '仅 1 次' },
  { value: 10, label: '10 次' },
  { value: 0, label: '不限次数' },
]

const invites = ref([])
const loading = ref(false)
const creating = ref(false)
const form = ref({ role: 'editor', expiresIn: 7, maxUses: 0 })
const fresh = ref(null)
/** 正在编辑的那条邀请（`null` = 弹窗没开）。 */
const editingInvite = ref(null)
const editOpen = ref(false)

/** 拉取邀请列表。 */
async function load() {
  if (!props.canManage) return
  loading.value = true
  try {
    const data = await spacesApi.listInvites(props.spaceId)
    invites.value = data.invites || []
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

watch(() => [props.spaceId, props.canManage], load, { immediate: true })

/** 生成新邀请。 */
async function create() {
  creating.value = true
  try {
    const data = await spacesApi.createInvite(props.spaceId, {
      role: form.value.role,
      expires_in_days: form.value.expiresIn,
      max_uses: form.value.maxUses || null,
    })
    invites.value = [data.invite, ...invites.value]
    fresh.value = data.invite
    toast.success('邀请码已生成')
  } catch (error) {
    toast.error(error)
  } finally {
    creating.value = false
  }
}

/**
 * 写系统剪贴板：优先 Clipboard API，非安全上下文（HTTP）下回落到 execCommand。
 * @param {string} text 要复制的文本
 * @returns {Promise<boolean>} 是否成功
 */
async function writeClipboard(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch (error) {
      // HTTP 或权限被拒，继续走兼容方案
    }
  }
  try {
    const helper = document.createElement('textarea')
    helper.value = text
    helper.setAttribute('readonly', '')
    helper.style.position = 'fixed'
    helper.style.opacity = '0'
    document.body.appendChild(helper)
    helper.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(helper)
    return ok
  } catch (error) {
    return false
  }
}

/**
 * 复制**邀请码本身**（不是 `/join/<code>` 链接）。
 *
 * 只复制码：对方在「加入空间」里粘贴即可，链形态既长又容易被聊天软件截断；
 * 码是**大小写精确**的，导出/展示一律原样，不做任何大小写转换。
 * @param {object} invite 邀请
 */
async function copy(invite) {
  const code = invite.code
  if (await writeClipboard(code)) {
    toast.success(`邀请码已复制：${code}`)
  } else {
    toast.push({ message: `复制失败，请手动复制邀请码：${code}`, tone: 'warn' })
  }
}

/**
 * 启用 / 停用。
 * @param {object} invite 邀请
 */
async function toggle(invite) {
  const next = invite.status === 'active' ? 'disabled' : 'active'
  try {
    const data = await spacesApi.setInviteStatus(invite.id, next)
    const row = invites.value.find((item) => item.id === invite.id)
    if (row) Object.assign(row, data.invite)
    toast.success(next === 'active' ? '邀请已启用' : '邀请已停用')
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 打开「编辑邀请码」弹窗。
 * @param {object} invite 邀请
 */
function openEdit(invite) {
  editingInvite.value = invite
  editOpen.value = true
}

/** 编辑保存成功：弹窗已把新值写回那一行，这里只负责提示。 */
function onInviteChanged() {
  toast.success('邀请码已更新')
}

/**
 * 删除邀请码（不可恢复，但已经加入的成员不受影响）。
 * @param {object} invite 邀请
 */
async function remove(invite) {
  const accepted = await ui.ask({
    title: `删除邀请码 ${invite.code}？`,
    desc: '删除后这个码立即失效，已经用它加入的人不受影响。',
    okLabel: '删除',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await spacesApi.deleteInvite(invite.id)
    invites.value = invites.value.filter((item) => item.id !== invite.id)
    // 「刚生成」那张高亮条如果正是被删的这条，得一起收掉，否则会成为幽灵卡片
    if (fresh.value && fresh.value.id === invite.id) fresh.value = null
    toast.success('邀请码已删除')
  } catch (error) {
    toast.error(error)
  }
}
</script>

<template>
  <section class="invite-panel">
    <div v-if="!canManage" class="invite-empty">
      <Icon name="lock" :size="18" />
      <p class="meta">只有空间管理员或所有者可以生成邀请码。</p>
    </div>

    <template v-else>
      <div class="invite-form">
        <div class="field">
          <span class="field__label">加入后的角色</span>
          <div class="segmented">
            <button
              v-for="item in ROLES"
              :key="item.value"
              type="button"
              class="segmented__item"
              :class="{ 'segmented__item--active': form.role === item.value }"
              @click="form.role = item.value"
            >
              {{ item.label }}
            </button>
          </div>
        </div>

        <label class="field">
          <span class="field__label">有效期</span>
          <span class="field__row">
            <select v-model.number="form.expiresIn" class="select">
              <option v-for="item in EXPIRY" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </span>
        </label>

        <label class="field">
          <span class="field__label">可加入人数</span>
          <span class="field__row">
            <select v-model.number="form.maxUses" class="select">
              <option v-for="item in USES" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </span>
        </label>

        <button type="button" class="btn btn--primary" :disabled="creating" @click="create">
          <Icon name="link" :size="16" />生成邀请码
        </button>
      </div>

      <div v-if="fresh" class="invite-fresh">
        <p class="invite-fresh__title">邀请码已生成（{{ fresh.role_label }} · {{ fresh.expiry_text }}）</p>
        <code class="invite-fresh__url mono">{{ fresh.code }}</code>
        <button type="button" class="btn btn--ghost btn--sm" @click="copy(fresh)">复制邀请码</button>
        <p class="meta invite-fresh__hint">对方在「加入空间」里粘贴此码即可。</p>
      </div>

      <ul v-if="invites.length" class="invite-list">
        <li v-for="invite in invites" :key="invite.id" class="invite-item">
          <div class="invite-item__main">
            <code class="invite-item__code mono">{{ invite.code }}</code>
            <span class="meta">
              {{ invite.role_label }} · {{ invite.expiry_text }} · {{ invite.uses_text }}
            </span>
          </div>
          <span
            class="badge"
            :class="invite.status === 'active' ? 'badge--moss' : 'badge--muted'"
          >
            {{ invite.status_text }}
          </span>
          <button
            type="button"
            class="btn btn--quiet btn--sm"
            :aria-label="`复制邀请码 ${invite.code}`"
            @click="copy(invite)"
          >
            复制邀请码
          </button>
          <button
            type="button"
            class="btn btn--quiet btn--sm"
            :aria-label="`编辑邀请码 ${invite.code}`"
            @click="openEdit(invite)"
          >
            编辑
          </button>
          <button
            type="button"
            class="btn btn--quiet btn--sm invite-item__danger"
            :aria-label="`删除邀请码 ${invite.code}`"
            @click="remove(invite)"
          >
            删除
          </button>
          <button
            type="button"
            class="btn btn--ghost btn--sm"
            :aria-label="`${invite.status === 'active' ? '停用' : '启用'}邀请码 ${invite.code}`"
            @click="toggle(invite)"
          >
            {{ invite.status === 'active' ? '停用' : '启用' }}
          </button>
        </li>
      </ul>

      <p v-else-if="!loading" class="meta">
        还没有邀请码。生成一个发给对方，他在「加入空间」里粘贴后就能加入。
      </p>
    </template>

    <EditInviteModal
      :open="editOpen"
      :invite="editingInvite"
      @close="editOpen = false"
      @changed="onInviteChanged"
    />
  </section>
</template>

<style scoped>
.invite-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.invite-empty {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--muted, #5c6370);
}

.invite-form {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  align-items: end;
}

.invite-fresh {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--moss-soft, rgba(61, 138, 90, 0.1));
  flex-wrap: wrap;
}

.invite-fresh__title {
  font-size: var(--text-sm, 13px);
}

.invite-fresh__url {
  font-family: var(--font-mono, monospace);
  font-size: 15px;
  font-weight: 600;
  /* 邀请码是"要照着手抄/对比"的串：字距拉开，避免 l/1/0/O 看混 */
  letter-spacing: 0.16em;
  word-break: break-all;
}

.invite-fresh__hint {
  flex: 1 0 100%;
}

.invite-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.invite-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  border-top: 1px solid var(--line, #e6e7ea);
  flex-wrap: wrap;
}

.invite-item__main {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 180px;
}

.invite-item__code {
  font-family: var(--font-mono, monospace);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.12em;
  word-break: break-all;
}

/* 「删除」紧挨着「停用」，用颜色而不是位置区分后果轻重 */
.invite-item__danger {
  color: var(--color-danger);
}
</style>
