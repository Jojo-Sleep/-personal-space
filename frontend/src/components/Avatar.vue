<script setup>
/**
 * 头像：与 `macros.html` 的 `avatar()` 同构 —— `span.avatar` + 两个 CSS 变量。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 显示名（取首字）。 */
  name: { type: String, default: '?' },
  /** 背景色。 */
  color: { type: String, default: '#14161A' },
  /** 直径（px）。 */
  size: { type: [Number, String], default: 28 },
})

const style = computed(() => ({
  '--avatar-size': `${props.size}px`,
  '--avatar-color': props.color || '#14161A',
}))

const initial = computed(() => (props.name || '?').slice(0, 1))
</script>

<template>
  <span class="avatar" :style="style" aria-hidden="true">{{ initial }}</span>
</template>
