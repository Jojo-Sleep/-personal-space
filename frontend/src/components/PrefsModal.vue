<script setup>
/**
 * 偏好设置弹窗。
 *
 * 主题是真偏好（Cookie + `user.theme` 落库），其余开关**只存 localStorage**
 * —— 后端目前没有任何消费者（`outbox` 只落不发），落库反而是假承诺。
 */
import { onMounted } from 'vue'

import Modal from '@/components/Modal.vue'
import { usePrefsStore } from '@/stores/prefs'
import { useThemeStore } from '@/stores/theme'

defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])

const prefs = usePrefsStore()
const theme = useThemeStore()

/** 开关项定义（key 必须与 store 默认值一致）。 */
const TOGGLES = [
  { key: 'notifySite', label: '站内消息提示', hint: '有人邀请、评论或改角色时提醒' },
  { key: 'notifyMail', label: '邮件通知', hint: '演示环境不发送真实邮件，仅记住选择' },
  { key: 'notifyDigest', label: '每周摘要', hint: '每周一汇总上周的上传与笔记' },
  { key: 'toastOnUpload', label: '上传完成提示', hint: '关闭后上传成功不再弹轻提示' },
  { key: 'compact', label: '紧凑列表', hint: '行高更小，一屏多看两行' },
]

onMounted(() => prefs.load())
</script>

<template>
  <Modal :open="open" title="偏好设置" ok-label="完成" @close="emit('close')" @ok="emit('close')">
    <div class="field">
      <span class="field__label">主题</span>
      <div class="segmented">
        <button
          type="button"
          class="segmented__item"
          :class="{ 'segmented__item--active': theme.theme === 'light' }"
          @click="theme.theme !== 'light' && theme.toggle()"
        >
          浅色
        </button>
        <button
          type="button"
          class="segmented__item"
          :class="{ 'segmented__item--active': theme.theme === 'dark' }"
          @click="theme.theme !== 'dark' && theme.toggle()"
        >
          深色
        </button>
      </div>
    </div>

    <label v-for="item in TOGGLES" :key="item.key" class="pref-row">
      <input
        class="checkbox"
        type="checkbox"
        :checked="prefs[item.key]"
        @change="prefs.set(item.key, $event.target.checked)"
      />
      <span class="pref-row__text">
        <span class="pref-row__label">{{ item.label }}</span>
        <span class="pref-row__hint">{{ item.hint }}</span>
      </span>
    </label>

    <p class="meta">主题会同步到账号；其余开关只保存在本机浏览器。</p>
  </Modal>
</template>

<style scoped>
.pref-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 6px 0;
  cursor: pointer;
}

.pref-row__text {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pref-row__label {
  font-size: var(--text-sm, 13px);
}

.pref-row__hint {
  font-size: var(--text-xs, 12px);
  color: var(--muted, #5c6370);
}
</style>
