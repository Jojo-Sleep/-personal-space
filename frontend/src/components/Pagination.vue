<script setup>
/**
 * 分页：`spa-pagination`（spa.css 独有）+ 设计系统的 `btn` 与 `meta`。
 *
 * 后台壳内可加 `admin` 属性切到 `.admin-pagination`（admin.css 只在 `.admin-shell` 内生效）。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 当前页（1 起）。 */
  page: { type: Number, default: 1 },
  /** 总页数。 */
  pages: { type: Number, default: 1 },
  /** 总条数。 */
  total: { type: Number, default: 0 },
  /** 是否使用后台分页样式。 */
  admin: { type: Boolean, default: false },
})

const emit = defineEmits(['change'])

const canPrev = computed(() => props.page > 1)
const canNext = computed(() => props.page < props.pages)

/**
 * 翻页。
 * @param {number} target 目标页
 */
function go(target) {
  if (target < 1 || target > props.pages || target === props.page) return
  emit('change', target)
}
</script>

<template>
  <nav v-if="pages > 1" :class="admin ? 'admin-pagination' : 'spa-pagination'" aria-label="分页">
    <button
      type="button"
      class="btn btn--ghost btn--sm"
      :disabled="!canPrev"
      @click="go(page - 1)"
    >
      上一页
    </button>
    <span class="meta">第 {{ page }} / {{ pages }} 页 · 共 {{ total }} 条</span>
    <button
      type="button"
      class="btn btn--ghost btn--sm"
      :disabled="!canNext"
      @click="go(page + 1)"
    >
      下一页
    </button>
  </nav>
</template>
