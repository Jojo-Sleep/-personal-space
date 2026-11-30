<script setup>
/**
 * 通用弹层：`modal` + `modal__card`（`app.css` 第 995 行起，卡片自带内边距）。
 *
 * 卡片内部的 head / body / foot 没有设计系统类，故用 **scoped** 样式补齐布局，
 * 不覆盖 app.css 的任何选择器。点击遮罩关闭；Esc 由 `App.vue` 统一处理。
 */
import { computed } from 'vue'

import Icon from './Icon.vue'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 标题。 */
  title: { type: String, default: '' },
  /** 确认按钮文案（为空则只渲染内容，由调用方自带按钮）。 */
  okLabel: { type: String, default: '确认' },
  /** 取消按钮文案。 */
  cancelLabel: { type: String, default: '取消' },
  /** 确认按钮是否禁用。 */
  okDisabled: { type: Boolean, default: false },
  /** 确认按钮语气：`primary` | `danger`。 */
  okTone: { type: String, default: 'primary' },
  /**
   * 自定义层级（可选）。
   *
   * 所有弹层都是 `<Teleport to="body">` 的 `.modal`，默认 `--z-modal`；同层级时
   * DOM 顺序靠后者覆盖靠前者。需要压在常规弹窗之上时（例如确认框要盖住正在开的
   * 业务弹窗）传一个更大的数字进来，不要改 `app.css` 的层级令牌。
   */
  z: { type: [Number, String], default: null },
})

const emit = defineEmits(['close', 'ok'])

/** 确认按钮的类名（危险操作走 `.btn--danger`）。 */
const okClasses = computed(() =>
  props.okTone === 'danger' ? 'btn btn--danger' : 'btn btn--primary',
)

/**
 * 点击遮罩（卡片以外区域）关闭。
 * @param {MouseEvent} event 点击事件
 */
function onBackdrop(event) {
  if (event.target === event.currentTarget) emit('close')
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal" :style="z ? { zIndex: z } : null" @click="onBackdrop">
      <div class="modal__card modal-card" role="dialog" aria-modal="true" :aria-label="title || '对话框'">
        <div class="modal-card__head">
          <h2 class="modal-card__title">{{ title }}</h2>
          <button type="button" class="btn btn--quiet btn--icon" aria-label="关闭" @click="emit('close')">
            <Icon name="x" :size="16" />
          </button>
        </div>

        <div class="modal-card__body">
          <slot />
        </div>

        <div v-if="okLabel" class="modal-card__foot">
          <button type="button" class="btn btn--ghost" @click="emit('close')">{{ cancelLabel }}</button>
          <button type="button" :class="okClasses" :disabled="okDisabled" @click="emit('ok')">
            {{ okLabel }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.modal-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
}

.modal-card__head {
  display: flex;
  align-items: center;
  gap: var(--space-3, 12px);
}

.modal-card__title {
  flex: 1;
  font-size: var(--text-h3, 18px);
  font-weight: 600;
}

.modal-card__body {
  display: flex;
  flex-direction: column;
  gap: var(--space-3, 12px);
  font-size: var(--text-sm, 13px);
}

.modal-card__foot {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2, 8px);
}
</style>
