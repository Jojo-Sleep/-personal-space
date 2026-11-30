<script setup>
/**
 * 转让空间所有权弹窗。
 *
 * 产品口径是「转让持有权，然后自己退出」：转让成功的那一刻，当前用户就不再是
 * 成员，所以按钮文案直接写成「转让并退出」，不留模糊空间。
 *
 * 候选成员从 `GET /api/spaces/{id}` 现取：列表页的卡片里没有成员名册，
 * 而影子成员（`is_shadow`）本来就不会被列出来 —— 他们无法登录，接不了空间。
 */
import { computed, ref, watch } from 'vue'

import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 目标空间 id。 */
  spaceId: { type: [Number, String], default: 0 },
  /** 目标空间名（提示文案用）。 */
  spaceName: { type: String, default: '' },
})

const emit = defineEmits(['close', 'done'])

const toast = useToastStore()

const members = ref([])
const target = ref(0)
const loading = ref(false)
const saving = ref(false)

/** 可接管空间的候选成员（排除所有者自己）。 */
const candidates = computed(() => members.value.filter((row) => !row.is_owner))

watch(
  () => props.open,
  async (open) => {
    if (!open) return
    target.value = 0
    saving.value = false
    members.value = []
    loading.value = true
    try {
      const data = await spacesApi.spaceDetail(Number(props.spaceId))
      members.value = data.members || []
    } catch (error) {
      toast.error(error)
    } finally {
      loading.value = false
    }
  },
)

/** 提交转让。 */
async function submit() {
  if (!target.value) {
    toast.push({ message: '请先选择接收所有权的成员', tone: 'warn' })
    return
  }
  saving.value = true
  try {
    const data = await spacesApi.transferSpace(Number(props.spaceId), target.value)
    toast.success(`所有权已转给 ${data.owner_name}，你已退出该空间`)
    emit('done', data)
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
    title="转让所有权"
    ok-label="转让并退出"
    :ok-disabled="saving || loading || !target"
    @close="emit('close')"
    @ok="submit"
  >
    <p class="meta">
      转让后<b>{{ spaceName || '该空间' }}</b>归对方所有，你会立即退出、失去访问权限；
      对方可以邀请成员、生成链接，也可以解散空间。
    </p>

    <label class="field">
      <span class="field__label">接收所有权的成员</span>
      <span class="field__row">
        <select v-model.number="target" class="select" :disabled="loading || !candidates.length">
          <option :value="0" disabled>{{ loading ? '正在读取成员…' : '请选择成员' }}</option>
          <option v-for="row in candidates" :key="row.user_id" :value="row.user_id">
            {{ row.display_name }} · {{ row.role_label }}
          </option>
        </select>
      </span>
      <span class="field__hint">只能转给空间里已有的成员，不能转给自己</span>
    </label>

    <p v-if="!loading && !candidates.length" class="meta">
      这个空间还没有其他成员。先在「成员与权限」里邀请一个人加入，再回来转让。
    </p>
  </Modal>
</template>
