<script setup>
/**
 * 分享链接卡：与 `spaces/detail.html` 的 `.link-card` 结构一致。
 *
 * 复制动作优先 `navigator.clipboard`，不可用时回落到 `document.execCommand`。
 */
import Icon from './Icon.vue'

const props = defineProps({
  /** 链接数据（`/api/spaces/{id}` 的 `links[i]`）。 */
  link: { type: Object, required: true },
  /** 是否可启用/停用（RESHARE 权限）。 */
  canReshare: { type: Boolean, default: false },
})

const emit = defineEmits(['toggle', 'copy', 'placeholder'])

/**
 * 复制链接。
 */
async function copyUrl() {
  const url = props.link.url
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(url)
    } else {
      const helper = document.createElement('textarea')
      helper.value = url
      document.body.appendChild(helper)
      helper.select()
      document.execCommand('copy')
      document.body.removeChild(helper)
    }
    emit('copy', url)
  } catch (error) {
    emit('copy', '')
  }
}
</script>

<template>
  <article class="card link-card">
    <div class="link-card__head">
      <h3 class="link-card__title">{{ link.title }}</h3>
      <span class="badge" :class="`badge--${link.status_tone}`">{{ link.status_text }}</span>
    </div>

    <div class="link-card__url">
      <span class="mono truncate">{{ link.url }}</span>
      <button type="button" class="btn btn--ghost btn--sm" @click="copyUrl">复制</button>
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
      <button
        type="button"
        class="btn btn--quiet btn--sm"
        @click="emit('placeholder', { feature: '编辑分享设置', dep: '分享策略中心' })"
      >
        编辑设置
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
