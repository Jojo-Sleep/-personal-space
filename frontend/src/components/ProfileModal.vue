<script setup>
/**
 * 个人资料弹窗。
 *
 * 可改：用户名 / 头像色 / 主题。用户名是唯一身份，支持中文、字母、数字、下划线。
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
const form = ref({ username: '', avatar_color: '#14161A' })
/** 与后端 `adminsvc.USERNAME_PATTERN` 同一条规则。 */
const USERNAME_PATTERN = /^[A-Za-z0-9_.\u4e00-\u9fa5]{1,32}$/
const USERNAME_HINT = '用户名需为 1–32 位，可包含中文、字母、数字、下划线、点号（可任意组合）'
const usernameError = ref('')
const usernameTouched = ref(false)

/** 校验用户名，合法返回空串。 */
function validateUsername(value) {
  return USERNAME_PATTERN.test(String(value || '').trim()) ? '' : USERNAME_HINT
}

function onUsernameInput() {
  if (usernameTouched.value) usernameError.value = validateUsername(form.value.username)
}

function onUsernameBlur() {
  usernameTouched.value = true
  usernameError.value = validateUsername(form.value.username)
}
const colors = ref([])

/** 打开时拉一次最新资料（不信任 store 里的副本）。 */
async function load() {
  loading.value = true
  try {
    const data = await authApi.getMe()
    form.value = {
      username: data.user.username,
      avatar_color: data.user.avatar_color,
    }
    usernameError.value = ''
    usernameTouched.value = false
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
  const name = form.value.username.trim()
  usernameTouched.value = true
  usernameError.value = validateUsername(name)
  if (usernameError.value) return

  saving.value = true
  try {
    const data = await authApi.updateMe({
      username: name,
      avatar_color: form.value.avatar_color,
    })
    // 外壳上的头像与名字跟着变
    if (auth.user) {
      auth.user.username = data.user.username
      auth.user.display_name = data.user.display_name
      auth.user.avatar_color = data.user.avatar_color
    }
    toast.success('资料已保存')
    emit('close')
  } catch (error) {
    if (error.code === 'USERNAME_TAKEN') {
      usernameError.value = error.message
    } else {
      toast.error(error)
    }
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
      <span class="field__label">用户名</span>
      <span class="field__row">
        <input
          v-model="form.username"
          class="field__input"
          :class="{ 'field__input--invalid': usernameError }"
          type="text"
          maxlength="32"
          @input="onUsernameInput"
          @blur="onUsernameBlur"
        />
      </span>
      <span v-if="usernameError" class="field__error" role="alert">{{ usernameError }}</span>
      <span v-else class="field__hint">1–32 位，中文/字母/数字/下划线/点号可组合，全站唯一</span>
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

  </Modal>
</template>

<style scoped>
.field__input--invalid {
  border-color: #c0392b;
  box-shadow: 0 0 0 1px rgba(192, 57, 43, 0.25);
}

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
