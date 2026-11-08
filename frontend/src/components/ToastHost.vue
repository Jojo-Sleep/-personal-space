<script setup>
/**
 * 全局提示队列（消费 `stores/toast`），最多 3 条。
 *
 * 用 `app.css` 的 `.toast` / `.toast--action` / `.toast__action`，容器位置由 spa.css 提供。
 */
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()

/**
 * 执行提示上的动作（例如"撤销"），执行后立即关闭该条。
 * @param {object} item 提示项
 */
function runAction(item) {
  if (typeof item.onAction === 'function') item.onAction()
  toast.dismiss(item.id)
}
</script>

<template>
  <div v-if="toast.visible.length" class="toast-host" role="status" aria-live="polite">
    <div
      v-for="item in toast.visible"
      :key="item.id"
      class="toast"
      :class="[`toast--${item.tone}`, { 'toast--action': item.actionLabel }]"
    >
      <span>{{ item.message }}</span>
      <button
        v-if="item.actionLabel"
        type="button"
        class="toast__action"
        @click="runAction(item)"
      >
        {{ item.actionLabel }}
      </button>
      <button type="button" class="toast__close" aria-label="关闭提示" @click="toast.dismiss(item.id)">
        ×
      </button>
    </div>
  </div>
</template>

<style scoped>
.toast-host {
  position: fixed;
  left: 50%;
  bottom: var(--space-8, 32px);
  z-index: var(--z-toast, 900);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-2, 8px);
  transform: translateX(-50%);
  pointer-events: none;
}

.toast-host :deep(.toast) {
  position: static;
  transform: none;
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  pointer-events: auto;
}

.toast--error {
  background: var(--color-danger, #8f2f2f);
}

.toast--warn {
  background: var(--color-ochre-strong, #8f5527);
}

.toast__action {
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: 600;
  text-decoration: underline;
  cursor: pointer;
}

.toast__close {
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
  opacity: 0.7;
}
</style>
