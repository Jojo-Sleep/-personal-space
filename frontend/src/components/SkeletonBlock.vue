<script setup>
/**
 * 骨架块：首屏取数期间占位。
 *
 * 用 `.spa-skeleton` / `.spa-skeleton__bar`（spa.css 独有），不覆盖 app.css 的类。
 */
defineProps({
  /** 占位行数。 */
  rows: { type: Number, default: 4 },
})
</script>

<template>
  <div class="card">
    <div class="spa-skeleton" role="status" aria-live="polite" aria-label="加载中">
      <span class="spa-skeleton__bar spa-skeleton__bar--title"></span>
      <span
        v-for="index in rows"
        :key="index"
        class="spa-skeleton__bar"
        :class="{ 'spa-skeleton__bar--short': index % 3 === 0 }"
      ></span>
    </div>
  </div>
</template>
