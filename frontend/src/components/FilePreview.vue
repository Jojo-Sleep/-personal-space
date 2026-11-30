<script setup>
/**
 * 文件内容渲染器：把「纯文本 / 图片 / 音视频」画成**接近 WPS 打开时的样子**。
 *
 * 为什么单独抽一个组件：右栏的小预览与弹窗里的大预览必须是同一套渲染规则，
 * 否则同一个 xlsx 在两处列宽、页码、段落间距全不一样，用户会以为看的是两份文件。
 * 差异只由 `variant` 决定（`inline` 紧凑、`board` 铺开），解析规则一份。
 *
 * 三类"纸"（Word 页 / Excel 表 / PPT 幻灯片）都用 `--color-paper`：
 * 深色主题下纸张也必须是白的——WPS 深色模式同样把纸留白，反色纸面反而看不清排版。
 *
 * 本组件**只读**：编辑能力在 `FileViewer` 里，因为编辑需要保存/取消/校验，
 * 属于"窗口级"交互，塞进预览组件会让它同时背两种状态。
 */
import { computed } from 'vue'

import Icon from '@/components/Icon.vue'
import { columnName, parseSheet, parseSlides } from '@/utils/officeText'

const props = defineProps({
  /** `word` / `excel` / `ppt` / `text` / `image` / `video` / `audio` / `unsupported`。 */
  kind: { type: String, default: 'unsupported' },
  /** 文件名（图片 alt、音视频标题）。 */
  name: { type: String, default: '' },
  /** 纯文本内容（Office 三类与文本类）。 */
  text: { type: String, default: '' },
  /**
   * Word 的受限富文本（后端 `office.sanitize_html` 消毒后的结果）。
   *
   * 信任关系说明：这里用 `v-html` 渲染**唯一**的理由是后端已经做过白名单消毒
   * （只留 p/h1-h3/ul/ol/li/span/b/strong/i/em/u/s/strike/br + 7 个 style 声明，
   * `script/style` 连内容一起丢、`on*`/`href`/`src` 全丢）。所以本组件**不得**
   * 接收任何未经后端处理、直接来自用户上传文件的 HTML——那才是 XSS 入口。
   * 为空时退回按 `text` 逐行渲染，老数据（纯文本存下来的 docx）也能正常显示。
   */
  html: { type: String, default: '' },
  /** 图片地址（`/api/files/{id}/raw`，缺失时后端会给占位底图）。 */
  imageUrl: { type: String, default: '' },
  /** 音视频地址。 */
  mediaUrl: { type: String, default: '' },
  /** 降级提示（占位文件 / 损坏 / 不支持预览）。 */
  hint: { type: String, default: '' },
  /** 内容是否被截断（只影响底部提示，不改渲染）。 */
  truncated: { type: Boolean, default: false },
  /** `inline` 右栏小预览 / `board` 弹窗大预览。 */
  variant: { type: String, default: 'inline' },
  /**
   * Word 纸张的缩放倍率（1 = 100%）。
   *
   * 为什么缩放落在"纸"上而不是外层容器：`.fp__paper--doc` 是固定 720×1018 的
   * A4 纸，缩放它才是用户心里的"放大纸张"；缩外层容器会把滚动区域一起缩放，
   * 滚动条位置与内容对不上。
   */
  zoom: { type: Number, default: 1 },
})

/**
 * `media-error`：图片/音视频的字节取不到（占位文件、损坏、格式不支持）时抛出，
 * 由父组件决定是退回提示面板还是继续显示破图。组件自己不改状态——
 * 它没有"缺失之后该显示什么"的上下文。
 */
const emit = defineEmits(['media-error'])

/**
 * 渲染规模上限与"最少画多少"。
 *
 * 上限：内联预览刻意只画前几行——右栏高度有限，一次渲染 5000 行既慢又没人能看。
 * 下限：表格软件打开就有一整片空网格，只画有数据的 5 行会像"渲染失败"，
 * 所以按变体补足空白行列，视觉上才是一张表。
 */
const LIMITS = {
  inline: { rows: 16, cols: 8, minRows: 14, minCols: 7 },
  board: { rows: 300, cols: 26, minRows: 22, minCols: 10 },
}

const limit = computed(() => LIMITS[props.variant] || LIMITS.inline)

/** 纯文本是否为空（空内容不画空白纸张，直接给提示，否则用户以为渲染失败）。 */
const hasText = computed(() => Boolean(String(props.text || '').trim()))

/** Word 富文本是否可用（只有 word + 后端给了 html 才走 v-html 分支）。 */
const hasRich = computed(() => props.kind === 'word' && Boolean(String(props.html || '').trim()))

