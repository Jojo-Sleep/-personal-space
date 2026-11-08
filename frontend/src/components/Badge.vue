<script setup>
/**
 * 徽章：`badge badge--{tone}`。
 *
 * tone 取值与 `app.css` 一致：muted / moss / ochre / ink / owner / editor / viewer / danger。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 文案。 */
  text: { type: String, default: '' },
  /** 语气。 */
  tone: { type: String, default: 'muted' },
})

const classes = computed(() => `badge badge--${props.tone || 'muted'}`)
</script>

<template>
  <span :class="classes"><slot>{{ text }}</slot></span>
</template>
