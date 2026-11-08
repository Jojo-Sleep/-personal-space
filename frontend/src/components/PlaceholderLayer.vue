<script setup>
/**
 * 演示版「占位功能说明层」：结构与 `base.html` 的 `#placeholder-layer` 完全一致
 * （`placeholder-layer` / `__card` / `__head` / `__title` / `__text` / `__foot`）。
 *
 * 点击遮罩、Esc 或任一按钮收起；埋点由 `ui.openPlaceholder()` 顺手完成。
 */
import { computed } from 'vue'

import Icon from './Icon.vue'
import { useUiStore } from '@/stores/ui'
import { useAuthStore } from '@/stores/auth'

const ui = useUiStore()
const auth = useAuthStore()

const title = computed(() => `${ui.placeholder.feature || '该功能'} · 演示版说明`)
</script>

<template>
  <Teleport to="body">
    <div
      v-if="ui.placeholder.open"
      class="placeholder-layer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="placeholder-title"
      @click.self="ui.closePlaceholder()"
    >
      <div class="placeholder-layer__card">
        <div class="placeholder-layer__head">
          <h2 id="placeholder-title" class="placeholder-layer__title">{{ title }}</h2>
          <button
            type="button"
            class="btn btn--quiet btn--sm"
            aria-label="关闭"
            @click="ui.closePlaceholder()"
          >
            关闭
          </button>
        </div>
        <p class="placeholder-layer__text">{{ ui.placeholder.message }}</p>
        <p class="meta">依赖：{{ ui.placeholder.dep || '对应的外部服务' }} · {{ auth.brand.demo_badge }}</p>
        <div class="placeholder-layer__foot">
          <button type="button" class="btn btn--primary btn--sm" @click="ui.closePlaceholder()">
            <Icon name="check" :size="14" />
            知道了
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
