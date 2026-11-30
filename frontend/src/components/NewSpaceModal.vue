<script setup>
/**
 * 新建共享空间弹窗（替代原来的"演示版说明"占位层）。
 *
 * 后端 `POST /api/spaces` 早已实现：建空间 + 创建者写入 Owner + 配额账本行。
 * 这里只做表单与校验，成功后由父组件决定跳转到新空间。
 */
import { ref, watch } from 'vue'

import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close', 'created'])

const toast = useToastStore()

const QUOTA_OPTIONS = [1, 5, 10, 20, 50]

const name = ref('')
const description = ref('')
const quotaGb = ref(10)
const saving = ref(false)

watch(
  () => props.open,
  (open) => {
    if (!open) return
    name.value = ''
    description.value = ''
    quotaGb.value = 10
    saving.value = false
  },
)

/** 提交新建。 */
async function submit() {
  const clean = name.value.trim()
  if (!clean) {
    toast.push({ message: '请填写空间名称', tone: 'warn' })
    return
  }
  if (clean.length > 64) {
    toast.push({ message: '空间名称最多 64 个字符', tone: 'warn' })
    return
  }
  saving.value = true
  try {
    const data = await spacesApi.createSpace({
      name: clean,
      description: description.value.trim(),
      quota_gb: quotaGb.value,
    })
    toast.success(`空间「${data.name}」已创建`)
    emit('created', data)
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
    title="新建共享空间"
    ok-label="创建"
    :ok-disabled="saving"
    @close="emit('close')"
    @ok="submit"
  >
    <label class="field">
      <span class="field__label">空间名称</span>
      <span class="field__row">
        <input
          v-model="name"
          class="field__input"
          type="text"
          maxlength="64"
          placeholder="例如：产品设计稿"
        />
      </span>
    </label>

    <label class="field">
      <span class="field__label">空间说明</span>
      <!-- `--area`：多行输入要按 rows 撑高，不能用单行输入的 44px 固定高度 -->
      <span class="field__row field__row--area">
        <textarea
          v-model="description"
          class="field__input"
          rows="3"
          maxlength="500"
          placeholder="一句话说明这个空间放什么、谁能用"
        />
      </span>
    </label>

    <label class="field">
      <span class="field__label">空间配额</span>
      <span class="field__row">
        <select v-model.number="quotaGb" class="select">
          <option v-for="size in QUOTA_OPTIONS" :key="size" :value="size">{{ size }} GB</option>
        </select>
      </span>
      <span class="field__hint">创建后不可在界面上改小，请按实际用量选</span>
    </label>

    <p class="meta">创建后你将成为空间所有者，可以上传文件、邀请成员、生成共享链接。</p>
  </Modal>
</template>