/** Word 纸张的缩放样式（`zoom` 会参与布局计算，滚动区域能跟着变大）。 */
const docStyle = computed(() =>
  props.zoom && props.zoom !== 1 ? { zoom: String(props.zoom) } : null,
)

/** 段落（Word / 文本一行一段，与后端的「一行一段」映射一致）。 */
const paragraphs = computed(() => String(props.text || '').split('\n'))

/** 表格二维数组（仅 excel 解析）。 */
const sheet = computed(() => (props.kind === 'excel' ? parseSheet(props.text) : []))

/** 有数据的行（已按上限截断）。 */
const dataRows = computed(() => sheet.value.slice(0, limit.value.rows))

/** 有数据的列数（已按上限截断）。 */
const dataCols = computed(() =>
  Math.min(Math.max(1, ...sheet.value.map((row) => row.length)), limit.value.cols),
)

/** 实际渲染的行数：数据行 + 补足到下限的空白行。 */
const sheetRows = computed(() => Math.max(dataRows.value.length, limit.value.minRows))

/** 实际渲染的列数（同上）。 */
const sheetCols = computed(() => Math.max(dataCols.value, limit.value.minCols))

/** 是否因为超限被裁掉了行 / 列（提示用，补的空白行不算）。 */
const sheetClipped = computed(
  () =>
    sheet.value.length > dataRows.value.length ||
    sheet.value.some((row) => row.length > dataCols.value),
)

/**
 * 单元格文本。
 * @param {number} rowIndex 行号
 * @param {number} colIndex 列号
 * @returns {string} 文本
 */
function cellAt(rowIndex, colIndex) {
  return sheet.value[rowIndex]?.[colIndex] ?? ''
}

/** 幻灯片（仅 ppt 解析）。 */
const slides = computed(() => (props.kind === 'ppt' ? parseSlides(props.text).slice(0, limit.value.rows) : []))

/** 兜底提示文案（没内容时才显示）。 */
const fallbackHint = computed(() => {
  if (props.hint) return props.hint
  if (props.kind === 'unsupported') return '该类型不支持在线预览，可下载后用本地应用打开'
  return '这个文件还没有内容'
})
</script>

