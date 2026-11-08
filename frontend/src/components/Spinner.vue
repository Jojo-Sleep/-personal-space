<script setup>
/**
 * 加载指示：行内旋转点。
 *
 * `app.css` 没有 spinner 类，这里用 SPA 独有的内联样式（不覆盖任何设计系统类）。
 */
defineProps({
  /** 文案（为空只显示点）。 */
  label: { type: String, default: '加载中…' },
})
</script>

<template>
  <div class="router-loading">
    <span class="spinner" aria-hidden="true"></span>
    <span v-if="label">{{ label }}</span>
  </div>
</template>

<style scoped>
.spinner {
  width: 14px;
  height: 14px;
  border: 2px solid var(--color-border, #e8eaee);
  border-top-color: var(--color-text-muted, #5c6370);
  border-radius: 50%;
  animation: spinner-turn 700ms linear infinite;
}

@keyframes spinner-turn {
  to {
    transform: rotate(360deg);
  }
}
</style>
