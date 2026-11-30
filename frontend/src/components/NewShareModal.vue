<script setup>
/**
 * 新建共享链接弹窗（替代原来的"分享策略中心"占位层）。
 *
 * 后端 `POST /api/shares` 已实现：`need_code=true` 时自动生成 4 位提取码，
 * `expires_in` 自动算过期时刻。这里只收集选项。
 *
 * 注意：链接是给**匿名访客**看内容的，跟"邀请加入空间"是两件事（见 InvitePanel）。
 */
import { computed, ref, watch } from 'vue'

import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 空间 id。 */
  spaceId: { type: Number, required: true },
  /** 空间名（用于默认标题）。 */
  spaceName: { type: String, default: '' },
})

const emit = defineEmits(['close', 'created'])

const toast = useToastStore()

const MODES = [
  { value: 'preview', label: '仅预览', hint: '访客能看文件名与预览，不能下载' },
  { value: 'download', label: '可下载', hint: '访客能预览并下载' },
  { value: 'upload', label: '仅上传', hint: '投递箱：访客只能上传，看不到别人的文件' },
]

const EXPIRY = [
  { value: 1, label: '1 天' },
  { value: 7, label: '7 天' },
  { value: 30, label: '30 天' },
  { value: 0, label: '永久' },
]

const title = ref('')
const mode = ref('preview')
const expiresIn = ref(7)
const needCode = ref(false)
const saving = ref(false)

/** 当前模式对应的说明。 */
const modeHint = computed(() => MODES.find((item) => item.value === mode.value)?.hint || '')

watch(
  () => props.open,
  (open) => {
    if (!open) return
    title.value = props.spaceName ? `${props.spaceName} · 分享` : ''
    mode.value = 'preview'
    expiresIn.value = 7
    needCode.value = false
    saving.value = false
  },
)

/** 提交创建。 */
async function submit() {
  saving.value = true
  try {
    const data = await spacesApi.createShare({
      space_id: props.spaceId,
      title: title.value.trim() || `${props.spaceName || '空间'} · 分享`,
      mode: mode.value,
      expires_in: expiresIn.value,
      need_code: needCode.value,
    })
    emit('created', data.share)
    emit('close')
  } catch (error) {
    toast.error(error)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Modal
    :open="open"
    title="新建共享链接"
    ok-label="生成链接"
    :ok-disabled="saving"
    @close="emit('close')"
    @ok="submit"
  >
    <label class="field">
      <span class="field__label">链接标题</span>
      <span class="field__row">
        <input v-model="title" class="field__input" type="text" maxlength="120" />
      </span>
    </label>

    <div class="field">
      <span class="field__label">访客权限</span>
      <div class="segmented">
        <button
          v-for="item in MODES"
          :key="item.value"
          type="button"
          class="segmented__item"
          :class="{ 'segmented__item--active': mode === item.value }"
          @click="mode = item.value"
        >
          {{ item.label }}
        </button>
      </div>
      <span class="field__hint">{{ modeHint }}</span>
    </div>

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

    <label class="pref-row">
      <input v-model="needCode" class="checkbox" type="checkbox" />
      <span class="pref-row__text">
        <span>需要提取码</span>
        <span class="meta">打开后系统自动生成 4 位数字，生成页会显示给你</span>
      </span>
    </label>
  </Modal>
</template>

<style scoped>
.pref-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  cursor: pointer;
}

.pref-row__text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--text-sm, 13px);
}
</style>
