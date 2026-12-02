<script setup>
/**
 * `/s/:code` 公开分享页：四态同组件（invalid / gate / browse / deliver / done）。
 *
 * 安全语义（架构 §7.4）与 SSR 版完全一致，只是把"渲染模板"换成"按 state 分支渲染"：
 * - `deliver`（投递箱）**只显示上传框，绝不列出已有文件**；
 * - `browse` 仅在 `can_download` 为真时出现下载按钮（`/api/share/{code}/download/{id}`）；
 * - 提取码正确后后端种 `zs_share_{code}` Cookie，前端只需带 credentials 重新取一次 `shareState`；
 * - 全页 `noindex,nofollow`（临时链接不该进搜索引擎）。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import EmptyState from '@/components/EmptyState.vue'
import FileViewer from '@/components/FileViewer.vue'
import Icon from '@/components/Icon.vue'
import Spinner from '@/components/Spinner.vue'
import * as shareApi from '@/api/share'
import { useToastStore } from '@/stores/toast'

const route = useRoute()
const toast = useToastStore()

const code = computed(() => String(route.params.code || ''))
const loading = ref(true)
const state = ref('invalid')
const link = ref(null)
const shareUrl = ref('')
const items = ref([])
const canDownload = ref(false)
const canEdit = ref(false)
const attemptsLeft = ref(0)
const blocked = ref(false)
const uploadMaxMb = ref(10)

const editorOpen = ref(false)
const editorFile = ref(null)
const editorInitialEditing = ref(false)
/** 当前编辑内容的版本令牌（保存时回传，用于 409 冲突判定）。 */
const version = ref('')
/** 单文件编辑链接是否已自动打开过（关闭后不再自动弹出）。 */
let autoOpened = false

const accessCode = ref('')
const submitting = ref(false)
const gateError = ref('')

const pickedFile = ref(null)
const uploading = ref(false)
const uploadPercent = ref(0)

let metaTag = null

/** 四态标题。 */
const pageTitle = computed(() => (link.value ? link.value.title : '分享链接'))

/**
 * 取四态数据。
 * @param {boolean} [silent] 是否不显示骨架（提取码通过后刷新时）
 */
async function load(silent = false) {
  if (!silent) loading.value = true
  try {
    const data = await shareApi.shareState(code.value)
    state.value = data.state
    link.value = data.link
    shareUrl.value = data.share_url || ''
    items.value = data.items || []
    canDownload.value = Boolean(data.can_download)
    canEdit.value = Boolean(data.can_edit)
    attemptsLeft.value = data.attempts_left || 0
    blocked.value = Boolean(data.blocked)
    uploadMaxMb.value = data.upload_max_mb ?? 10
    // 单文件编辑链接：打开即进编辑器（共享表格式体验），关闭后不再自动弹
    if (state.value === 'browse' && canEdit.value && !autoOpened) {
      const first = items.value[0]
      if (items.value.length === 1 && first && !first.is_dir) {
        autoOpened = true
        await openEditor(first.id)
      }
    }
    // 标题交给路由守卫（`meta.title = '分享链接'`）统一设置，页面不再覆盖 ——
    // 否则同一条链接的标签页标题会随分享标题变，规范里没有这个例外。
  } catch (error) {
    state.value = 'invalid'
    link.value = null
    if (error && error.code !== 'NOT_FOUND') toast.error(error)
  } finally {
    loading.value = false
  }
}

/** 提交提取码。 */
async function submitCode() {
  if (submitting.value || blocked.value) return
  const value = accessCode.value.trim()
  if (!value) {
    gateError.value = '请输入提取码'
    return
  }
  submitting.value = true
  gateError.value = ''
  try {
    const result = await shareApi.verifyCode(code.value, value)
    if (!result.ok) {
      attemptsLeft.value = result.remaining
      blocked.value = Boolean(result.blocked)
      gateError.value = '提取码不正确'
      return
    }
    accessCode.value = ''
    await load(true) // Cookie 已种，重新取一次即可进入 browse / deliver
  } catch (error) {
    if (error && error.code === 'RATE_LIMITED') {
      blocked.value = true
      attemptsLeft.value = 0
      gateError.value = error.message
      return
    }
    gateError.value = error && error.message ? error.message : '校验未完成，请稍后再试'
  } finally {
    submitting.value = false
  }
}

/**
 * 选择文件。
 * @param {Event} event change 事件
 */
function onFileChosen(event) {
  const file = (event.target.files || [])[0]
  pickedFile.value = file || null
}

/** 提交投递箱上传。 */
async function submitUpload() {
  if (uploading.value) return
  if (!pickedFile.value) {
    toast.warn('请选择要上传的文件')
    return
  }
  uploading.value = true
  uploadPercent.value = 0
  try {
    await shareApi.deliverUpload(code.value, pickedFile.value, (percent) => {
      uploadPercent.value = percent
    })
    state.value = 'done'
    pickedFile.value = null
  } catch (error) {
    toast.error(error)
  } finally {
    uploading.value = false
  }
}

