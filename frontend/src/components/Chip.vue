<script setup>
/**
 * 筛选胶囊：`chip` / `chip--active` + 计数角标。
 *
 * 有 `to` 时渲染成 `<router-link>`（等价于 Jinja 宏里的 href 分支），否则是按钮。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 文案。 */
  label: { type: String, default: '' },
  /** 计数（`null` 表示不显示角标）。 */
  count: { type: [Number, String], default: null },
  /** 是否选中。 */
  active: { type: Boolean, default: false },
  /** 路由目标（为空则为按钮）。 */
  to: { type: [String, Object], default: '' },
})

const emit = defineEmits(['click'])

const classes = computed(() => (props.active ? 'chip chip--active' : 'chip'))
const hasCount = computed(() => props.count !== null && props.count !== undefined && props.count !== '')
</script>

<template>
  <router-link v-if="to" :class="classes" :to="to">
    {{ label }}<span v-if="hasCount" class="chip__count">{{ count }}</span>
  </router-link>
  <button v-else type="button" :class="classes" @click="emit('click')">
    {{ label }}<span v-if="hasCount" class="chip__count">{{ count }}</span>
  </button>
</template>
