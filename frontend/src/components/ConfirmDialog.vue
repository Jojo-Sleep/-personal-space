<script setup>
/**
 * 全局确认框：`ui.ask({...})` 返回 Promise<boolean>。
 *
 * 危险操作（彻底删除、清空回收站）统一走这里，避免各页面各写一套 `window.confirm`。
 * 复用 `Modal.vue` 的壳，把 `ui.confirm.pending` 映射成按钮语义。
 */
import { computed } from 'vue'

import Modal from './Modal.vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

const pending = computed(() => ui.confirm.pending)
</script>

<template>
  <!-- z 的取值：`--z-modal` = 50、ContextMenu = `--z-modal + 1` = 51、`--z-toast` = 60。
       确认框必须压住所有常规弹窗（「管理标签」等也是 50，DOM 顺序靠后就会盖住确认框），
       同时不能高过 toast（否则弹窗开着时弹出的错误提示会被遮罩挡住）。
       55 正落在两者之间，且不改动 app.css 的层级令牌。 -->
  <Modal
    :open="Boolean(pending)"
    :title="pending ? pending.title : ''"
    :ok-label="pending ? pending.okLabel : '确认'"
    :ok-tone="pending && pending.tone === 'danger' ? 'danger' : 'primary'"
    :z="55"
    cancel-label="取消"
    @close="ui.settleConfirm(false)"
    @ok="ui.settleConfirm(true)"
  >
    <p v-if="pending && pending.desc" class="meta">{{ pending.desc }}</p>
  </Modal>
</template>
