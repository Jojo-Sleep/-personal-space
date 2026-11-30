<script setup>
/**
 * 唯一图标入口：把 `app/templates/macros.html` 的 `paths` 字典（44 个内联 SVG）搬到 Vue。
 *
 * 保留原属性：`viewBox="0 0 24 24"`、`fill="none"`、`stroke="currentColor"`、
 * `stroke-width="1.6"`、`stroke-linecap/linejoin="round"`、`aria-hidden="true"`。
 * 少一个图标就会有一个页面出现空白方块，所以这里一个都不能删。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 图标名（未知名字回落到 file，与 Jinja 宏的 `paths.get(name) or paths['file']` 一致）。 */
  name: { type: String, default: 'file' },
  /** 边长（px）。 */
  size: { type: [Number, String], default: 18 },
  /** 追加的类名。 */
  cls: { type: String, default: '' },
})

/** 图标路径表（原样迁移）。 */
const PATHS = Object.freeze({
  home: '<path d="M3 10.6 12 3l9 7.6V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M8 13h8M8 17h5"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  users:
    '<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5"/><path d="M16.5 6.3a3 3 0 0 1 0 5.4"/><path d="M18 20c0-2.4-.8-4-2.2-4.9"/>',
  trash:
    '<path d="M4 7h16"/><path d="M9 7V5h6v2"/><path d="M6 7l1 13h10l1-13"/><path d="M10 11v6M14 11v6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.6-3.6"/>',
  upload: '<path d="M12 16V4"/><path d="M7 9l5-5 5 5"/><path d="M4 20h16"/>',
  download: '<path d="M12 4v12"/><path d="M7 11l5 5 5-5"/><path d="M4 20h16"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/>',
  moon: '<path d="M20 14.4A8.4 8.4 0 1 1 9.6 4a6.9 6.9 0 0 0 10.4 10.4z"/>',
  image:
    '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.6"/><path d="M4 17l4.5-4.5 4 4 3-3L20 18"/>',
  file: '<path d="M13 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9z"/><path d="M13 3v6h6"/>',
  /* 三种 Office 文档图标共用 `doc` 的外轮廓，靠内部符号区分类型：
     用户在树里靠形状而不是读扩展名来认文件，轮廓一致时更容易一眼归类。 */
  word:
    '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M8 12h3M8 15h5"/>',
  excel:
    '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M8 12h8M8 15h8M12 12v6"/>',
  ppt:
    '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M10 12l5 3-5 3z"/>',
  video: '<rect x="3" y="5" width="13" height="14" rx="2"/><path d="M16 10l5-3v10l-5-3z"/>',
  archive:
    '<rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9"/><path d="M10 13h4"/>',
  'chevron-right': '<path d="M9 6l6 6-6 6"/>',
  'chevron-left': '<path d="M15 6l-6 6 6 6"/>',
  'chevron-down': '<path d="M6 9l6 6 6-6"/>',
  link: '<path d="M10.5 13.5a4 4 0 0 0 5.7 0l2.3-2.3a4 4 0 0 0-5.7-5.7l-1.3 1.3"/><path d="M13.5 10.5a4 4 0 0 0-5.7 0L5.5 12.8a4 4 0 0 0 5.7 5.7l1.3-1.3"/>',
  check: '<path d="M4.5 12.5l5 5 10-11"/>',
  more: '<circle cx="5.5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="18.5" cy="12" r="1.4"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
  star: '<path d="M12 3.6l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.8-5.2 2.8 1-5.8-4.3-4.1 5.9-.9z"/>',
  code: '<path d="M8.5 6L3.5 12l5 6"/><path d="M15.5 6l5 6-5 6"/>',
  shield: '<path d="M12 3l8 3v6c0 4.9-3.4 8-8 9-4.6-1-8-4.1-8-9V6z"/>',
  lock: '<rect x="4.5" y="10" width="15" height="10" rx="2"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10"/>',
  eye: '<path d="M2.5 12S6 6 12 6s9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z"/><circle cx="12" cy="12" r="2.6"/>',
  'eye-off':
    '<path d="M3 3l18 18"/><path d="M10.6 6.3A9.9 9.9 0 0 1 12 6c6 0 9.5 6 9.5 6a17 17 0 0 1-3.2 3.8"/><path d="M6.5 7.9A16.6 16.6 0 0 0 2.5 12S6 18 12 18c1.4 0 2.7-.3 3.9-.8"/>',
  warning: '<path d="M12 4l9 16H3z"/><path d="M12 10v4.5"/><path d="M12 17.6h.01"/>',
  ban: '<circle cx="12" cy="12" r="8.5"/><path d="M6.2 17.8L17.8 6.2"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  filter: '<path d="M3.5 5h17l-6.5 7.5V20l-4-2.2v-5.3z"/>',
  flag: '<path d="M5.5 21V4"/><path d="M5.5 4.8h8.6l-1 2.9h5.9l-1.9 4.6 1.9 4.6H5.5"/>',
  logout: '<path d="M14.5 12H4"/><path d="M8 8l-4 4 4 4"/><path d="M14.5 4H19a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4.5"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3.5 7l8.5 6 8.5-6"/>',
  globe:
    '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17"/><path d="M12 3.5c2.6 2.6 3.9 5.5 3.9 8.5s-1.3 5.9-3.9 8.5c-2.6-2.6-3.9-5.5-3.9-8.5s1.3-5.9 3.9-8.5z"/>',
  key: '<circle cx="8" cy="14" r="4"/><path d="M11 11l8-8"/><path d="M16.5 2.5l3 3"/><path d="M14 5l3 3"/>',
  inbox: '<path d="M4 13l2-7h12l2 7v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/><path d="M4 13h4l1 2h6l1-2h4"/>',
  bell: '<path d="M6.5 10a5.5 5.5 0 0 1 11 0c0 4 1.5 5.5 1.5 5.5H5S6.5 14 6.5 10z"/><path d="M10 19a2 2 0 0 0 4 0"/>',
  settings:
    '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3 1a7 7 0 0 0-2-1.2L14.2 3H9.8l-.4 2.6a7 7 0 0 0-2 1.2l-2.3-1-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 2 1.2l.4 2.7h4.4l.4-2.7a7 7 0 0 0 2-1.2l2.3 1 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z"/>',
  pie: '<path d="M12 3.5v8.5h8.5A8.5 8.5 0 0 1 12 3.5z"/><path d="M20.5 12A8.5 8.5 0 1 1 12 3.5"/>',
  /* 查看器专用：编辑、图片缩放、全屏适配、音频 */
  pencil: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  /* 右键菜单专用 */
  copy:
    '<rect x="8.5" y="8.5" width="11" height="11" rx="2"/><path d="M15.5 8.5V6a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2.5"/>',
  paste:
    '<path d="M9 4.5h6"/><rect x="5.5" y="4.5" width="13" height="16" rx="2"/><path d="M9 9h6M9 13h6M9 17h3"/>',
  'zoom-in':
    '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.6-3.6"/><path d="M11 8.2v5.6M8.2 11h5.6"/>',
  'zoom-out': '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.6-3.6"/><path d="M8.2 11h5.6"/>',
  expand:
    '<path d="M9 4H4v5"/><path d="M15 4h5v5"/><path d="M15 20h5v-5"/><path d="M9 20H4v-5"/>',
  musical:
    '<circle cx="7" cy="17.5" r="2.6"/><circle cx="18" cy="15.5" r="2.6"/><path d="M9.6 17.5V7l11-2v10.5"/>',
  'user-check':
    '<circle cx="9.5" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.9-5.5 6.5-5.5 1.2 0 2.3.2 3.2.7"/><path d="M15.5 17l2 2 4-4"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
})

const markup = computed(() => PATHS[props.name] || PATHS.file)
const classes = computed(() => (props.cls ? `icon ${props.cls}` : 'icon'))
</script>

<template>
  <svg
    :class="classes"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.6"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
    v-html="markup"
  />
</template>
