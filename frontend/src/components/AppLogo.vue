<script setup>
/**
 * 应用标识（品牌 mark）：两个错位叠放的圆角方框。
 *
 * 语义：「共享空间」= 一个空间里容纳另一个被共享出来的空间。后框是"我的空间"，
 * 前框是"共享出去的那一份"，交集处的半透明填充强调两者重合的部分。
 *
 * 技术约束：
 * - 全部用 `currentColor`，不写死颜色 —— 浅底侧栏（`--color-text`）与深底
 *   登录页左栏（`--color-surface`）都能自动取到正确的前景色；
 * - 交集用 `fill-opacity` 而不是背景色，因此不依赖所在容器的底色；
 * - 24 视框下最细线 2px，缩到 22 / 32（favicon）仍清晰，不做细节堆叠。
 */
defineProps({
  /** 渲染尺寸（px）；CSS 的 width/height 优先级更高，可覆盖。 */
  size: { type: [Number, String], default: 24 },
})
</script>

<template>
  <svg
    class="app-logo"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    aria-hidden="true"
    focusable="false"
  >
    <rect
      x="2.5"
      y="2.5"
      width="13"
      height="13"
      rx="3.5"
      stroke="currentColor"
      stroke-width="2"
    />
    <rect
      x="8.5"
      y="8.5"
      width="13"
      height="13"
      rx="3.5"
      stroke="currentColor"
      stroke-width="2"
      fill="currentColor"
      fill-opacity="0.16"
    />
  </svg>
</template>
