<script setup>
/**
 * 空壳布局：只有一个 `<main class="page">` 插槽。
 *
 * 供登录页、设计令牌页、404 与根路径分流使用（这些页面不需要侧栏）。
 */
</script>

<template>
  <main class="page" id="main">
    <slot />
  </main>
</template>
