<script setup>
/**
 * 「加入共享空间」弹窗：粘贴邀请链接 / 邀请码 → 预览 → 加入。
 *
 * 为什么还要这个入口（邀请落地页 `/join/:code` 已经存在）：
 * 落地页服务的是"人还在站外、点开链接"的场景；而已经在站里的人，手上可能只是
 * 聊天记录里的一整段 `https://host/join/abc123`、一段 `/join/abc123`，
 * 或者别人口头的 `abc123`。让他先把这串东西粘进来、看清"是哪个空间、什么角色、
 * 什么时候过期"再决定，比要求他去地址栏拼 URL 顺手得多。
 *
 * 加入成功后**硬跳**到 `/spaces/{id}`（与新建空间一致）：空间列表、侧栏、顶栏配额
 * 都要按"多了一个空间/一个成员身份"重算，SPA 内部跳转不会重建这些数据。
 */
import { computed, ref, watch } from 'vue'

import Badge from '@/components/Badge.vue'
import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])

const toast = useToastStore()

/** 输入框原文（链接 / 相对路径 / 纯码都往这里粘）。 */
const raw = ref('')
/** 从输入里解析出的邀请码（调接口只认它）。 */
const code = ref('')
const loading = ref(false)
const joining = ref(false)
const data = ref(null)
const failure = ref('')

/** 邀请码的字符集与后端生成规则一致：字母 / 数字 / 下划线 / 连字符。 */
const CODE_PATTERN = /join\/([A-Za-z0-9_-]+)/

/**
 * 从三种输入形态里抠出邀请码。
 *
 * 先按 `join/<code>` 匹配（能同时吃下完整 URL 与相对路径），
 * 匹配不到就把整串当成邀请码，并顺手去掉可能被一起粘进来的
 * 查询串和尾部斜杠（`abc123?from=wx` / `abc123/`）。
 *
 * @param {string} input 用户输入
 * @returns {string} 邀请码（解析不出时为空串）
 */
function extractCode(input) {
  const text = String(input || '').trim()
  if (!text) return ''
  const matched = CODE_PATTERN.exec(text)
  if (matched) return matched[1]
  return text.replace(/[?#].*$/, '').replace(/\/+$/, '').trim()
}

/** 主按钮文案：还没查过是「查看」，查过之后按邀请状态决定。 */
const okLabel = computed(() => {
  if (loading.value) return '查询中…'
  if (!data.value) return '查看'
  if (data.value.already_member) return '进入空间'
  if (!data.value.can_join) return data.value.state_text || '暂不可加入'
  return joining.value ? '正在加入…' : '加入空间'
})

/** 主按钮是否禁用：没有输入、查询中、或邀请已不可用。 */
const okDisabled = computed(() => {
  if (loading.value || joining.value) return true
  if (!data.value) return !String(raw.value || '').trim()
  if (data.value.already_member) return false
  return !data.value.can_join
})

/** 查询邀请信息（不改变成员关系，失败只在弹窗里提示）。 */
async function preview() {
  const target = extractCode(raw.value)
  if (!target) {
    failure.value = '请输入邀请链接或邀请码'
    return
  }
  code.value = target
  data.value = null
  failure.value = ''
  loading.value = true
  try {
    data.value = await spacesApi.joinPreview(target)
  } catch (error) {
    failure.value = error.message || '邀请链接不存在或已失效'
  } finally {
    loading.value = false
  }
}

/** 加入（幂等：已是成员时后端也返回成功，只是 `joined=false`）。 */
async function accept() {
  if (!data.value || joining.value) return
  joining.value = true
  failure.value = ''
  try {
    const result = await spacesApi.joinAccept(code.value)
    toast.success(
      result.joined
        ? `已加入「${data.value.space.name}」`
        : `你已是「${data.value.space.name}」的成员`,
    )
    window.location.assign(`/spaces/${result.space_id}`)
  } catch (error) {
    failure.value = error.message || '加入失败，请联系空间所有者重新获取邀请链接'
    joining.value = false
  }
}

/** 主按钮：两段式——先查，查到了再加入/进入。 */
function onOk() {
  if (!data.value) {
    preview()
    return
  }
  accept()
}

/**
 * 回车 = 查看（用户粘完链接的直接动作就是按回车）。
 * @param {KeyboardEvent} event 键盘事件
 */
function onInputKeydown(event) {
  if (event.key !== 'Enter') return
  event.preventDefault()
  preview()
}

/** 关闭/重开时清空上一次的预览结果，避免把旧空间的信息带到新一次输入里。 */
function reset() {
  raw.value = ''
  code.value = ''
  loading.value = false
  joining.value = false
  data.value = null
  failure.value = ''
}

watch(
  () => props.open,
  (open) => {
    if (open) reset()
  },
)
</script>

<template>
  <Modal
    :open="open"
    title="加入共享空间"
    :ok-label="okLabel"
    :ok-disabled="okDisabled"
    @close="emit('close')"
    @ok="onOk"
  >
    <!-- 用 div 而不是 <label>：行内还有一个「查看」按钮，
         包在 label 里点按钮会顺带触发 label 的"聚焦输入框"默认行为 -->
    <div class="field join-modal__field">
      <span class="field__label">邀请链接或邀请码</span>
      <span class="field__row">
        <Icon name="link" :size="15" />
        <input
          v-model="raw"
          class="field__input"
          type="text"
          autocomplete="off"
          placeholder="https://…/join/abc123 或 abc123"
          aria-label="邀请链接或邀请码"
          @keydown="onInputKeydown"
        />
        <button type="button" class="btn btn--ghost btn--sm" :disabled="loading" @click="preview">
          查看
        </button>
      </span>
      <span class="field__hint">支持完整链接、/join/abc123 相对路径，或直接粘贴邀请码</span>
    </div>

    <p v-if="failure" class="field__error" role="alert">{{ failure }}</p>

    <div v-if="data" class="join-modal__card">
      <div class="join-modal__head">
        <span class="join-modal__icon"><Icon name="users" :size="18" /></span>
        <div class="join-modal__identity">
          <p class="join-modal__name truncate">{{ data.space.name }}</p>
          <p class="meta join-modal__meta truncate">
            {{ data.inviter }} 邀请你加入 · 角色
            <Badge :text="data.role_label" tone="moss" />
          </p>
        </div>
      </div>

      <p v-if="data.space.description" class="join-modal__desc">{{ data.space.description }}</p>
      <p class="meta truncate">{{ data.expiry_text }}</p>

      <p v-if="data.already_member" class="meta join-modal__note">
        你已经是这个空间的成员，可以直接进入。
      </p>
      <p v-else-if="!data.can_join" class="join-modal__warn">
        {{ data.state_text }}：请联系空间所有者重新获取邀请链接
      </p>
    </div>
  </Modal>
</template>

<style scoped>
.join-modal__field {
  margin-bottom: 0;
}

/* 卡片用比弹窗底色再深一档的 surface-3：预览信息是"查到的结果"，
   和外层的输入区不是同一层级 */
.join-modal__card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-card, 12px);
  background: var(--color-surface-3);
}

.join-modal__head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.join-modal__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: var(--color-success-bg);
  color: var(--color-success);
}

.join-modal__identity {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.join-modal__name {
  min-width: 0;
  font-size: var(--text-body, 14px);
  font-weight: 600;
}

.join-modal__meta {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  font-size: 11.5px;
}

.join-modal__desc {
  font-size: var(--text-sm, 13px);
  color: var(--color-text-muted);
}

.join-modal__note {
  font-size: 11.5px;
}

.join-modal__warn {
  font-size: 11.5px;
  color: var(--color-warn);
}
</style>
