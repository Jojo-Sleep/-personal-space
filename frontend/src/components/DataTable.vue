<script setup>
/**
 * 表格：`table` + 粘性表头（表头样式由 app.css 提供）。
 *
 * 单元格优先用 `#cell` 作用域插槽渲染；未提供插槽时直接输出 `row[column.key]`。
 */
import { computed } from 'vue'

const props = defineProps({
  /** 列定义：`{key, label, align, width, className}`。 */
  columns: { type: Array, default: () => [] },
  /** 行数据。 */
  rows: { type: Array, default: () => [] },
  /** 行主键字段名。 */
  rowKey: { type: String, default: 'id' },
  /** 追加到 `<table>` 的类名（如 `drive-table`）。 */
  tableClass: { type: String, default: '' },
})

const emit = defineEmits(['row-click'])

const tableClasses = computed(() => (props.tableClass ? `table ${props.tableClass}` : 'table'))

/**
 * 取单元格原始值。
 * @param {object} row 行数据
 * @param {object} column 列定义
 * @returns {unknown} 值
 */
function valueOf(row, column) {
  return column.key.split('.').reduce((acc, key) => (acc == null ? acc : acc[key]), row)
}

/**
 * 行点击（供 `drive-*` 类页面打开抽屉）。
 * @param {object} row 行数据
 */
function onRowClick(row) {
  emit('row-click', row)
}
</script>

<template>
  <table :class="tableClasses">
    <thead>
      <tr>
        <th
          v-for="column in columns"
          :key="column.key"
          :style="column.width ? { width: column.width } : null"
          :class="[column.className, column.align ? `is-${column.align}` : '']"
        >
          {{ column.label }}
        </th>
      </tr>
    </thead>
    <tbody>
      <tr
        v-for="row in rows"
        :key="row[rowKey]"
        class="data-table__row"
        @click="onRowClick(row)"
      >
        <td
          v-for="column in columns"
          :key="column.key"
          :class="[column.className, column.align ? `is-${column.align}` : '']"
        >
          <slot name="cell" :row="row" :column="column" :value="valueOf(row, column)">
            {{ valueOf(row, column) }}
          </slot>
        </td>
      </tr>
      <tr v-if="!rows.length">
        <td :colspan="columns.length || 1">
          <slot name="empty">
            <p class="meta">暂无数据</p>
          </slot>
        </td>
      </tr>
    </tbody>
  </table>
</template>
