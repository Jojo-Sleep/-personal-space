<script setup>
/**
 * 404：catch-all 路由的落点。
 *
 * 外层已是 `BlankLayout` 的 `<main class="page" id="main">`，这里不再嵌套 `<main>`
 * （一页只能有一个 main，且 id 不能重复）。
 */
import Icon from '@/components/Icon.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
</script>

<template>
  <div class="empty">
    <div class="empty__icon"><Icon name="warning" :size="28" /></div>
    <p class="empty__text">页面不存在</p>
    <p class="empty__hint">你访问的页面可能已被移动或删除。可以回到首页继续浏览。</p>
    <router-link
      class="btn btn--ghost btn--sm empty__action"
      :to="auth.isAuthed ? '/space' : '/login'"
    >
      {{ auth.isAuthed ? '回到我的空间' : '去登录' }}
    </router-link>
    <p class="meta">{{ auth.brand.icp_text }}</p>
  </div>
</template>
