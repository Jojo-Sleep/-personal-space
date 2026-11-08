<script setup>
/** 系统设置 / 共享策略（占位）：第 2 轮批次 ⑤。 */
import { onMounted } from 'vue'

import ComingSoon from '@/components/ComingSoon.vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

onMounted(() => {
  ui.setCrumbs([{ name: '系统设置', href: '/admin/settings' }])
})
</script>

<template>
  <ComingSoon
    title="系统设置"
    desc="共享策略与系统参数（占位卡片，仅超管可见）。"
    batch="第 2 轮 · 批次 ⑤"
    api="GET /api/admin/stats（沿用现有聚合）"
  />
</template>