/** 「再上传一份」回到 deliver 态。 */
function uploadAnother() {
  state.value = 'deliver'
  pickedFile.value = null
  uploadPercent.value = 0
}

/**
 * 打开在线编辑器。
 * @param {number} [nodeId] 节点 id（省略时取列表里的唯一文件）
 */
async function openEditor(nodeId) {
  if (!canEdit.value) return
  const target = nodeId || (items.value.length === 1 ? items.value[0].id : null)
  if (!target) {
    toast.warn('请选择要编辑的文件')
    return
  }
  // 同一个文件已加载过：直接重开，不重新拉内容（保留编辑器里未保存的草稿由窗口自己处理）
  if (editorFile.value && editorFile.value.id === target) {
    editorInitialEditing.value = true
    editorOpen.value = true
    return
  }
  try {
    const data = await shareApi.fileContent(code.value, target)
    if (!data.editable) {
      toast.warn(data.hint || '该文件暂不支持在线编辑')
      return
    }
    version.value = data.version
    editorFile.value = {
      id: data.id,
      name: data.name,
      kind: data.kind,
      text: data.text,
      html: data.html,
      hint: data.hint,
      truncated: data.truncated,
      editable: data.editable,
      mime_label: data.mime_label,
      size_text: data.size_text,
      imageUrl: '',
      mediaUrl: '',
    }
    editorInitialEditing.value = true
    editorOpen.value = true
  } catch (error) {
    toast.error(error)
  }
}

/** 关闭编辑器（下次点「继续编辑」重新打开同一份内容）。 */
function closeEditor() {
  editorOpen.value = false
  editorInitialEditing.value = false
}

/**
 * 分享页的保存实现（交给 FileViewer 的 `saveHandler`）。
 * @param {string|object} payload 纯文本或 `{html}`
 * @returns {Promise<object>} `{ok, kind, size, size_text, version}`
 */
async function saveShareContent(payload) {
  const file = editorFile.value
  if (!file) throw new Error('未选择文件')
  const body = typeof payload === 'string' ? { text: payload } : { ...payload }
  body.version = version.value
  try {
    return await shareApi.saveFileContent(code.value, file.id, body)
  } catch (error) {
    // 409：别人先保存过。把最新版本记下来，用户再点一次保存即可覆盖
    if (error && error.status === 409 && error.data && error.data.version) {
      version.value = error.data.version
    }
    throw error
  }
}

/** 保存成功：同步版本令牌与本地快照，关闭后重开能看到新内容。 */
function onEditorSaved(result) {
  if (result.version) version.value = result.version
  const file = editorFile.value
  if (file) {
    if (typeof result.text === 'string') file.text = result.text
    if (typeof result.html === 'string') file.html = result.html
    if (result.size_text) file.size_text = result.size_text
    const row = items.value.find((item) => item.id === file.id)
    if (row && result.size_text) row.size_text = result.size_text
  }
}

onMounted(() => {
  metaTag = document.createElement('meta')
  metaTag.setAttribute('name', 'robots')
  metaTag.setAttribute('content', 'noindex,nofollow')
  document.head.appendChild(metaTag)
  load()
})

onUnmounted(() => {
  if (metaTag && metaTag.parentNode) metaTag.parentNode.removeChild(metaTag)
})
</script>

