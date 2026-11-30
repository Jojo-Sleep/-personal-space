<script setup>
/**
 * 右键菜单（资源管理器式）。
 *
 * 为什么不用原生 `<button>` 弹层而是自己定位：菜单必须出现在**鼠标位置**，
 * 而不是某个元素的边框旁边；同时要处理"贴着屏幕右下角被截断"的情况
 * （先按鼠标位置画出来，量到真实尺寸再往里收）。
 *
 * 交互约定：
 *   - 点菜单项 → `select(key)`，组件自己发 `close`；
 *   - 点菜单外任意位置 / 滚轮 / Esc / 窗口失焦 → `close`；
 *   - 用 `mousedown` 而不是 `click` 判断"外面"：mousedown 先于 click，
 *     否则点击外部时菜单还没关，目标元素已经先吃到一次 click（双击穿透）。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

import Icon from '@/components/Icon.vue'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 鼠标位置（clientX / clientY）。 */
  x: { type: Number, default: 0 },
  y: { type: Number, default: 0 },
  /**
   * 菜单项：`{key, label, icon?, danger?, disabled?, hint?}`；
   * `{separator: true}` 渲染一条分隔线。
   */
  items: { type: Array, default: () => [] },
})

const emit = defineEmits(['select', 'close'])

const menuEl = ref(null)
/** 修正后的位置（先原样摆出来，量到尺寸再收进视口）。 */
const pos = ref({ left: 0, top: 0 })
/** 打开时刻：用来忽略"刚打开就飘进来的滚动事件"（见 `onOutside`）。 */
const openedAt = ref(0)

/** 视口内边距，避免菜单贴边到完全看不见阴影。 */
const MARGIN = 8

/** 打开后这段时间内收到的 scroll 视为"上一帧的余波"，不关菜单。 */
const SETTLE_MS = 220

/**
 * 按鼠标位置摆好菜单，越界时内收。
 */
async function place() {
  pos.value = { left: props.x, top: props.y }
  await nextTick()
  const el = menuEl.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  pos.value = {
    left: Math.max(MARGIN, Math.min(props.x, window.innerWidth - rect.width - MARGIN)),
    top: Math.max(MARGIN, Math.min(props.y, window.innerHeight - rect.height - MARGIN)),
  }
}

/**
 * 点菜单项。
 * @param {object} item 菜单项
 */
function pick(item) {
  if (item.disabled || item.separator) return
  emit('select', item.key)
  emit('close')
}

/**
 * 点到菜单外面（含滚动、Esc、窗口缩放）就关掉。
 *
 * 为什么要 `SETTLE_MS` 的宽限：右键的目标行常常是刚被 `scrollIntoView` 滚进来的，
 * 那次滚动的事件会**晚于** click 派发到达 window。没有宽限时菜单会"闪一下就没了"，
 * 表现为"右键没反应"。超过宽限后的滚动仍按惯例关闭（菜单位置会随滚动失真）。
 *
 * @param {MouseEvent|KeyboardEvent|Event} event 事件
 */
function onOutside(event) {
  if (event.type === 'keydown' && event.key !== 'Escape') return
  if (event.type === 'mousedown' && menuEl.value && menuEl.value.contains(event.target)) return
  if (event.type === 'scroll' && performance.now() - openedAt.value < SETTLE_MS) return
  emit('close')
}

/** 滚动时菜单位置就不对了，直接关。 */
function onScroll() {
  if (performance.now() - openedAt.value < SETTLE_MS) return
  emit('close')
}

watch(
  () => props.open,
  (open) => {
    const events = ['mousedown', 'keydown', 'scroll', 'resize']
    if (open) {
      openedAt.value = performance.now()
      place()
      events.forEach((name) => window.addEventListener(name, onOutside, true))
      window.addEventListener('scroll', onScroll, true)
    } else {
      events.forEach((name) => window.removeEventListener(name, onOutside, true))
      window.removeEventListener('scroll', onScroll, true)
    }
  },
)

onBeforeUnmount(() => {
  ;['mousedown', 'keydown', 'scroll', 'resize'].forEach((name) =>
    window.removeEventListener(name, onOutside, true),
  )
  window.removeEventListener('scroll', onScroll, true)
})

/** 菜单样式（固定定位 + 视口内坐标）。 */
const style = computed(() => ({ left: `${pos.value.left}px`, top: `${pos.value.top}px` }))
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      ref="menuEl"
      class="context-menu"
      :style="style"
      role="menu"
      aria-label="文件操作"
      @contextmenu.prevent
    >
      <template v-for="(item, index) in items" :key="item.key || `sep-${index}`">
        <div v-if="item.separator" class="context-menu__sep" role="separator"></div>
        <button
          v-else
          type="button"
          role="menuitem"
          class="context-menu__item"
          :class="{ 'context-menu__item--danger': item.danger }"
          :disabled="item.disabled"
          @click="pick(item)"
        >
          <Icon v-if="item.icon" :name="item.icon" :size="14" class="context-menu__icon" />
          <span class="context-menu__label truncate">{{ item.label }}</span>
          <span v-if="item.hint" class="context-menu__hint">{{ item.hint }}</span>
        </button>
      </template>
    </div>
  </Teleport>
</template>

<style scoped>
.context-menu {
  position: fixed;
  /* 比弹窗高一层：菜单是从对话框/预览上"长出来"的，被盖住就等于没反应 */
  z-index: calc(var(--z-modal, 50) + 1);
  min-width: 188px;
  max-width: 260px;
  padding: 4px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: 10px;
  box-shadow: 0 10px 28px var(--color-shadow);
}

.context-menu__item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 9px;
  border: 0;
  border-radius: 6px;
  background: none;
  color: var(--color-text);
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
}

.context-menu__item:hover:not(:disabled) {
  background: var(--color-surface-3);
}

.context-menu__item:disabled {
  color: var(--color-text-faint);
  cursor: not-allowed;
}

.context-menu__item--danger {
  color: var(--color-danger);
}

.context-menu__item--danger:hover:not(:disabled) {
  background: var(--color-warn-bg);
}

.context-menu__icon {
  flex: 0 0 auto;
  color: var(--color-text-muted);
}

.context-menu__item--danger .context-menu__icon {
  color: var(--color-danger);
}

.context-menu__label {
  flex: 1;
  min-width: 0;
}

.context-menu__hint {
  flex: 0 0 auto;
  font-size: 10.5px;
  color: var(--color-text-faint);
  font-family: var(--font-mono);
}

.context-menu__sep {
  height: 1px;
  margin: 4px 6px;
  background: var(--color-border);
}
</style>
