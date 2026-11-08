<script setup>
/**
 * 空态：`empty` 结构（图标 + 主文案 + 提示 + 可选动作）。
 */
import Icon from './Icon.vue'

defineProps({
  /** 主文案。 */
  title: { type: String, default: '这里还是空的' },
  /** 补充提示。 */
  hint: { type: String, default: '' },
  /** 图标名。 */
  icon: { type: String, default: 'inbox' },
  /** 动作文案（为空则不渲染按钮）。 */
  actionLabel: { type: String, default: '' },
  /** 动作目标路由。 */
  actionTo: { type: [String, Object], default: '' },
})

const emit = defineEmits(['action'])
</script>

<template>
  <div class="empty">
    <div class="empty__icon"><Icon :name="icon" :size="28" /></div>
    <p class="empty__text">{{ title }}</p>
    <p v-if="hint" class="empty__hint">{{ hint }}</p>
    <router-link v-if="actionLabel && actionTo" class="btn btn--ghost btn--sm empty__action" :to="actionTo">
      {{ actionLabel }}
    </router-link>
    <button
      v-else-if="actionLabel"
      type="button"
      class="btn btn--ghost btn--sm empty__action"
      @click="emit('action')"
    >
      {{ actionLabel }}
    </button>
  </div>
</template>
