<script setup>
/**
 * D2 云空间 / M2（`mode="trash"` 时为回收站变体）。
 *
 * 全部状态都在 URL query 里（`folder` / `space` / `view` / `sort` / `q` / `panel`），
 * 这样刷新、前进后退、分享链接都能还原视图 —— 与 SSR 版的深链行为一致。
 * 权限位来自接口的 `masks`，按钮置灰只是体验兜底，服务端仍会 403。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Badge from '@/components/Badge.vue'
import Drawer from '@/components/Drawer.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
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
const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const trashMode = computed(() => props.mode === 'trash')

const loading = ref(true)
const uploading = ref(false)
const uploadPercent = ref(0)
const data = ref({
  items: [],
  breadcrumb: [],
  total: 0,
  quota: auth.quota,
  masks: { can_upload: false, can_edit: false, can_delete: false, can_share: false },
  root: { label: '云空间', href: '/drive?folder=', space_id: null, owner_type: 'user', owner_id: 0 },
  spaces: [],
  sort_options: [],
  view: 'list',
  trash: false,
  trash_banner: '',
  trash_count: 0,
})

const folderId = computed(() => (route.query.folder ? Number(route.query.folder) : null))
const spaceId = computed(() => (route.query.space ? Number(route.query.space) : null))
const viewMode = computed(() => (route.query.view === 'grid' ? 'grid' : 'list'))
const sortValue = computed(() => (typeof route.query.sort === 'string' ? route.query.sort : '-mtime'))
const keyword = ref(typeof route.query.q === 'string' ? route.query.q : '')
const panelId = computed(() => (route.query.panel ? Number(route.query.panel) : null))

const detail = ref(null)
const detailLoading = ref(false)

const fileInput = ref(null)

const folderModal = ref({ open: false, name: '', saving: false })
const renameModal = ref({ open: false, id: null, name: '', saving: false })

const title = computed(() => (trashMode.value ? '回收站' : data.value.root.label || '云空间'))

/**
 * 构造保序的 query（空值不下发，保持 URL 干净）。
 * @param {object} patch 覆盖项
 * @returns {object} query 对象
 */
function withQuery(patch = {}) {
  const next = {}
  const merged = {
    folder: folderId.value,
    space: spaceId.value,
    view: viewMode.value === 'grid' ? 'grid' : undefined,
    sort: sortValue.value === '-mtime' ? undefined : sortValue.value,
    q: keyword.value || undefined,
    panel: panelId.value || undefined,
    ...patch,
  }
  Object.entries(merged).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    next[key] = String(value)
  })
  return next
}

/**
 * 更新 URL（用 replace，避免每敲一次排序就多一条历史）。
 * @param {object} patch query 覆盖项
 */
async function updateQuery(patch) {
  await router.replace({
    name: trashMode.value ? 'drive-trash' : 'drive',
    query: withQuery(patch),
  })
}

