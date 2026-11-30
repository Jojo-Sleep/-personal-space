<script setup>
/**
 * 新建弹窗：文件夹 + Word / Excel / PPT / 文本文档。
 *
 * 为什么不用下拉菜单而是卡片：五个选项都是"建一个空东西"，
 * 差异只在类型；卡片能同时显示图标与中文名，比一行文字菜单更快选中。
 *
 * 名称输入框会跟随类型自动填默认名（`新建文档` / `新建表格` …），
 * 但用户一旦自己改过就不再覆盖——否则改完名字再换类型，辛苦打的字会被吃掉。
 * 扩展名由后端补（用户不写 `.docx` 也能得到正确的文件名）。
 */
import { computed, ref, watch } from 'vue'

import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import { useToastStore } from '@/stores/toast'

const props = defineProps({
  /** 是否打开。 */
  open: { type: Boolean, default: false },
  /** 目标目录名（用于副标题「将创建在：设计稿」）。 */
  target: { type: String, default: '文件' },
  /** 提交中（禁用按钮，避免重复创建）。 */
  busy: { type: Boolean, default: false },
})

const emit = defineEmits(['close', 'submit'])

const toast = useToastStore()

/**
 * 五个类型。`defaultName` 是名称框的初始值；`kind` 与后端
 * `POST /api/files/doc` 的 `kind` 枚举一一对应（`folder` 走 `POST /api/folders`）。
 */
const TYPES = [
  { kind: 'folder', label: '新建文件夹', icon: 'folder', defaultName: '新建文件夹', hint: '' },
  { kind: 'word', label: 'Word 文档', icon: 'word', defaultName: '新建文档', hint: '.docx' },
  { kind: 'excel', label: 'Excel 表格', icon: 'excel', defaultName: '新建表格', hint: '.xlsx' },
  { kind: 'ppt', label: 'PPT 演示', icon: 'ppt', defaultName: '新建演示', hint: '.pptx' },
  { kind: 'text', label: '文本文档', icon: 'doc', defaultName: '新建文本', hint: '.txt' },
]

/** 名称框下方的一句提示：只有文档才有"自动补扩展名"这回事。 */
const nameHint = computed(() =>
  current.value.kind === 'folder' ? '文件夹不需要扩展名' : `不用写扩展名，会自动补 ${current.value.hint}`,
)

const kind = ref('word')
const name = ref('')
/** 用户是否手动改过名字（改过就不再覆盖）。 */
const touched = ref(false)

/** 当前选中类型的描述，用在名称框下方。 */
const current = computed(() => TYPES.find((item) => item.kind === kind.value) || TYPES[1])

/**
 * 选中一个类型。
 * @param {object} item 类型项
 */
function pick(item) {
  kind.value = item.kind
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    kind.value = 'word'
    name.value = TYPES[1].defaultName
    touched.value = false
  },
)

// 切类型时，只要用户还没手动改名，就把默认名换掉
watch(kind, () => {
  if (!touched.value) name.value = current.value.defaultName
})

/**
 * 用户输入：标记为「已手动改名」。
 * 清空到空串时仍算手动（否则删光后切类型又会被塞回默认名）。
 */
function onNameInput() {
  touched.value = true
}

/** 提交。 */
function submit() {
  const clean = name.value.trim()
  if (!clean) {
    toast.push({ message: '请填写名称', tone: 'warn' })
    return
  }
  emit('submit', { kind: kind.value, name: clean })
}
</script>

<template>
  <Modal
    :open="open"
    title="新建"
    ok-label="创建"
    :ok-disabled="busy"
    @close="emit('close')"
    @ok="submit"
  >
    <p class="meta new-doc__target truncate">将创建在：{{ target }}</p>

    <div class="new-doc__types" role="radiogroup" aria-label="类型">
      <button
        v-for="item in TYPES"
        :key="item.kind"
        type="button"
        role="radio"
        :aria-checked="kind === item.kind"
        class="new-doc__type"
        :class="{ 'new-doc__type--active': kind === item.kind }"
        @click="pick(item)"
      >
        <Icon :name="item.icon" :size="16" />
        <span class="new-doc__type-label truncate">{{ item.label }}</span>
      </button>
    </div>

    <label class="field">
      <span class="field__label">名称</span>
      <span class="field__row">
        <input
          v-model="name"
          class="field__input"
          type="text"
          maxlength="120"
          :placeholder="current.defaultName"
          @input="onNameInput"
          @keyup.enter="submit"
        />
      </span>
      <span class="field__hint">{{ nameHint }}</span>
    </label>
  </Modal>
</template>

<style scoped>
.new-doc__target {
  font-size: 12px;
}

.new-doc__types {
  display: grid;
  /* 五个类型一排放下太挤、竖排太长，用自适应列数折中 */
  grid-template-columns: repeat(auto-fit, minmax(104px, 1fr));
  gap: 6px;
}

.new-doc__type {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid var(--color-border);
  border-radius: 8px;
  background: var(--color-surface);
  color: var(--color-text-muted);
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
  min-width: 0;
  transition:
    background 120ms ease,
    border-color 120ms ease;
}

.new-doc__type:hover {
  background: var(--color-surface-3);
}

.new-doc__type--active {
  background: var(--color-success-bg);
  border-color: var(--color-success);
  color: var(--color-text);
  font-weight: 600;
}

.new-doc__type-label {
  min-width: 0;
}
</style>
