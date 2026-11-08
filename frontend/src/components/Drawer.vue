<script setup>
/**
 * 右侧抽屉（桌面 360，移动全屏 —— 差异由 app.css 的媒体查询承担）。
 *
 * 数据由调用方按需拉取（`DriveView` 打开时请求 `/api/files/{id}`），
 * 本组件只负责壳与关闭。
 */
import Icon from './Icon.vue'

defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 标题。 */
  title: { type: String, default: '详情' },
  /** 无障碍标签。 */
  label: { type: String, default: '详情面板' },
})

const emit = defineEmits(['close'])
</script>

<template>
  <Teleport to="body">
    <template v-if="open">
      <aside class="drawer drawer--open" :aria-label="label">
        <header class="drawer__head">
          <h2 class="drawer__title truncate">{{ title }}</h2>
          <button type="button" class="btn btn--quiet btn--icon" aria-label="关闭" @click="emit('close')">
            <Icon name="x" :size="16" />
          </button>
        </header>
        <div class="drawer__body">
          <slot />
        </div>
        <footer v-if="$slots.foot" class="drawer__foot">
          <slot name="foot" />
        </footer>
      </aside>
      <div class="drawer__overlay" @click="emit('close')"></div>
    </template>
  </Teleport>
</template>
