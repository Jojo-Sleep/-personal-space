<script setup>
/**
 * 免费注册弹窗（演示版）。
 *
 * 与原来的占位层不同：这里真的调 `POST /api/auth/register`，**不接任何
 * 短信/邮箱验证服务**——填邮箱与密码即开通，后端建好账号、配额账本与会话
 * Cookie，返回体与登录同构，所以成功后只需 `auth.bootstrap(true)` 再跳 `next`。
 *
 * 校验只在两处：前端做「非空 + 密码至少 8 位」的即时反馈，真正的规则
 * （邮箱格式、密码长度、唯一性）全部以 `adminsvc.create_user` 为准，
 * 后端 422 / 409 的中文原文原样显示在弹窗里，不在前端复述一遍。
 */
import { nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import * as authApi from '@/api/auth'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()

const email = ref('')
const password = ref('')
/** 二次确认：只用于防止输错密码，不发往后端（后端只认 `password`）。 */
const confirmPassword = ref('')
const displayName = ref('')
const showPassword = ref(false)
const busy = ref(false)
/** 行内红字（后端 422 / 409 原文）。 */
const error = ref('')
const emailInput = ref(null)

/** 每次打开都清空，避免上次的报错或密码留到下一轮。 */
watch(
  () => props.open,
  (open) => {
    if (!open) return
    email.value = ''
    password.value = ''
    confirmPassword.value = ''
    displayName.value = ''
    showPassword.value = false
    error.value = ''
    busy.value = false
    nextTick(() => {
      if (emailInput.value) emailInput.value.focus()
    })
  },
)

/** 关闭（保存中不响应，避免半途丢改动）。 */
function close() {
  if (busy.value) return
  emit('close')
}

/** 提交注册。 */
async function submit() {
  if (busy.value) return
  error.value = ''
  const mail = email.value.trim()
  if (!mail || !password.value) {
    error.value = '请填写邮箱与密码'
    return
  }
  if (password.value.length < 8) {
    error.value = '密码至少 8 位'
    return
  }
  if (!confirmPassword.value) {
    error.value = '请再输入一次密码'
    return
  }
  if (password.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }

  busy.value = true
  try {
    const next = typeof route.query.next === 'string' ? route.query.next : undefined
    const data = await authApi.register({
      email: mail,
      password: password.value,
      display_name: displayName.value.trim() || undefined,
      next,
    })
    // 后端已种下会话 Cookie，强制重拉一次外壳（bootstrap 默认是幂等的）
    await auth.bootstrap(true)
    toast.success('账号已开通，欢迎使用')
    emit('close')
    await router.replace((data && data.next) || '/space')
  } catch (err) {
    error.value = err && err.message ? String(err.message) : '注册未完成，请稍后再试'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Modal
    :open="open"
    title="免费注册"
    ok-label="立即开通"
    :ok-disabled="busy"
    @close="close"
    @ok="submit"
  >
    <p class="register-hint meta">
      演示版：填写邮箱与密码即可开通，<strong>无需邮箱验证</strong>。开通后自动进入你的空间。
    </p>

    <form class="register-form" novalidate @submit.prevent="submit">
      <label class="field">
        <span class="field__label">邮箱</span>
        <span class="field__row">
          <Icon name="mail" :size="16" />
          <input
            ref="emailInput"
            v-model="email"
            class="field__input"
            type="email"
            name="email"
            placeholder="you@example.com"
            autocomplete="email"
            inputmode="email"
            required
          />
        </span>
      </label>

      <label class="field">
        <span class="field__label">展示名称<span class="register-optional">（选填）</span></span>
        <span class="field__row">
          <Icon name="users" :size="16" />
          <input
            v-model="displayName"
            class="field__input"
            type="text"
            name="display_name"
            placeholder="不填就用邮箱前缀"
            autocomplete="nickname"
            maxlength="64"
          />
        </span>
      </label>

      <label class="field" :class="{ 'field--error': Boolean(error) }">
        <span class="field__label">密码</span>
        <span class="field__row">
          <Icon name="lock" :size="16" />
          <input
            v-model="password"
            class="field__input"
            :type="showPassword ? 'text' : 'password'"
            name="password"
            placeholder="至少 8 位"
            autocomplete="new-password"
            minlength="8"
            required
          />
          <button
            type="button"
            class="switch-eye"
            :aria-label="showPassword ? '隐藏密码' : '显示密码'"
            @click="showPassword = !showPassword"
          >
            <Icon :name="showPassword ? 'eye-off' : 'eye'" :size="16" />
          </button>
        </span>
      </label>

      <label class="field">
        <span class="field__label">确认密码</span>
        <span class="field__row">
          <Icon name="lock" :size="16" />
          <input
            v-model="confirmPassword"
            class="field__input"
            :type="showPassword ? 'text' : 'password'"
            name="password_confirm"
            placeholder="再输入一次密码"
            autocomplete="new-password"
            required
          />
        </span>
      </label>

      <!-- 让回车也能提交；Modal 底部的「立即开通」走同一个 submit -->
      <button type="submit" class="is-hidden" aria-hidden="true" tabindex="-1"></button>
    </form>

    <p v-if="error" class="register-error" role="alert">{{ error }}</p>
  </Modal>
</template>

<style scoped>
.register-hint {
  margin: 0 0 var(--space-3, 12px);
  line-height: 1.6;
}

.register-hint strong {
  font-weight: 600;
}

.register-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
}

.register-optional {
  font-weight: 400;
  color: var(--color-text-faint, #9aa0aa);
}

.register-error {
  margin: var(--space-3, 12px) 0 0;
  color: var(--color-danger, #b42318);
  font-size: var(--text-sm, 13px);
  line-height: 1.5;
}
</style>