/** 拉取目录数据。 */
async function load() {
  loading.value = true
  try {
    const payload = await driveApi.listFiles({
      owner_type: 'user',
      space: spaceId.value,
      folder: trashMode.value ? null : folderId.value,
      view: viewMode.value,
      sort: sortValue.value,
      q: keyword.value,
      trash: trashMode.value,
    })
    data.value = payload
    const trail = (payload.breadcrumb || []).map((crumb) => ({
      name: crumb.name,
      href: crumb.href || '/drive',
    }))
    ui.setCrumbs(trail.length ? trail : [{ name: title.value, href: '/drive' }])
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/** 拉取抽屉详情。 */
async function loadDetail() {
  if (!panelId.value) {
    detail.value = null
    return
  }
  detailLoading.value = true
  try {
    detail.value = await driveApi.fileDetail(panelId.value)
  } catch (error) {
    toast.error(error)
    await updateQuery({ panel: undefined })
  } finally {
    detailLoading.value = false
  }
}

/**
 * 进入文件夹。
 * @param {object} item 行数据
 */
async function openFolder(item) {
  await updateQuery({ folder: item.id, panel: undefined })
}

/**
 * 打开详情抽屉。
 * @param {object} item 行数据
 */
async function openPanel(item) {
  if (item.is_dir && !trashMode.value) {
    await openFolder(item)
    return
  }
  await updateQuery({ panel: item.id })
}

/** 关闭抽屉（用 replace 去掉 panel，不污染历史）。 */
async function closePanel() {
  await updateQuery({ panel: undefined })
}

/** 触发文件选择。 */
function pickFiles() {
  if (fileInput.value) fileInput.value.click()
}

/**
 * 上传选中的文件（XHR + 进度）。
 * @param {Event} event change 事件
 */
async function onFilesChosen(event) {
  const files = Array.from(event.target.files || [])
  if (!files.length) return
  uploading.value = true
  uploadPercent.value = 0
  try {
    for (const file of files) {
      await driveApi.upload(
        file,
        {
          ownerType: spaceId.value ? 'space' : 'user',
          ownerId: spaceId.value,
          parentId: folderId.value,
        },
        (percent) => {
          uploadPercent.value = percent
        },
      )
    }
    toast.success(`已上传 ${files.length} 个文件`)
    await load()
  } catch (error) {
    toast.error(error)
  } finally {
    uploading.value = false
    uploadPercent.value = 0
    if (fileInput.value) fileInput.value.value = ''
  }
}

/** 打开新建文件夹弹层。 */
function openNewFolder() {
  folderModal.value = { open: true, name: '', saving: false }
}

/** 创建文件夹。 */
async function createFolder() {
  const name = folderModal.value.name.trim()
  if (!name) {
    toast.warn('请填写文件夹名称')
    return
  }
  folderModal.value.saving = true
  try {
    await driveApi.createFolder({
      owner_type: spaceId.value ? 'space' : 'user',
      owner_id: spaceId.value,
      parent_id: folderId.value,
      name,
    })
    folderModal.value.open = false
    toast.success('文件夹已创建')
    await load()
  } catch (error) {
    toast.error(error)
  } finally {
    folderModal.value.saving = false
  }
}

/**
 * 打开重命名弹层。
 * @param {object} item 行数据
 */
function openRename(item) {
  renameModal.value = { open: true, id: item.id, name: item.name, saving: false }
}

/** 提交重命名。 */
async function submitRename() {
  const name = renameModal.value.name.trim()
  if (!name) {
    toast.warn('请填写新的名称')
    return
  }
  renameModal.value.saving = true
  try {
    await driveApi.renameNode(renameModal.value.id, name)
    renameModal.value.open = false
    toast.success('已重命名')
    await load()
    await loadDetail()
  } catch (error) {
    toast.error(error)
  } finally {
    renameModal.value.saving = false
  }
}

/**
 * 软删除（带撤销动作）。
 * @param {object} item 行数据
 */
async function removeItem(item) {
  const accepted = await ui.ask({
    title: `把「${item.name}」移入回收站？`,
    desc: '文件仍占用配额，30 天后自动清理；在此之前可随时还原。',
    okLabel: '移入回收站',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await driveApi.softDelete(item.id)
    if (panelId.value === item.id) await closePanel()
    toast.push({
      message: `已移入回收站 · ${item.name}`,
      tone: 'ok',
      actionLabel: '撤销',
      onAction: async () => {
        try {
          await driveApi.restore(item.id)
          await load()
          toast.success('已还原')
        } catch (error) {
          toast.error(error)
        }
      },
    })
    await load()
    await auth.refresh()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 从回收站还原。
 * @param {object} item 行数据
 */
async function restoreItem(item) {
  try {
    await driveApi.restore(item.id)
    toast.success('已还原')
    if (panelId.value === item.id) await closePanel()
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
    const result = await driveApi.purge(item.id)
    toast.success('已彻底删除')
    if (panelId.value === item.id) await closePanel()
    window.console.info('freed bytes', result.freed_bytes)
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
    await driveApi.emptyTrash({
      owner_type: spaceId.value ? 'space' : 'user',
      owner_id: spaceId.value,
    })
    toast.success('回收站已清空')
    await load()
    await auth.refresh()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 切换视图模式。
 * @param {'list'|'grid'} mode 目标模式
 */
function switchView(mode) {
  updateQuery({ view: mode === 'grid' ? 'grid' : undefined })
}

/**
 * 切换排序。
 * @param {Event} event change 事件
 */
function changeSort(event) {
  updateQuery({ sort: event.target.value })
}

/**
 * 提交当前目录搜索。
 * @param {Event} event submit 事件
 */
function submitSearch(event) {
  event.preventDefault()
  updateQuery({ q: keyword.value || undefined })
}

watch(
  () => route.fullPath,
  () => {
    load()
    loadDetail()
  },
)

onMounted(async () => {
  await load()
  await loadDetail()
})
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
      <div class="drive-head__title">
        <h1 class="drive-title drive-title--mobile">{{ title }}</h1>
        <Badge v-if="spaceId" :text="data.root.label" tone="moss" />
      </div>
      <div class="drive-head__actions">
        <router-link v-if="trashMode" class="btn btn--ghost" to="/drive">
          <Icon name="folder" :size="16" />返回云空间
        </router-link>
        <template v-else>
          <button
            type="button"
            class="btn btn--primary"
            :disabled="!data.masks.can_upload || uploading"
            :title="data.masks.can_upload ? '' : '只读成员无上传权限'"
            @click="pickFiles"
          >
            <Icon name="upload" :size="16" />{{ uploading ? `上传中 ${uploadPercent}%` : '上传' }}
          </button>
          <button
            type="button"
            class="btn btn--ghost"
            :disabled="!data.masks.can_upload"
            :title="data.masks.can_upload ? '' : '只读成员无上传权限'"
            @click="openNewFolder"
          >
            <Icon name="plus" :size="16" />新建文件夹
          </button>
        </template>
      </div>
    </div>

    <div class="drive-toolbar">
      <template v-if="!trashMode">
        <div class="segmented" role="tablist" aria-label="视图切换">
          <button
            type="button"
            class="segmented__item"
            :class="{ 'segmented__item--active': viewMode === 'list' }"
            role="tab"
            @click="switchView('list')"
          >
            <Icon name="list" :size="15" />列表
          </button>
          <button
            type="button"
            class="segmented__item"
            :class="{ 'segmented__item--active': viewMode === 'grid' }"
            role="tab"
            @click="switchView('grid')"
          >
            <Icon name="grid" :size="15" />网格
          </button>
        </div>

        <label class="drive-toolbar__sort">
          <span class="meta">排序</span>
          <select class="select drive-sort" :value="sortValue" @change="changeSort">
            <option v-for="option in data.sort_options" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
        </label>

        <form class="drive-search" @submit="submitSearch">
          <input
            v-model="keyword"
            class="input drive-search__input"
            type="search"
            placeholder="在当前目录搜索"
          />
        </form>
      </template>

      <span class="drive-toolbar__count meta">
        <template v-if="trashMode">回收站 {{ data.trash_count }} 项</template>
        <template v-else>共 {{ data.total }} 项</template>
      </span>
    </div>

    <p v-if="!trashMode && !data.masks.can_upload" class="inline-alert drive-readonly">
      <Icon name="lock" :size="14" /><span>只读成员：上传与新建文件夹已禁用（服务端同样返回 403）</span>
    </p>

    <SkeletonBlock v-if="loading" :rows="5" />

    <template v-else>
      <div v-if="!data.items.length" class="card drive-empty">
        <EmptyState
          v-if="trashMode"
          title="回收站是空的"
          hint="删除的文件会在这里保留 30 天"
          icon="trash"
        />
        <EmptyState
          v-else-if="keyword"
          :title="`没有匹配「${keyword}」的文件`"
          hint="换个关键词，或清除搜索条件"
          icon="search"
        />
        <EmptyState v-else title="这个文件夹还是空的" hint="上传文件或新建文件夹开始整理" icon="folder" />
      </div>

      <div v-else-if="viewMode === 'grid' && !trashMode" class="drive-grid">
        <button
          v-for="item in data.items"
          :key="item.id"
          type="button"
          class="drive-card"
          @click="openPanel(item)"
        >
          <span class="drive-card__icon" :class="`drive-icon--${item.icon}`">
            <Icon :name="item.icon" :size="26" />
          </span>
          <span class="drive-card__name truncate">{{ item.name }}</span>
          <span class="drive-card__meta mono">{{ item.size_text }} · {{ item.time_text }}</span>
          <span v-if="item.shared" class="dot dot--moss drive-card__dot" title="共享中"></span>
        </button>
      </div>

      <div v-else class="card drive-table-card">
        <table class="table drive-table">
          <thead>
            <tr>
              <th class="drive-col-name">名称</th>
              <template v-if="trashMode">
                <th class="drive-col-origin">原位置</th>
                <th class="drive-col-time">删除时间</th>
                <th class="drive-col-left">剩余天数</th>
                <th class="drive-col-actions"></th>
              </template>
              <template v-else>
                <th class="drive-col-size">大小</th>
                <th class="drive-col-time">修改时间</th>
                <th class="drive-col-status">状态</th>
                <th class="drive-col-actions"></th>
              </template>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in data.items" :key="item.id" class="drive-row">
              <td class="drive-col-name">
                <button type="button" class="drive-name" @click="openPanel(item)">
                  <span class="drive-icon" :class="`drive-icon--${item.icon}`">
                    <Icon :name="item.icon" :size="18" />
                  </span>
                  <span class="drive-name__text truncate">{{ item.name }}</span>
                  <span v-if="item.is_dir" class="drive-name__sub mono">{{ item.child_count }} 项</span>
                </button>
              </td>

              <template v-if="trashMode">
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
              </template>

              <template v-else>
                <td class="mono drive-col-size">{{ item.size_text }}</td>
                <td class="mono drive-col-time">{{ item.time_text }}</td>
                <td class="drive-col-status">
                  <Badge :text="item.shared ? '共享中' : '仅自己'" :tone="item.shared ? 'moss' : 'muted'" />
                </td>
                <td class="drive-col-actions">
                  <button
                    type="button"
                    class="btn btn--quiet btn--icon btn--sm"
                    aria-label="更多操作"
                    @click="openPanel(item)"
                  >
                    <Icon name="more" :size="16" />
                  </button>
                </td>
              </template>
            </tr>
          </tbody>
        </table>
      </div>

      <template v-if="!trashMode">
        <p class="drive-drop-hint meta">把文件拖到此处即可上传到当前目录</p>
      </template>
    </template>

    <input ref="fileInput" type="file" multiple hidden @change="onFilesChosen" />

    <Drawer
      :open="Boolean(panelId)"
      :title="detail ? detail.name : '文件详情'"
      label="文件详情"
      @close="closePanel"
    >
      <div v-if="detailLoading" class="meta">加载中…</div>
      <template v-else-if="detail">
        <div class="drawer__thumb">
          <img
            v-if="detail.thumb_url"
            class="drawer__thumb-img"
            :src="detail.thumb_url"
            :alt="`${detail.name} 缩略图`"
            loading="lazy"
          />
          <template v-else>
            <span class="drawer__thumb-icon"><Icon :name="detail.icon" :size="34" /></span>
            <span class="meta">{{ detail.mime_label }}</span>
          </template>
        </div>

        <p class="drawer__type mono">{{ detail.mime_label }}</p>

        <p v-if="detail.shared" class="drawer__share">
          <Icon name="users" :size="14" /><span>已共享给 {{ detail.shared_label || '共享空间' }}</span>
        </p>

        <dl class="drawer__meta">
          <div><dt>大小</dt><dd class="mono">{{ detail.size_text }}</dd></div>
          <div><dt>创建时间</dt><dd class="mono">{{ detail.created_text }}</dd></div>
          <div><dt>修改时间</dt><dd class="mono">{{ detail.updated_text }}</dd></div>
          <div>
            <dt>所在位置</dt>
            <dd class="mono truncate">
              {{
                detail.breadcrumb && detail.breadcrumb.length
                  ? detail.breadcrumb[detail.breadcrumb.length - 1].name
                  : title
              }}
            </dd>
          </div>
        </dl>

        <p v-if="trashMode" class="drawer__note meta">
          仍在回收站，{{ detail.days_left || 0 }} 天后自动清理；文件仍占用配额。
        </p>
      </template>

      <template #foot>
        <template v-if="trashMode">
          <button type="button" class="btn btn--primary" @click="restoreItem(detail)">
            还原
          </button>
          <button type="button" class="btn btn--danger" @click="purgeItem(detail)">彻底删除</button>
        </template>
        <template v-else-if="detail">
          <a class="btn btn--primary" :href="driveApi.downloadUrl(detail.id)">
            <Icon name="download" :size="16" />下载
          </a>
          <button
            v-if="data.masks.can_edit"
            type="button"
            class="btn btn--ghost"
            @click="openRename(detail)"
          >
            重命名
          </button>
          <button
            v-if="data.masks.can_delete"
            type="button"
            class="btn btn--danger"
            @click="removeItem(detail)"
          >
            删除
          </button>
        </template>
      </template>
    </Drawer>

    <Modal
      :open="folderModal.open"
      title="新建文件夹"
      ok-label="创建"
      :ok-disabled="folderModal.saving"
      @close="folderModal.open = false"
      @ok="createFolder"
    >
      <label class="field">
        <span class="field__label">文件夹名称</span>
        <span class="field__row">
          <input v-model="folderModal.name" class="field__input" type="text" maxlength="200" />
        </span>
      </label>
    </Modal>

    <Modal
      :open="renameModal.open"
      title="重命名"
      ok-label="保存"
      :ok-disabled="renameModal.saving"
      @close="renameModal.open = false"
      @ok="submitRename"
    >
      <label class="field">
        <span class="field__label">新的名称</span>
        <span class="field__row">
          <input v-model="renameModal.name" class="field__input" type="text" maxlength="200" />
        </span>
      </label>
    </Modal>
  </div>
</template>
