<script setup>
/**
 * 占位页组件：本轮的 11 个未完成视图共用。
 *
 * 目的只有一个 —— 路由能到、不报错、并明确告诉使用者"下一轮补齐"，
 * 不复制任何真实页面结构（避免下一轮的重写成本）。
 */
import Icon from './Icon.vue'

defineProps({
  /** 页面标题。 */
  title: { type: String, default: '即将上线' },
  /** 一句话说明这一页将提供什么。 */
  desc: { type: String, default: '' },
  /** 计划批次（例如 "第 2 轮 · 批次 ③"）。 */
  batch: { type: String, default: '' },
  /** 依赖接口提示。 */
  api: { type: String, default: '' },
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-head__title">{{ title }}</h1>
        <p class="page-head__sub">{{ desc }}</p>
      </div>
    </div>

    <section class="card">
      <div class="card__body spa-placeholder">
        <p class="meta">
          <Icon name="clock" :size="14" />
          本页在 Vue 改造的分批计划中排在<strong>{{ batch || '下一轮' }}</strong
          >，当前为占位组件（可路由、不报错）。
        </p>
        <p v-if="api" class="meta">将调用的接口：{{ api }}</p>
        <p class="meta">已有的外壳、主题、快捷键、占位说明层在本页同样可用。</p>
      </div>
    </section>
  </div>
</template>
