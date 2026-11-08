<script setup>
/**
 * 最近文件行：与 `space/index.html` 的 `.file-row` 结构一致。
 *
 * 五列（图标 / 名称 / 状态 / 大小 / 时间），列宽全部由 app.css 的 `minmax(0,1fr)` 决定，
 * 390 宽不横向溢出。
 */
import Icon from './Icon.vue'

defineProps({
  /** 行数据（`/api/dashboard` 的 `recent_files[i]`）。 */
  item: { type: Object, required: true },
})

const emit = defineEmits(['open'])
</script>

<template>
  <a
    class="file-row"
    :href="item.href || '#'"
    @click.prevent="emit('open', item)"
  >
    <span class="file-row__icon" :class="`file-row__icon--${item.icon}`">
      <Icon :name="item.icon" :size="18" />
    </span>
    <span class="file-row__name truncate">{{ item.name }}</span>
    <span class="badge" :class="item.shared ? 'badge--moss' : 'badge--muted'">
      {{ item.status_label }}
    </span>
    <span class="file-row__size mono">{{ item.size_text }}</span>
    <span class="file-row__time mono">{{ item.time_text }}</span>
  </a>
</template>
