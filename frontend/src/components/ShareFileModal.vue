<script setup>
/**
 * 单文件「分享后可一起编辑」弹窗。
 *
 * 与 `NewShareModal`（空间级、三种模式）的区别：
 * - 只针对**一个文件**，模式固定 `edit`（访客打开链接直接进编辑器）；
 * - 生成后展示的是**当前站点可打开**的地址（`location.origin/s/{code}`），
 *   而不是后端演示占位域名 `space.zhiyuan.dev`；
 * - 可选提取码，生成后把码一起显示出来，方便转发。
 *
 * 权限仍由后端把关：`POST /api/shares` 带 `node_id` 时要求对该节点有 RESHARE。
 */
import { computed, ref, watch } from 'vue'

import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 节点 id。 */
  nodeId: { type: Number, default: 0 },
  /** 所属共享空间 id（个人空间传 null）。 */
  spaceId: { type: Number, default: null },
  /** 文件名（用于默认标题）。 */
  fileName: { type: String, default: '' },
})

const emit = defineEmits(['close', 'created'])

const toast = useToastStore()

const EXPIRY = [
  { value: 1, label: '1 天' },
  { value: 7, label: '7 天' },
  { value: 30, label: '30 天' },
  { value: 0, label: '永久' },
]

const title = ref('')
const expiresIn = ref(7)
const needCode = ref(false)
const saving = ref(false)
/** 创建成功后的链接（`null` 表示还在填表阶段）。 */
const created = ref(null)

/** 可点击打开的站内地址（不用后端的演示占位域名）。 */
const openUrl = computed(() => (created.value ? `${window.location.origin}/s/${created.value.code}` : ''))

watch(
  () => props.open,
  (open) => {
    if (!open) return
    title.value = props.fileName ? `${props.fileName} · 一起编辑` : ''
    expiresIn.value = 7
    needCode.value = false
    saving.value = false
    created.value = null
  },
)

/** 复制文本（优先 Clipboard API，失败回落到 execCommand）。 */
async function writeClipboard(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const helper = document.createElement('textarea')
      helper.value = text
      document.body.appendChild(helper)
      helper.select()
      document.execCommand('copy')
      document.body.removeChild(helper)
    }
    return true
  } catch (error) {
    return false
  }
}

/** 复制链接。 */
async function copyUrl() {
  if (!openUrl.value) return
  const ok = await writeClipboard(openUrl.value)
  if (ok) toast.success('链接已复制')
  else toast.push({ message: '复制失败，请手动选中链接复制', tone: 'warn' })
}

/** 复制提取码。 */
async function copyCode() {
  const code = created.value && created.value.access_code
  if (!code) return
  const ok = await writeClipboard(code)
  if (ok) toast.success(`提取码已复制：${code}`)
  else toast.push({ message: '复制失败，请手动选中提取码复制', tone: 'warn' })
}

/** 提交创建。 */
async function submit() {
  if (saving.value) return
  saving.value = true
  try {
    const payload = {
      node_id: props.nodeId,
      title: title.value.trim() || (props.fileName ? `${props.fileName} · 一起编辑` : '文件 · 一起编辑'),
      mode: 'edit',
      expires_in: expiresIn.value,
      need_code: needCode.value,
    }
    if (props.spaceId) payload.space_id = props.spaceId
    const data = await spacesApi.createShare(payload)
    created.value = data.share
    emit('created', data.share)
  } catch (error) {
    toast.error(error)
  } finally {
    saving.value = false
  }
}

/** 弹窗主按钮：未创建 → 生成；已创建 → 完成并关闭。 */
function onOk() {
  if (created.value) {
    emit('close')
    return
  }
  submit()
}
</script>

<template>
  <Modal
    :open="open"
    :title="created ? '链接已生成' : '分享后一起编辑'"
    :ok-label="created ? '完成' : '生成链接'"
    :ok-disabled="saving"
    @close="emit('close')"
    @ok="onOk"
  >
    <div v-if="created" class="share-file">
      <p class="share-file__hint meta">
        把这个链接发给对方，打开即可直接编辑「{{ fileName || created.title }}」；保存会立即覆盖原文件。
      </p>

      <div class="share-file__url">
        <a class="mono share-file__link" :href="openUrl" target="_blank" rel="noopener">
          {{ openUrl }}
        </a>
        <button type="button" class="btn btn--ghost btn--sm" @click="copyUrl">复制链接</button>
      </div>

      <div v-if="created.need_code && created.access_code" class="share-file__code">
        <span class="share-file__code-label">提取码</span>
        <span class="mono share-file__code-value">{{ created.access_code }}</span>
        <button type="button" class="btn btn--ghost btn--sm" @click="copyCode">复制提取码</button>
      </div>

      <p class="share-file__note meta">
        {{ created.expiry_text }} · 访客无需登录，凭链接即可编辑
      </p>
    </div>

    <div v-else class="share-file">
      <label class="field">
        <span class="field__label">链接标题</span>
        <span class="field__row">
          <input v-model="title" class="field__input" type="text" maxlength="120" />
        </span>
      </label>

      <p class="share-file__scope meta">
        <Icon name="pencil" :size="13" />
        访客权限固定为「可在线编辑」，包括修改并保存覆盖原文件。
      </p>

      <label class="field">
        <span class="field__label">有效期</span>
        <span class="field__row">
          <select v-model.number="expiresIn" class="select">
            <option v-for="item in EXPIRY" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </span>
      </label>

      <label class="share-file__switch">
        <input v-model="needCode" class="checkbox" type="checkbox" />
        <span>
          需要提取码
          <span class="meta">打开后自动生成 4 位数字，生成页会显示给你</span>
        </span>
      </label>
    </div>
  </Modal>
</template>

<style scoped>
.share-file {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
}

.share-file__url {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  padding: var(--space-2, 8px) var(--space-3, 12px);
  border-radius: var(--radius-control, 10px);
  background: var(--color-surface-2);
}

.share-file__link {
  flex: 1;
  min-width: 0;
  color: var(--color-text);
  font-size: var(--text-sm, 13px);
  text-decoration: none;
  overflow-wrap: anywhere;
  border-bottom: 1px solid transparent;
}

.share-file__link:hover {
  color: var(--color-moss-strong);
  border-bottom-color: var(--color-moss);
}

.share-file__code {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  padding: var(--space-1, 4px) var(--space-3, 12px);
  border-radius: var(--radius-control, 10px);
  background: var(--color-success-bg);
}

.share-file__code-label {
  font-size: var(--text-xs, 11px);
  color: var(--color-text-muted);
}

.share-file__code-value {
  flex: 1;
  min-width: 0;
  font-size: var(--text-body, 15px);
  letter-spacing: 0.16em;
  color: var(--color-success);
}

.share-file__scope {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
}

.share-file__switch {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  cursor: pointer;
  font-size: var(--text-sm, 13px);
}

.share-file__switch .meta {
  display: block;
  font-size: var(--text-xs, 11px);
}
</style>
