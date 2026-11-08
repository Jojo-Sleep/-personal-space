<script setup>
/** G4 审计日志（占位）：筛选 + 哈希链表格 + 完整性卡 + CSV 导出，第 2 轮批次 ⑤。 */
import { onMounted } from 'vue'

import ComingSoon from '@/components/ComingSoon.vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

onMounted(() => {
  ui.setCrumbs([{ name: '审计日志', href: '/admin/audit' }])
})
</script>

<template>
  <ComingSoon
    title="审计日志"
    desc="三档筛选、哈希链表格（可展开 before/after）、全链校验与 CSV 导出。"
    batch="第 2 轮 · 批次 ⑤"
    api="GET /api/audit、POST /api/admin/audit/verify、GET /api/audit/export.csv"
  />
</template>