<template>
  <div class="fp" :class="`fp--${variant}`">
    <!-- 图片：铺满舞台，点击由父组件决定是否放大 -->
    <div v-if="kind === 'image'" class="fp__stage">
      <img
        v-if="imageUrl"
        class="fp__img"
        :src="imageUrl"
        :alt="name"
        loading="lazy"
        @error="emit('media-error')"
      />
      <div v-else class="fp__fallback">
        <Icon name="image" :size="24" />
        <p class="meta">{{ fallbackHint }}</p>
      </div>
    </div>

    <!-- 视频 / 音频 -->
    <div v-else-if="kind === 'video' || kind === 'audio'" class="fp__stage">
      <video
        v-if="kind === 'video' && mediaUrl"
        class="fp__media"
        :src="mediaUrl"
        controls
        playsinline
        preload="metadata"
        @error="emit('media-error')"
      ></video>
      <audio
        v-else-if="kind === 'audio' && mediaUrl"
        class="fp__audio"
        :src="mediaUrl"
        controls
        @error="emit('media-error')"
      ></audio>
      <div v-else class="fp__fallback">
        <Icon :name="kind === 'video' ? 'video' : 'musical'" :size="24" />
        <p class="meta">{{ fallbackHint }}</p>
      </div>
    </div>

    <!-- Word：一张白纸；有富文本就按受限 HTML 渲染（保留字体/字号/颜色/对齐/列表） -->
    <div v-else-if="kind === 'word'" class="fp__scroll">
      <article v-if="hasRich || hasText" class="fp__paper fp__paper--doc" :style="docStyle">
        <div v-if="hasRich" class="fp__rich" v-html="html"></div>
        <template v-else>
          <p v-for="(line, index) in paragraphs" :key="index" class="fp__para">{{ line }}</p>
        </template>
      </article>
      <div v-else class="fp__fallback">
        <Icon name="word" :size="24" />
        <p class="meta">{{ fallbackHint }}</p>
      </div>
    </div>

    <!-- Excel：列标 + 行号 + 网格，与 WPS 表格的第一印象一致 -->
    <div v-else-if="kind === 'excel'" class="fp__scroll">
      <div v-if="hasText" class="fp__paper fp__paper--sheet">
        <table class="fp__sheet">
          <thead>
            <tr>
              <th class="fp__sheet-corner" scope="col"></th>
              <th v-for="col in sheetCols" :key="`h${col}`" class="fp__sheet-col" scope="col">
                {{ columnName(col - 1) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="rowIndex in sheetRows" :key="`r${rowIndex}`">
              <th class="fp__sheet-rowno" scope="row">{{ rowIndex }}</th>
              <td v-for="col in sheetCols" :key="`c${rowIndex}-${col}`" class="fp__sheet-cell">
                {{ cellAt(rowIndex - 1, col - 1) }}
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="sheetClipped" class="fp__clip meta">
          预览仅显示前 {{ dataRows.length }} 行 · {{ dataCols }} 列
        </p>
      </div>
      <div v-else class="fp__fallback">
        <Icon name="excel" :size="24" />
        <p class="meta">{{ fallbackHint }}</p>
      </div>
    </div>

    <!-- PPT：一页一张 16:9 幻灯片，标题 + 要点 -->
    <div v-else-if="kind === 'ppt'" class="fp__scroll fp__scroll--slides">
      <template v-if="hasText">
        <section v-for="(slide, index) in slides" :key="index" class="fp__slide">
          <h4 class="fp__slide-title">{{ slide.title || `第 ${index + 1} 页` }}</h4>
          <ul v-if="slide.bullets.length" class="fp__slide-body">
            <li v-for="(bullet, bulletIndex) in slide.bullets" :key="bulletIndex">
              {{ bullet || '\u00a0' }}
            </li>
          </ul>
          <span class="fp__slide-no">{{ index + 1 }} / {{ slides.length }}</span>
        </section>
      </template>
      <div v-else class="fp__fallback">
        <Icon name="ppt" :size="24" />
        <p class="meta">{{ fallbackHint }}</p>
      </div>
    </div>

    <!-- 文本 / 代码 -->
    <div v-else-if="kind === 'text'" class="fp__scroll">
      <pre v-if="hasText" class="fp__paper fp__paper--text fp__text">{{ text }}</pre>
      <div v-else class="fp__fallback">
        <Icon name="doc" :size="24" />
        <p class="meta">{{ fallbackHint }}</p>
      </div>
    </div>

    <!-- 认不出的类型（zip / pdf / psd…） -->
    <div v-else class="fp__fallback fp__fallback--block">
      <Icon name="file" :size="26" />
      <p class="meta">{{ fallbackHint }}</p>
    </div>
  </div>
</template>

<style scoped>
.fp {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  flex: 1;
}

/* ---- 图片 / 音视频舞台 ---- */
.fp__stage {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: center;
  min-height: 0;
  min-width: 0;
  padding: 8px;
  border-radius: 8px;
  background: var(--color-surface-3);
  overflow: auto;
}

.fp__img {
  display: block;
  max-width: 100%;
  max-height: 100%;
  border-radius: 6px;
  box-shadow: 0 1px 3px var(--color-shadow);
}

.fp--board .fp__img {
  /* 大窗里图片按容器等比铺开，不再受右栏的窄宽限制 */
  max-height: calc(100vh - 220px);
}

.fp__media {
  width: 100%;
  max-height: calc(100% - 8px);
  border-radius: 6px;
  background: var(--color-ink);
}

.fp__audio {
  width: min(520px, 100%);
}

/* ---- 滚动容器：纸张比容器宽时可以横向滚动，而不是把布局撑破 ---- */
.fp__scroll {
  flex: 1;
  min-height: 0;
  min-width: 0;
  overflow: auto;
  padding: 10px;
}

.fp--board .fp__scroll {
  padding: 20px;
}

.fp__scroll--slides {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---- 三种"纸" ---- */
.fp__paper {
  margin: 0 auto;
  box-sizing: border-box;
  background: var(--color-paper);
  color: var(--color-ink);
  border-radius: 4px;
  box-shadow: 0 1px 4px var(--color-shadow), 0 0 0 1px var(--color-border);
}

/* Word 页：内联时铺满右栏（纸比内容矮会显得没渲染完）；
   弹窗里按 **A4 比例**（210:297）给一页纸，配合更深的桌面，就是 WPS 打开时的样子 */
.fp__paper--doc {
  padding: 22px 20px;
  max-width: 760px;
  min-height: 100%;
  font-size: 13.5px;
  line-height: 1.85;
}

.fp--board .fp__paper--doc {
  /* 720 × 297/210 = 1018，等比缩放后仍是 A4 的纸型 */
  width: 720px;
  max-width: 100%;
  min-height: 1018px;
  padding: 9% 14%;
  font-size: 15px;
  line-height: 1.9;
}

.fp__para {
  margin: 0;
  min-height: 1.85em;
  white-space: pre-wrap;
  word-break: break-word;
}

/* ---- Word 富文本（v-html 渲染的后端消毒结果） ----
   注意 `:deep()`：`v-html` 注入的节点没有 scoped 的 data-v 属性，
   普通后代选择器（`.fp__rich p`）会被编译成 `.fp__rich p[data-v-x]` 而失效。 */
.fp__rich {
  display: block;
}

/* 段落/标题的默认外边距必须归零：Word 里「一行一段」是紧贴着的，
   浏览器默认的 1em 上下边距会把一页 20 段撑成两页。 */
.fp__rich :deep(p),
.fp__rich :deep(h1),
.fp__rich :deep(h2),
.fp__rich :deep(h3) {
  margin: 0;
  min-height: 1.85em;
  white-space: pre-wrap;
  word-break: break-word;
}

.fp__rich :deep(h1) {
  font-size: 1.6em;
  font-weight: 600;
}

.fp__rich :deep(h2) {
  font-size: 1.35em;
  font-weight: 600;
}

.fp__rich :deep(h3) {
  font-size: 1.15em;
  font-weight: 600;
}

/* 全局 reset 去掉了 ul/ol 的项目符号，富文本里必须显式加回来，
   否则「无序列表」看起来和普通段落一模一样。 */
.fp__rich :deep(ul),
.fp__rich :deep(ol) {
  margin: 0;
  padding-left: 1.6em;
}

.fp__rich :deep(ul) {
  list-style: disc outside;
}

.fp__rich :deep(ol) {
  list-style: decimal outside;
}

.fp__rich :deep(li) {
  min-height: 1.85em;
}

/* Excel：网格线自己画，边框用 hairline 色，避免 1px 边框叠成 2px */
.fp__paper--sheet {
  max-width: 100%;
  padding: 0;
  overflow: hidden;
}

/* `width: auto` 必须显式写：全局 `table { width:100% }` 会把 4 列数据拉成
   4 根等宽大柱子，完全不像表格软件里"列宽按内容、右边留空列"的样子 */
.fp__sheet {
  width: auto;
  border-collapse: collapse;
  table-layout: auto;
  font-variant-numeric: tabular-nums;
  font-size: 12.5px;
}

.fp--board .fp__sheet {
  font-size: 13px;
}

.fp__sheet th,
.fp__sheet td {
  border: 1px solid var(--color-border);
  padding: 4px 8px;
  min-width: 96px;
  max-width: 240px;
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 列标 / 行号 / 左上角必须比数据单元格窄：`.fp__sheet th` 这条规则的
   `min-width:96px` 优先级更高，不把类选择器写成 `th.xxx` 就会把行号列也撑到 96px，
   表格左边凭空多出一条空白列。 */
.fp__sheet th.fp__sheet-col,
.fp__sheet th.fp__sheet-rowno,
.fp__sheet th.fp__sheet-corner {
  background: var(--color-surface-3);
  color: var(--color-text-muted);
  font-weight: 500;
  text-align: center;
  min-width: 44px;
  max-width: 44px;
  width: 44px;
  font-size: 11.5px;
}

.fp__sheet th.fp__sheet-rowno {
  position: sticky;
  left: 0;
}

.fp__clip {
  padding: 6px 10px;
  font-size: 11.5px;
}

/* 文本：等宽、保留空行 */
.fp__paper--text {
  padding: 16px 18px;
  max-width: 100%;
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.6;
}

.fp--board .fp__paper--text {
  padding: 24px 28px;
  font-size: 13px;
}

.fp__text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}

/* PPT 幻灯片 */
.fp__slide {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  /* 内联时收窄一点，右栏才装得下两页；弹窗里放大到 760 */
  max-width: 440px;
  margin: 0 auto;
  padding: 20px 22px;
  box-sizing: border-box;
  aspect-ratio: 16 / 9;
  border-radius: 6px;
  background: var(--color-paper);
  color: var(--color-ink);
  box-shadow: 0 1px 4px var(--color-shadow), 0 0 0 1px var(--color-border);
  overflow: hidden;
}

.fp--board .fp__slide {
  max-width: 760px;
  padding: 28px 32px;
}

.fp__slide-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.35;
}

.fp--board .fp__slide-title {
  font-size: 19px;
}

.fp__slide-body {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
  /* 全局 reset 把 ul 的圆点去掉了，幻灯片没有圆点就看不出"要点" */
  list-style: disc outside;
}

.fp--board .fp__slide-body {
  font-size: 13.5px;
}

.fp__slide-no {
  position: absolute;
  right: 12px;
  bottom: 8px;
  font-size: 10.5px;
  color: var(--color-text-faint);
}

/* ---- 兜底 ---- */
.fp__fallback {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 0;
  padding: 24px 16px;
  color: var(--color-text-muted);
  text-align: center;
}

.fp__fallback--block {
  flex: 1;
}
</style>
