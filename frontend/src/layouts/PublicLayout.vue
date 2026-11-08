<script setup>
/**
 * 公开布局：`.share-shell` + `.share-top` + 插槽 + `.share-bottom`。
 *
 * 只给 `/s/:code` 用：外部访客看到的是"一张卡片"，绝不能出现内部导航、空间切换器、配额条。
 */
import Icon from '@/components/Icon.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
</script>

<template>
  <div class="share-shell">
    <header class="share-top">
      <span class="share-top__brand">
        <span class="share-top__mark" aria-hidden="true"></span>
        <span>{{ auth.brand.app_name }}</span>
      </span>
      <span class="share-top__badge">
        <Icon name="globe" :size="14" />
        <span>公开链接</span>
      </span>
    </header>

    <main class="share-main" id="main">
      <!-- 作为路由布局使用：子路由（/s/:code → ShareView）渲染在这里，不能用 <slot> -->
      <router-view />
    </main>

    <footer class="share-bottom">
      <span class="meta">{{ auth.brand.icp_text }}</span>
      <span aria-hidden="true">·</span>
      <span class="meta">{{ auth.brand.app_name }} v{{ auth.brand.version }}</span>
      <span aria-hidden="true">·</span>
      <span class="meta">外部访客链接 · 请勿转发给无关人员</span>
    </footer>
  </div>
</template>

<style scoped>
/* app.css 里 share-shell 只定义了外壳，主区容器由本组件补（scoped，不覆盖任何设计系统类） */
.share-main {
  flex: 1;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: var(--space-6, 24px) var(--space-4, 16px);
}
</style>
