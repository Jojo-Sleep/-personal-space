<script setup>
/**
 * 邀请落地页 `/join/:code`。
 *
 * 免登录可见（只显示空间名、邀请人、目标角色、有效期）；
 * 点"加入"时才要求登录 —— 未登录先去 `/login?next=/join/<code>`，登录后回到这里。
 *
 * 不暴露成员列表、文件、配额：那属于成员才可见的内容。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Badge from '@/components/Badge.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as spacesApi from '@/api/spaces'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()

const loading = ref(true)
const joining = ref(false)
const data = ref(null)
const failure = ref('')

const code = computed(() => String(route.params.code || ''))

/** 主按钮文案。 */
const actionLabel = computed(() => {
  if (!data.value) return '加入空间'
  if (data.value.already_member) return '进入空间'
  if (!data.value.can_join) return data.value.state_text
  return auth.isAuthed ? '加入空间' : '登录后加入'
})

/** 主按钮是否可点。 */
const actionEnabled = computed(() => {
  if (!data.value) return false
  if (data.value.already_member) return true
  return Boolean(data.value.can_join)
})

/** 拉取邀请信息。 */
async function load() {
  loading.value = true
  failure.value = ''
  try {
    await auth.bootstrap()
    data.value = await spacesApi.joinPreview(code.value)
  } catch (error) {
    failure.value = error.message || '邀请链接不存在或已失效'
  } finally {
    loading.value = false
  }
}

/** 主按钮：已是成员 → 直达；未登录 → 登录；否则接受邀请。 */
async function act() {
  if (!data.value) return
  if (data.value.already_member) {
    router.push(`/spaces/${data.value.space.id}`)
    return
  }
  if (!data.value.can_join) return

  if (!auth.isAuthed) {
    router.push({ path: '/login', query: { next: `/join/${code.value}` } })
    return
  }

  joining.value = true
  try {
    const result = await spacesApi.joinAccept(code.value)
    toast.success(
      result.joined
        ? `已加入「${data.value.space.name}」，角色：${result.role_label}`
        : `你已是「${data.value.space.name}」的成员`,
    )
    // 侧栏与空间列表需要刷新（多了一个空间）
    await auth.bootstrap(true)
    router.push(`/spaces/${result.space_id}`)
  } catch (error) {
    toast.error(error)
    // 过期 / 停用 / 用尽：重新拉一次，让页面显示真实状态
    await load()
  } finally {
    joining.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="join-shell">
    <SkeletonBlock v-if="loading" :rows="3" />

    <div v-else-if="failure" class="join-card">
      <div class="join-card__icon"><Icon name="ban" :size="22" /></div>
      <h1 class="join-card__title">邀请不可用</h1>
      <p class="join-card__text">{{ failure }}</p>
      <router-link class="btn btn--ghost" to="/spaces">返回我的空间</router-link>
    </div>

    <div v-else-if="data" class="join-card">
      <div class="join-card__icon"><Icon name="users" :size="22" /></div>
      <h1 class="join-card__title">{{ data.space.name }}</h1>
      <p v-if="data.space.description" class="join-card__text">{{ data.space.description }}</p>

      <p class="join-card__meta">
        {{ data.inviter }} 邀请你加入 · 角色
        <Badge :text="data.role_label" tone="moss" />
      </p>
      <p class="join-card__meta">{{ data.expiry_text }}</p>

      <p v-if="!data.can_join && !data.already_member" class="join-card__warn">
        {{ data.state_text }}：请联系空间所有者重新获取邀请链接
      </p>

      <button
        type="button"
        class="btn btn--primary"
        :disabled="!actionEnabled || joining"
        @click="act"
      >
        {{ joining ? '正在加入…' : actionLabel }}
      </button>

      <p v-if="!data.authenticated" class="join-card__hint">
        加入需要登录：登录后会自动回到这个页面
      </p>
    </div>
  </div>
</template>

<style scoped>
.join-shell {
  min-height: 60vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px 16px;
}

.join-card {
  width: min(420px, 100%);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 32px 24px;
  border: 1px solid var(--line, #e6e7ea);
  border-radius: 14px;
  background: var(--paper, #fff);
  text-align: center;
}

.join-card__icon {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--moss-soft, rgba(61, 138, 90, 0.12));
}

.join-card__title {
  font-size: 18px;
  font-weight: 600;
}

.join-card__text {
  font-size: 13px;
  color: var(--muted, #5c6370);
}

.join-card__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--muted, #5c6370);
}

.join-card__warn {
  font-size: 13px;
  color: var(--ochre, #b4703c);
}

.join-card__hint {
  font-size: 12px;
  color: var(--muted, #5c6370);
}
</style>
