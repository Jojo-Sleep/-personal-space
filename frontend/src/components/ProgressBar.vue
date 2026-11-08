<script setup>
/**
 * 配额/进度条：`progress progress--{level}` + `progress__fill`，保留无障碍属性。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 百分比（0–100）。 */
  value: { type: [Number, String], default: 0 },
  /** 水位档位：ok / warn / full / trash。 */
  level: { type: String, default: 'ok' },
  /** 无障碍标签。 */
  label: { type: String, default: '' },
})

const percent = computed(() => {
  const num = Number(props.value ?? 0)
  if (!Number.isFinite(num)) return 0
  return Math.max(0, Math.min(100, Math.round(num)))
})

const classes = computed(() => `progress progress--${props.level || 'ok'}`)
</script>

<template>
  <div
    :class="classes"
    role="progressbar"
    :aria-valuenow="percent"
    aria-valuemin="0"
    aria-valuemax="100"
    :aria-label="label || null"
  >
    <div class="progress__fill" :style="{ width: `${percent}%` }"></div>
  </div>
</template>