<template>
  <div v-if="loading" class="card share-card share-card--center">
    <Spinner label="正在打开分享链接…" />
  </div>

  <section v-else-if="state === 'invalid'" class="card share-card share-card--center">
    <div class="share-icon"><Icon name="ban" :size="30" /></div>
    <h1 class="share-title">链接不存在或已失效</h1>
    <p class="share-desc">
      请向分享者确认链接是否已过期、被停用或输错。此页面不会显示更多信息。
    </p>
    <router-link class="btn btn--ghost" to="/login">返回登录页</router-link>
  </section>

  <section v-else-if="state === 'gate'" class="card share-card share-card--center">
    <div class="share-icon"><Icon name="lock" :size="30" /></div>
    <h1 class="share-title">{{ pageTitle }}</h1>
    <p class="share-desc">
      该链接需要提取码才能查看。{{
        link && link.mode === 'upload'
          ? '对方仅可上传，看不到其他人的文件。'
          : '输入分享者提供的 4 位提取码。'
      }}
    </p>

    <div v-if="gateError" class="flash-bar flash-bar--warn share-alert" role="alert">
      <span class="flash-bar__text">{{ gateError }}</span>
    </div>

    <form class="share-code-form" @submit.prevent="submitCode">
      <label class="field">
        <span class="field__label">提取码</span>
        <input
          v-model="accessCode"
          class="input share-code-input mono"
          type="text"
          inputmode="numeric"
          maxlength="8"
          placeholder="••••"
          autocomplete="one-time-code"
          :disabled="blocked || submitting"
        />
      </label>
      <button type="submit" class="btn btn--primary btn--block" :disabled="blocked || submitting">
        {{ submitting ? '校验中…' : '查看内容' }}
      </button>
    </form>

    <p class="meta share-hint">
      <template v-if="blocked">尝试次数过多，请 15 分钟后再试</template>
      <template v-else>还可尝试 {{ attemptsLeft }} 次 · 提取码错误不会透露内容是否存在</template>
    </p>
  </section>

  <section v-else-if="state === 'browse'" class="share-panel">
    <div class="share-panel__head">
      <div>
        <h1 class="share-title">{{ pageTitle }}</h1>
        <p class="share-meta mono">
          {{ shareUrl }} · {{ link ? link.access_count : 0 }} 次访问 ·
          {{ link && link.mode_text ? link.mode_text : canDownload ? '可下载' : '仅预览不可下载' }}
        </p>
      </div>
      <span class="badge badge--moss">生效中</span>
    </div>

    <p v-if="canEdit" class="meta share-hint">
      凭链接即可编辑：改完点保存会立即覆盖原文件；关闭窗口后可再点「在线编辑」继续。
    </p>

    <div v-if="items.length" class="share-grid">
      <article v-for="item in items" :key="item.id" class="share-item">
        <div class="share-item__thumb" :class="`share-item__thumb--${item.icon}`">
          <img
            v-if="item.icon === 'image' && !item.thumbFailed"
            class="share-item__img"
            :src="shareApi.thumbUrl(code, item.id)"
            :alt="item.name"
            loading="lazy"
            @error="item.thumbFailed = true"
          />
          <Icon v-else :name="item.icon" :size="26" />
        </div>
        <p class="share-item__name truncate">{{ item.name }}</p>
        <p class="share-item__meta mono">{{ item.size_text }}</p>
        <a
          v-if="canDownload && !item.is_dir"
          class="btn btn--ghost btn--sm share-item__dl"
          :href="shareApi.downloadUrl(code, item.id)"
        >
          <Icon name="download" :size="14" />下载
        </a>
        <button
          v-if="canEdit && !item.is_dir"
          type="button"
          class="btn btn--primary btn--sm share-item__dl share-edit-open"
          @click="openEditor(item.id)"
        >
          <Icon name="pencil" :size="14" />在线编辑
        </button>
      </article>
    </div>
    <EmptyState
      v-else
      title="这里还没有可预览的文件"
      hint="分享者可能尚未上传内容"
      icon="folder"
    />

    <p class="meta share-foot-note">内容由分享者提供 · 演示环境不保存访问者身份</p>
  </section>

  <section v-else-if="state === 'deliver'" class="card share-card share-card--center">
    <div class="share-icon"><Icon name="upload" :size="30" /></div>
    <h1 class="share-title">{{ pageTitle }}</h1>
    <p class="share-desc">对方仅可上传，看不到其他人的文件。上传后仅上传者与你可见。</p>

    <form class="share-deliver" @submit.prevent="submitUpload">
      <label class="share-drop" for="share-file">
        <Icon name="inbox" :size="26" />
        <span class="share-drop__title">点击选择文件，或把文件拖到这里</span>
        <span class="share-drop__hint meta">
          {{ uploadMaxMb ? `单文件上限 ${uploadMaxMb}MB` : '不限制单文件大小（受空间配额约束）' }}
        </span>
      </label>
      <input
        id="share-file"
        class="share-file-input"
        type="file"
        :disabled="uploading"
        @change="onFileChosen"
      />
      <p class="share-deliver__picked mono">
        {{ pickedFile ? `${pickedFile.name}` : '未选择文件' }}
      </p>
      <button type="submit" class="btn btn--primary btn--block" :disabled="uploading">
        {{ uploading ? `上传中 ${uploadPercent}%` : '提交作业' }}
      </button>
    </form>
  </section>

  <section v-else-if="state === 'done'" class="card share-card share-card--center">
    <div class="share-icon share-icon--ok"><Icon name="check" :size="30" /></div>
    <h1 class="share-title">已收到</h1>
    <p class="share-desc">文件已提交成功，仅上传者与分享者可见。感谢你的配合。</p>
    <button type="button" class="btn btn--ghost" @click="uploadAnother">再上传一份</button>
  </section>

  <FileViewer
    :open="editorOpen"
    :file="editorFile"
    :initial-editing="editorInitialEditing"
    :show-download="false"
    :save-handler="saveShareContent"
    @close="closeEditor"
    @saved="onEditorSaved"
  />
</template>
