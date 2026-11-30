<script setup>
/**
 * L1 桌面 / L2 移动登录页（同一视图，差异全在 `app.css` 的媒体查询）。
 *
 * 关键约定（docs/04-VUE-MIGRATION.md §2.1）：
 * - 密码错误时后端返回 **HTTP 200 + `ok:false`**，前端只展示错误条，不跳转；
 * - 达到失败上限返回 **429 `RATE_LIMITED`**（`ApiError.code`），按钮置灰倒计时；
 * - 登录成功后按 `next` 或角色首页（`admin ? /admin : /space`）跳转。
 */
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Icon from '@/components/Icon.vue'
import AppLogo from '@/components/AppLogo.vue'
import RegisterModal from '@/components/RegisterModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()

const email = ref('')
const password = ref('')
const remember = ref(false)
const showPassword = ref(false)
const submitting = ref(false)
const errorText = ref('')
const remaining = ref(0)
const lockSeconds = ref(0)
/** 「免费注册」弹窗（已换成真实注册流程，不再是占位说明层）。 */
const registerOpen = ref(false)

let lockTimer = null

const brand = computed(() => auth.brand)
const demoHint = computed(() => `演示账号：lin@zhiyuan.dev / ${brand.value.demo_password}`)
const nextTarget = computed(() => (typeof route.query.next === 'string' ? route.query.next : ''))
const locking = computed(() => lockSeconds.value > 0)

/** 开始锁定倒计时（429 或达到失败上限时）。 */
function startLock(seconds) {
  lockSeconds.value = Math.max(0, Number(seconds) || 0)
  window.clearInterval(lockTimer)
  if (lockSeconds.value <= 0) return
  lockTimer = window.setInterval(() => {
    lockSeconds.value -= 1
    if (lockSeconds.value <= 0) window.clearInterval(lockTimer)
  }, 1000)
}

/** 提交登录。 */
async function onSubmit() {
  if (submitting.value || locking.value) return
  errorText.value = ''
  if (!email.value.trim() || !password.value) {
    errorText.value = '请填写邮箱与密码'
    return
  }

  submitting.value = true
  try {
    const data = await auth.login({
      email: email.value.trim(),
      password: password.value,
      remember: remember.value,
      next: nextTarget.value,
    })
    if (!data || !data.ok) {
      errorText.value = (data && data.message) || '邮箱或密码不正确'
      remaining.value = (data && data.remaining) || 0
      if (data && data.requires_captcha) startLock(data.lock_seconds || 60)
      return
    }
    const target = data.next || (data.admin ? '/admin' : '/space')
    await router.replace(target)
  } catch (error) {
    if (error && error.code === 'RATE_LIMITED') {
      const data = error.data || {}
      errorText.value = error.message || '尝试次数过多，请稍后再试'
      startLock(data.lock_seconds || 60)
      return
    }
    if (error && error.code === 'VALIDATION_ERROR') {
      errorText.value = error.message
      return
    }
    errorText.value = '登录请求未完成，请稍后再试'
  } finally {
    submitting.value = false
  }
}

/**
 * 占位功能。
 * @param {string} feature 功能名
 * @param {string} dep 依赖
 */
function placeholder(feature, dep) {
  ui.openPlaceholder(feature, dep)
}

onBeforeUnmount(() => {
  window.clearInterval(lockTimer)
})
</script>

<template>
  <div class="login-shell">
    <aside class="login-brand" aria-label="产品介绍">
      <div class="login-brand__logo">
        <AppLogo class="login-brand__mark" />
        <span class="login-brand__name">{{ brand.app_name_login }}</span>
      </div>

      <div class="login-brand__body">
        <h1 class="login-brand__title">你的东西，都在这儿。</h1>
        <p class="login-brand__sub">{{ brand.app_tagline }}</p>

        <ul class="login-brand__points">
          <li><Icon name="lock" :size="16" /><span>个人空间完全私有 · 文件加密后落盘</span></li>
          <li><Icon name="users" :size="16" /><span>共享空间按团队授权 · 不混入私人文件</span></li>
          <li><Icon name="link" :size="16" /><span>外链可设有效期 · 提取码与访问权限</span></li>
        </ul>
      </div>

      <footer class="login-brand__foot">
        <p class="meta">{{ brand.icp_text }}</p>
        <p class="meta">连续失败 5 次后启用人机验证，不会向第三方共享你的凭据</p>
      </footer>
    </aside>

    <section class="login-panel" aria-label="登录表单">
      <div class="login-form">
        <header class="login-form__head">
          <h2 class="login-form__title">登录</h2>
          <button
            type="button"
            class="login-form__register"
            @click="registerOpen = true"
          >
            还没有账号？免费注册
          </button>
        </header>

        <div v-if="errorText" class="flash-bar flash-bar--warn login-alert" role="alert">
          <span class="flash-bar__text">{{ errorText }}</span>
        </div>
        <p v-if="locking" class="login-notice meta">
          人机验证已启用，{{ lockSeconds }} 秒后可再次尝试
        </p>

        <form class="login-fields" novalidate @submit.prevent="onSubmit">
          <label class="field">
            <span class="field__label">邮箱或登录名</span>
            <span class="field__row">
              <Icon name="mail" :size="16" />
              <input
                v-model="email"
                class="field__input"
                type="text"
                name="email"
                placeholder="you@example.com"
                autocomplete="username"
                inputmode="email"
                required
              />
            </span>
            <span class="field__hint">{{ demoHint }}</span>
          </label>

          <label class="field" :class="{ 'field--error': Boolean(errorText) }">
            <span class="field__label">密码</span>
            <span class="field__row">
              <Icon name="lock" :size="16" />
              <input
                v-model="password"
                class="field__input"
                :type="showPassword ? 'text' : 'password'"
                name="password"
                autocomplete="current-password"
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

          <div class="login-options">
            <label class="checkbox">
              <input v-model="remember" type="checkbox" name="remember" />
              <span>记住这台设备 30 天</span>
            </label>
            <button
              type="button"
              class="login-link"
              @click="placeholder('忘记密码', '邮箱验证码与找回流程')"
            >
              忘记密码？
            </button>
          </div>
          <p class="login-options__hint meta">新设备 · 将触发二次验证</p>

          <div class="login-thumb">
            <button
              type="submit"
              class="btn btn--primary btn--block login-submit"
              :disabled="submitting || locking"
            >
              <span>{{ locking ? `请完成人机验证…（${lockSeconds}s）` : submitting ? '正在登录…' : '登录' }}</span>
            </button>
            <p v-if="remaining > 0 && !locking" class="login-captcha meta">
              还可尝试 {{ remaining }} 次
            </p>
          </div>
        </form>

        <div class="login-security">
          <p class="login-security__line">
            <Icon name="shield" :size="14" /><span>连接已加密 · TLS 1.3</span>
          </p>
          <p class="meta">异地或新设备登录会自动要求二次验证，日常登录不再重复打扰</p>
        </div>
      </div>
    </section>

    <RegisterModal :open="registerOpen" @close="registerOpen = false" />
  </div>
</template>
