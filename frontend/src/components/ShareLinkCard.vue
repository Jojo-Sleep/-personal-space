<script setup>
/**
 * 分享链接卡：与 `spaces/detail.html` 的 `.link-card` 结构一致。
 *
 * 三件事在 R8 里变了：
 * 1. 链接文本**可点**（`<a href="/s/{code}" target="_blank">`）：展示与复制都用
 *    `location.origin + /s/{code}`，保证复制出去就能打开；后端 `link.url` 仍是
 *    演示占位域名 `space.zhiyuan.dev`（有测试锁定该口径），只取 `code` 拼真实地址。
 * 2. 需要提取码时把码显示出来 + 独立的「复制提取码」——只给创建者看，
 *    公开页永远拿不到 `access_code`（后端 `app/api/share.py` 的硬边界）。
 * 3.「编辑设置」不再是占位层，改成 `emit('edit', link)`，由父层开真弹窗。
 * 4.「删除」只发事件（`emit('delete', link)`）：确认框与接口调用都在父层，
 *    卡片本身不持有任何"删掉之后去哪"的知识。
 *
 * 复制动作优先 `navigator.clipboard`，不可用时回落到 `document.execCommand`。
 */
import { computed } from 'vue'

import Icon from './Icon.vue'

const props = defineProps({
  /** 链接数据（`/api/spaces/{id}` 的 `links[i]`）。 */
  link: { type: Object, required: true },
  /** 是否可启用/停用（RESHARE 权限）。 */
  canReshare: { type: Boolean, default: false },
})

const emit = defineEmits(['toggle', 'copy', 'copy-code', 'edit', 'delete'])

/**
 * 对外可打开的完整地址。
 *
 * 后端 `link.url` 是演示占位域名 `space.zhiyuan.dev`（不可解析，且有测试锁定该口径），
 * 直接复制出去访客一定打不开。这里统一用**当前站点**拼公开页路径：
 * 本地是 `http://localhost:8000/s/{code}`，部署后是真实域名 + `/s/{code}`。
 */
const publicUrl = computed(() => `${window.location.origin}/s/${props.link.code}`)

/**
 * 把文本写进剪贴板。
 * @param {string} text 要复制的内容
 * @returns {Promise<boolean>} 是否成功
 */
async function writeClipboard(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const helper = document.createElement('textarea')
      helper.value = text
      document.body.appendChild(helper)
      helper.select()
      document.execCommand('copy')
      document.body.removeChild(helper)
    }
    return true
  } catch (error) {
    return false
  }
}

/** 复制完整链接（当前站点可打开的地址，不是演示占位域名）。 */
async function copyUrl() {
  const ok = await writeClipboard(publicUrl.value)
  emit('copy', ok ? publicUrl.value : '')
}

/** 复制提取码（只有 `need_code` 且码存在时才渲染这个按钮）。 */
async function copyCode() {
  const code = props.link.access_code
  if (!code) return
  const ok = await writeClipboard(code)
  emit('copy-code', ok ? code : '')
}
</script>

<template>
  <article class="card link-card">
    <div class="link-card__head">
      <h3 class="link-card__title">{{ link.title }}</h3>
      <span class="badge" :class="`badge--${link.status_tone}`">{{ link.status_text }}</span>
    </div>

    <div class="link-card__url">
      <a
        class="mono link-card__link"
        :href="`/s/${link.code}`"
        target="_blank"
        rel="noopener"
        title="点击在站内打开；复制出去的是当前站点可直接访问的完整地址"
      >{{ publicUrl }}</a>
      <button type="button" class="btn btn--ghost btn--sm" @click="copyUrl">复制链接</button>
    </div>

    <div v-if="link.need_code && link.access_code" class="link-card__code">
      <span class="link-card__code-label">提取码</span>
      <span class="mono link-card__code-value">{{ link.access_code }}</span>
      <button type="button" class="btn btn--ghost btn--sm" @click="copyCode">复制提取码</button>
    </div>

    <ul class="link-card__notes">
      <li>
        <Icon name="clock" :size="13" />
        <span>{{ link.expiry_text }}<template v-if="link.need_code"> · 需提取码</template></span>
      </li>
      <li>
        <Icon name="eye" :size="13" />
        <span>{{ link.mode_text }}</span>
      </li>
    </ul>

    <div class="link-card__foot">
      <button type="button" class="btn btn--quiet btn--sm" @click="emit('edit', link)">
        编辑设置
      </button>
      <button
        v-if="canReshare"
        type="button"
        class="btn btn--quiet btn--sm link-card__danger"
        :aria-label="`删除共享链接 ${link.title}`"
        @click="emit('delete', link)"
      >
        删除
      </button>
      <button
        v-if="canReshare"
        type="button"
        class="btn btn--quiet btn--sm"
        @click="emit('toggle', { id: link.id, status: link.status === 'active' ? 'disabled' : 'active' })"
      >
        {{ link.status === 'active' ? '停用' : '启用' }}
      </button>
    </div>
  </article>
</template>

<style scoped>
/*
 * 链接文本：允许折行（原来 `truncate` 会把 `design-a7f3` 的尾巴切掉，
 * 而尾巴正是唯一能区分两条链接的部分）。
 */
.link-card__link {
  flex: 1;
  min-width: 0;
  color: var(--color-text);
  font-size: var(--text-sm);
  text-decoration: none;
  overflow-wrap: anywhere;
  border-bottom: 1px solid transparent;
}

.link-card__link:hover {
  color: var(--color-moss-strong);
  border-bottom-color: var(--color-moss);
}

.link-card__link:focus-visible {
  outline: 2px solid var(--color-focus);
  outline-offset: 2px;
}

/* 提取码一行：与链接行同一张"纸"的视觉，但用浅底色区分它是另一件事 */
.link-card__code {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  padding: var(--space-1, 4px) var(--space-3, 12px);
  margin-bottom: var(--space-2, 8px);
  border-radius: var(--radius-control, 10px);
  background: var(--color-success-bg);
}

.link-card__code-label {
  font-size: var(--text-xs, 11px);
  color: var(--color-text-muted);
}

.link-card__code-value {
  flex: 1;
  min-width: 0;
  font-size: var(--text-body, 15px);
  letter-spacing: 0.16em;
  color: var(--color-success);
}

/* 删除和「停用」挨着放，用颜色而不是位置区分后果轻重 */
.link-card__danger {
  color: var(--color-danger);
}
</style>
