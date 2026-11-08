<script setup>
/**
 * 轻量下拉：点击外部关闭、Esc 关闭、`aria-expanded` 同步。
 *
 * 触发器与菜单都由调用方用插槽提供，菜单容器的 `popover` 类由插槽内元素自带。
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'

const open = ref(false)
const root = ref(null)

/** 切换展开状态。 */
function toggle() {
  open.value = !open.value
}

/** 收起。 */
function close() {
  open.value = false
}

/**
 * 点击外部关闭。
 * @param {MouseEvent} event 点击事件
 */
function onDocumentClick(event) {
  if (!open.value) return
  if (root.value && !root.value.contains(event.target)) close()
}

/**
 * Esc 关闭。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  if (event.key === 'Escape' && open.value) close()
}

onMounted(() => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onKeydown)
})

defineExpose({ close })
</script>

<template>
  <div ref="root" class="dropdown" :data-open="open ? '1' : '0'">
    <slot name="trigger" :toggle="toggle" :open="open" />
    <slot name="menu" :open="open" :close="close" />
  </div>
</template>
