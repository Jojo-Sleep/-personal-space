<script setup>
/**
 * D2 云空间 / M2 回收站（`mode="trash"`）。
 *
 * 两个分支的形态**刻意不同**：
 * - 云空间：一棵文件树 + 右预览（`FileExplorer`），与共享空间共用同一个组件。
 *   用户要的是"点文件夹展开、点文件在右边看"，原来那套「列表/网格 + 抽屉 +
 *   面包屑换目录」在树里全都不需要了，所以连同搜索、排序、视图切换一并删掉
 *   ——它们只会让工具栏变成一排没人用的控件。
 * - 回收站：保留原来的表格 + 还原/彻底删除/清空，这是批量处理场景，
 *   表格比树更好用。
 *
 * URL 只保留两种深链参数供外部入口使用：`?folder=`（定位到某个目录）
 * 与 `?panel=`（云空间首页「最近文件」直接预览某个文件）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import EmptyState from '@/components/EmptyState.vue'
import FileExplorer from '@/components/FileExplorer.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as driveApi from '@/api/drive'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const props = defineProps({
  /** `'trash'` 时进入回收站变体。 */
  mode: { type: String, default: 'list' },
})

const route = useRoute()
const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const trashMode = computed(() => props.mode === 'trash')

const loading = ref(true)
const data = ref({ items: [], masks: {}, trash_banner: '', trash_count: 0 })

/** 深链：`?folder=` 展开到目录，`?panel=` 直接预览文件。 */
const initialFolderId = computed(() => (route.query.folder ? Number(route.query.folder) : null))
const initialFileId = computed(() => (route.query.panel ? Number(route.query.panel) : null))

const title = computed(() => (trashMode.value ? '回收站' : '云空间'))

/** 拉取回收站数据（云空间分支的数据由 FileExplorer 自己取）。 */
async function load() {
  if (!trashMode.value) {
    loading.value = false
    ui.setCrumbs([{ name: '云空间', href: '/drive' }])
    return
  }
  loading.value = true
  try {
    const payload = await driveApi.listFiles({ owner_type: 'user', trash: true })
    data.value = payload
    ui.setCrumbs([
      { name: '云空间', href: '/drive' },
      { name: '回收站', href: '/drive/trash' },
    ])
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/** 云空间里的任何写操作成功后，顶部配额条要跟着动。 */
async function onExplorerChanged() {
  await auth.refresh()
}

/**
 * 从回收站还原。
 * @param {object} item 行数据
 */
async function restoreItem(item) {
  try {
    await driveApi.restore(item.id)
    toast.success('已还原')
    await load()
    await auth.refresh()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 彻底删除。
 * @param {object} item 行数据
 */
async function purgeItem(item) {
  const accepted = await ui.ask({
    title: `彻底删除「${item.name}」？`,
    desc: '此操作不可撤销，删除后不再占用配额。',
    okLabel: '彻底删除',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await driveApi.purge(item.id)
    toast.success('已彻底删除')
    await load()
    await auth.refresh()
  } catch (error) {
    toast.error(error)
  }
}

/** 清空回收站。 */
async function emptyTrash() {
  const accepted = await ui.ask({
    title: '清空回收站？',
    desc: '回收站内所有文件将被永久删除，配额会立即释放。',
    okLabel: '清空回收站',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await driveApi.emptyTrash({ owner_type: 'user' })
    toast.success('回收站已清空')
    await load()
    await auth.refresh()
  } catch (error) {
    toast.error(error)
  }
}

watch(
  () => route.fullPath,
  () => {
    load()
  },
)

onMounted(load)
</script>

<template>
  <div>
    <div v-if="trashMode" class="banner drive-banner" role="status">
      <Icon name="trash" :size="16" />
      <span>{{ data.trash_banner || '回收站内文件仍占用配额' }}</span>
      <button
        v-if="data.masks.can_delete && data.trash_count"
        type="button"
        class="btn btn--ghost btn--sm drive-banner__action"
        @click="emptyTrash"
      >
        清空回收站
      </button>
    </div>

    <div class="drive-head">
      <h1 class="drive-title drive-title--mobile">{{ title }}</h1>
      <router-link v-if="trashMode" class="btn btn--ghost drive-head__back" to="/drive">
        <Icon name="folder" :size="16" />返回云空间
      </router-link>
    </div>

    <!-- 回收站：表格形态（批量处理更顺手），保持原有交互不变 -->
    <template v-if="trashMode">
      <div class="drive-toolbar">
        <span class="drive-toolbar__count meta">回收站 {{ data.trash_count }} 项</span>
      </div>

      <SkeletonBlock v-if="loading" :rows="5" />

      <template v-else>
        <div v-if="!data.items.length" class="card drive-empty">
          <EmptyState
            title="回收站是空的"
            hint="删除的文件会在这里保留 30 天"
            icon="trash"
          />
        </div>

        <div v-else class="card drive-table-card">
          <table class="table drive-table">
            <thead>
              <tr>
                <th class="drive-col-name">名称</th>
                <th class="drive-col-origin">原位置</th>
                <th class="drive-col-time">删除时间</th>
                <th class="drive-col-left">剩余天数</th>
                <th class="drive-col-actions"></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in data.items" :key="item.id" class="drive-row">
                <td class="drive-col-name">
                  <span class="drive-name">
                    <span class="drive-icon" :class="`drive-icon--${item.icon}`">
                      <Icon :name="item.icon" :size="18" />
                    </span>
                    <span class="drive-name__text truncate">{{ item.name }}</span>
                  </span>
                </td>
                <td class="mono drive-col-origin">{{ item.origin_text }}</td>
                <td class="mono drive-col-time">{{ item.time_text }}</td>
                <td class="mono drive-col-left">{{ item.days_left }} 天</td>
                <td class="drive-col-actions">
                  <button type="button" class="btn btn--quiet btn--sm" @click="restoreItem(item)">
                    还原
                  </button>
                  <button
                    type="button"
                    class="btn btn--quiet btn--sm drive-danger"
                    @click="purgeItem(item)"
                  >
                    彻底删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </template>

    <!-- 云空间：树 + 预览 + 在线编辑（组件自带边框圆角，这里不再套 .card） -->
    <FileExplorer
      v-else
      owner-type="user"
      root-label="云空间"
      :initial-folder-id="initialFolderId"
      :initial-file-id="initialFileId"
      @changed="onExplorerChanged"
    />
  </div>
</template>

<style scoped>
/* `.drive-head` 是 flex 行；没有右侧动作组时要把返回按钮推到最右 */
.drive-head__back {
  margin-left: auto;
}
</style>
