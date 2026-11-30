<script setup>
/**
 * 个人资料弹窗。
 *
 * 可改：显示名 / 头像色 / 主题；**不可改**：邮箱、用户名、用户组（后端 `editable` 标记）。
 * 头像色只能从 8 个设计令牌色里选，避免自定义 HEX 把设计系统搞花。
 */
import { ref, watch } from 'vue'

import Modal from '@/components/Modal.vue'
import * as authApi from '@/api/auth'
import { useAuthStore } from '@/stores/auth'
import { useThemeStore } from '@/stores/theme'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])

const auth = useAuthStore()
const theme = useThemeStore()
const toast = useToastStore()

const loading = ref(false)
const saving = ref(false)
const form = ref({ display_name: '', email: '', username: '', group_name: '', avatar_color: '#14161A' })
const colors = ref([])

/** 打开时拉一次最新资料（不信任 store 里的副本）。 */
async function load() {
  loading.value = true
  try {
    const data = await authApi.getMe()
    form.value = {
      display_name: data.user.display_name,
      email: data.user.email,
      username: data.user.username,
      group_name: data.user.group_name || '',
      avatar_color: data.user.avatar_color,
    }
    colors.value = data.avatar_colors || []
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) load()
  },
)

/** 保存（只提交真正改过的字段）。 */
async function submit() {
  const name = form.value.display_name.trim()
  if (!name || name.length > 32) {
    toast.push({ message: '显示名需为 1–32 个字符', tone: 'warn' })
    return
  }
  saving.value = true
  try {
    const data = await authApi.updateMe({
      display_name: name,
      avatar_color: form.value.avatar_color,
    })
    // 外壳上的头像与名字跟着变
    if (auth.user) {
      auth.user.display_name = data.user.display_name
      auth.user.avatar_color = data.user.avatar_color
    }
    toast.success('资料已保存')
    emit('close')
  } catch (error) {
    toast.error(error)
  } finally {
    saving.value = false
  }
}

/**
 * 切换主题（立刻生效 + 落库）。
 * @param {'light'|'dark'} next 目标主题
 */
async function pickTheme(next) {
  if (theme.theme === next) return
  await theme.toggle()
}
</script>

<template>
  <Modal
    :open="open"
    title="个人资料"
    ok-label="保存"
    :ok-disabled="saving || loading"
    @close="emit('close')"
    @ok="submit"
  >
    <label class="field">
      <span class="field__label">显示名</span>
      <span class="field__row">
        <input v-model="form.display_name" class="field__input" type="text" maxlength="32" />
      </span>
      <span class="field__hint">头像上的首字取自这里</span>
    </label>

    <div class="field">
      <span class="field__label">头像颜色</span>
      <div class="avatar-colors">
        <button
          v-for="color in colors"
          :key="color"
          type="button"
          class="avatar-colors__dot"
          :class="{ 'avatar-colors__dot--active': form.avatar_color === color }"
          :style="{ background: color }"
          :aria-label="color"
          @click="form.avatar_color = color"
        />
      </div>
    </div>

    <label class="field">
      <span class="field__label">登录邮箱</span>
      <span class="field__row">
        <input v-model="form.email" class="field__input" type="email" disabled />
      </span>
      <span class="field__hint">邮箱与用户名不可修改：前者要重新验证归属，后者被历史权限记录引用</span>
    </label>

    <div class="field">
      <span class="field__label">主题</span>
      <div class="segmented">
        <button
          type="button"
          class="segmented__item"
          :class="{ 'segmented__item--active': theme.theme === 'light' }"
          @click="pickTheme('light')"
        >
          浅色
        </button>
        <button
          type="button"
          class="segmented__item"
          :class="{ 'segmented__item--active': theme.theme === 'dark' }"
          @click="pickTheme('dark')"
        >
          深色
        </button>
      </div>
    </div>

    <p v-if="form.group_name" class="meta">用户组：{{ form.group_name }}（由管理员维护）</p>
  </Modal>
</template>

<style scoped>
.avatar-colors {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.avatar-colors__dot {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 2px solid transparent;
  cursor: pointer;
}

.avatar-colors__dot--active {
  border-color: var(--ink, #14161a);
  outline: 2px solid var(--paper, #fff);
  outline-offset: -4px;
}
</style>
