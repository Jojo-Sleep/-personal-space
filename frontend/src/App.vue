<script setup>
/**
 * 应用根：只放三个全局层 + `<router-view>`。
 *
 * 三个层都是单例，挂在最外层，避免每个视图各写一遍：
 * - `ToastHost`：全局提示
 * - `PlaceholderLayer`：演示版"占位功能说明层"
 * - `ConfirmDialog`：全局确认（`ui.ask()` 返回 Promise）
 */
import { onBeforeUnmount, onMounted } from 'vue'

import ToastHost from '@/components/ToastHost.vue'
import PlaceholderLayer from '@/components/PlaceholderLayer.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

/**
 * 全局 Esc：按 modal → drawer → search 的顺序关闭。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  if (event.key !== 'Escape') return
  ui.handleEscape()
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <router-view v-slot="{ Component }">
    <Transition name="fade" mode="out-in">
      <component :is="Component" />
    </Transition>
  </router-view>

  <ToastHost />
  <PlaceholderLayer />
  <ConfirmDialog />
</template>
