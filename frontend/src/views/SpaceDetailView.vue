<script setup>
/**
 * D4 共享空间详情 / M4。
 *
 * 三个 Tab：
 * - **文件**：与云空间同一套 `FileExplorer`（树 + 预览 + 新建文档 + 在线编辑），
 *   数据走 `/api/files?space=`；
 * - **成员与权限**：成员表 + 邀请链接面板（生成链接即可拉人进空间，不发邮件）；
 * - **共享链接**：给匿名访客看的链接（只读 / 可下载 / 投递箱）。
 *
 * 顶部那张「空间名 + 成员头像 + 配额条」的大卡片已按需求删掉：
 * 空间名在顶栏面包屑里，人数在成员卡片，配额也在成员卡片标题右侧
 * ——信息没丢，只是从"占满一屏的卡片"收进了真正用到它的地方。
 *
 * 非成员（`restricted:true`）**只拿到空间名**：不显示人数、所有者、配额，
 * 想进来只能走邀请链接 —— 这是刻意防泄露，不是缺陷。
 */
import { computed, onMounted, ref, watch } from 'vue'

import Badge from '@/components/Badge.vue'
import EditShareModal from '@/components/EditShareModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import FileExplorer from '@/components/FileExplorer.vue'
import Icon from '@/components/Icon.vue'
import InvitePanel from '@/components/InvitePanel.vue'
import MemberTable from '@/components/MemberTable.vue'
import NewShareModal from '@/components/NewShareModal.vue'
import ShareLinkCard from '@/components/ShareLinkCard.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as spacesApi from '@/api/spaces'
import { useAuthStore } from '@/stores/auth'
import { useStorageStore } from '@/stores/storage'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const props = defineProps({
  /** 由路由参数注入（见 router 的 props 映射）。 */
  id: { type: [String, Number], required: true },
})

const toast = useToastStore()
const ui = useUiStore()
const auth = useAuthStore()
const storage = useStorageStore()

const loading = ref(true)
const space = ref(null)
const card = ref({ member_count: 0, owner_name: '', quota: {}, can_manage: false, can_reshare: false })
const members = ref([])
const links = ref([])
const restricted = ref(false)
const roleOptions = ref([])

const tab = ref('files')
const joinCode = ref('')
const shareModalOpen = ref(false)
/** 正在编辑设置的那条链接（`null` = 弹窗没开）。 */
const editingLink = ref(null)
const editShareOpen = ref(false)

const spaceId = computed(() => Number(props.id))

const title = computed(() => (space.value ? space.value.name : '共享空间'))

const crumbs = computed(() => [
  { name: '共享空间', href: '/spaces' },
  { name: title.value, href: `/spaces/${spaceId.value}` },
])

const TABS = [
  { key: 'files', label: '文件' },
  { key: 'members', label: '成员与权限' },
  { key: 'links', label: '共享链接' },
]

/**
 * 当前用户能否把空间转让给别人（= 是不是所有者）。
 *
 * 后端把归属放在 `card.is_owner`（`space` 本身只有 id/name/description/status），
 * 所以优先读它；万一将来 `space` 也带上该字段就直接用，最后才回落到
 * `owner_id` 与当前登录用户比对——转让/解散永远只认 `space.owner_id`。
 */
const canTransfer = computed(() => {
  if (space.value && typeof space.value.is_owner === 'boolean') return space.value.is_owner
  if (typeof card.value.is_owner === 'boolean') return card.value.is_owner
  const ownerId = space.value ? space.value.owner_id : null
  const userId = auth.user ? auth.user.id : null
  return Boolean(ownerId && userId && Number(ownerId) === Number(userId))
})

/** 把当前空间的配额同步给左栏（共享空间页显示对应空间，而不是个人空间）。 */
function syncStorageQuota() {
  const quota = card.value.quota
  if (!space.value || !quota || !quota.capacity_text) return
  storage.setSpace(spaceId.value, space.value.name, quota)
}

/** 把 `/api/spaces/{id}` 的响应写进页面状态（`load` 与静默刷新共用）。 */
function applyDetail(data) {
  space.value = data.space
  restricted.value = Boolean(data.restricted)
  card.value = data.card || card.value
  members.value = data.members || []
  links.value = data.links || []
  roleOptions.value = data.role_options || []
  syncStorageQuota()
}

/** 拉取空间详情。 */
async function load() {
  loading.value = true
  try {
    const data = await spacesApi.spaceDetail(spaceId.value)
    applyDetail(data)
    ui.setCrumbs(crumbs.value)
    document.title = `${data.space.name} · 共享空间`
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 空间文件被改动（上传 / 新建 / 保存 / 删除）后刷新配额。
 *
 * 只重取详情并覆盖 `card`，不重跑 `load()`：`load()` 会把 `loading` 置 true，
 * 整页闪一次骨架屏——用户刚点完保存就看到页面"重载"是很糟的反馈。
 */
async function onFilesChanged() {
  try {
    const data = await spacesApi.spaceDetail(spaceId.value)
    if (data.card) card.value = data.card
    syncStorageQuota()
  } catch (error) {
    // 配额刷新失败不该打断用户操作，下一次进入页面会自然对齐
  }
}

/**
 * 改成员角色。
 * @param {{userId: number, role: string, name: string}} payload 变更
 */
async function changeRole({ userId, role, name }) {
  try {
    const data = await spacesApi.changeRole(spaceId.value, userId, role)
    const row = members.value.find((item) => item.user_id === userId)
    if (row) {
      row.role = data.badge.role
      row.role_label = data.badge.label
    }
    toast.success(`${name} 已改为 ${data.badge.label}`)
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 移除成员。
 * @param {{userId: number, name: string}} payload 成员
 */
async function removeMember({ userId, name }) {
  const accepted = await ui.ask({
    title: `移除 ${name}？`,
    desc: '其上传的文件将保留在空间中，历史审计记录不受影响。',
    okLabel: '移除成员',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    const data = await spacesApi.removeMember(spaceId.value, userId)
    members.value = members.value.filter((item) => item.user_id !== userId)
    card.value = { ...card.value, member_count: data.member_count }
    toast.success(`${name} 已移出空间 · 剩余 ${data.member_count} 人`)
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 转让空间所有权。
 *
 * 不可撤销，所以先走确认框；成功后重新拉一次详情——当事人角色从「所有者」
 * 变成「管理员」、目标行变成所有者徽章，这一整屏都得重画。
 * @param {{userId: number, name: string}} payload 接收者
 */
async function transferOwner({ userId, name }) {
  const accepted = await ui.ask({
    title: `把空间转让给「${name}」？`,
    desc: '转让后你会变成管理员，对方成为所有者。此操作不可撤销。',
    okLabel: '确认转让',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await spacesApi.transferSpace(spaceId.value, userId)
  } catch (error) {
    toast.error(error)
    return
  }
  try {
    applyDetail(await spacesApi.spaceDetail(spaceId.value))
  } catch (error) {
    // 转让已经落库，刷新失败不该被报成"转让失败"；下次进页面自然对齐
  }
  toast.success(`已转让给 ${name}，你现在的角色是管理员`)
}

/**
 * 删除共享链接（立即失效，不可恢复）。
 * @param {object} link 链接卡数据
 */
async function deleteLink(link) {
  const accepted = await ui.ask({
    title: `删除共享链接「${link.title}」？`,
    desc: '删除后这个链接立即失效，已经打开过的人不受影响。',
    okLabel: '删除',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await spacesApi.deleteShare(link.id)
    links.value = links.value.filter((item) => item.id !== link.id)
    if (editingLink.value && editingLink.value.id === link.id) {
      editingLink.value = null
      editShareOpen.value = false
    }
    toast.success('链接已删除')
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 停用 / 启用链接。
 * @param {{id: number, status: string}} payload 目标状态
 */
async function toggleLink({ id, status }) {
  try {
    const data = await spacesApi.setShareStatus(id, status)
    const link = links.value.find((item) => item.id === id)
    if (link) {
      link.status = data.status
      link.status_text = data.status_text
      link.status_tone = data.status === 'active' ? 'moss' : 'muted'
    }
    toast.success(status === 'active' ? '链接已启用' : '链接已停用')
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 复制成功提示。
 * @param {string} url 复制内容（空串表示失败）
 */
function onCopied(url) {
  if (url) toast.success('链接已复制')
  else toast.push({ message: '复制失败，请手动选中链接复制', tone: 'warn' })
}

/**
 * 复制提取码的提示（与链接分开说，免得用户以为复制到的是链接）。
 * @param {string} code 提取码（空串表示失败）
 */
function onCodeCopied(code) {
  if (code) toast.success(`提取码已复制：${code}`)
  else toast.push({ message: '复制失败，请手动选中提取码复制', tone: 'warn' })
}

/**
 * 打开「编辑分享设置」弹窗。
 * @param {object} link 链接卡数据
 */
function openEditShare(link) {
  editingLink.value = link
  editShareOpen.value = true
}

/**
 * 保存成功：用返回值**原地替换**列表里那一条（不再重拉空间详情）。
 * @param {object} share `PATCH /api/shares/{id}` 返回的完整载荷
 */
function onShareSaved(share) {
  const index = links.value.findIndex((item) => item.id === share.id)
  if (index >= 0) links.value.splice(index, 1, share)
  else links.value = [share, ...links.value]
  if (share.need_code && share.access_code) {
    toast.push({ message: `设置已保存 · 提取码 ${share.access_code}`, tone: 'ok' })
  } else {
    toast.success('设置已保存')
  }
}

/**
 * 新建链接成功：插到列表最前，并提示提取码。
 * @param {object} share 新链接
 */
function onShareCreated(share) {
  links.value = [
    {
      id: share.id,
      code: share.code,
      title: share.title || '新建分享',
      url: share.url,
      mode: share.mode,
      mode_text: '',
      mode_upload: share.mode === 'upload',
      need_code: share.need_code,
      // 卡片要能显示「提取码 1234」并支持编辑，这两个字段必须补上
      access_code: share.access_code || null,
      space_id: share.space_id ?? spaceId.value,
      node_id: share.node_id ?? null,
      expires_at: share.expires_at || null,
      expiry_text: share.expiry_text,
      status: share.status,
      status_text: share.status_text,
      status_tone: 'moss',
    },
    ...links.value,
  ]
  if (share.need_code && share.access_code) {
    toast.push({ message: `链接已生成，提取码 ${share.access_code}`, tone: 'ok' })
  } else {
    toast.success('链接已生成')
  }
}

/** 从邀请链接/邀请码里取 code，跳到 /join 页。 */
function goJoin() {
  const raw = joinCode.value.trim()
  if (!raw) return
  const code = raw.split('/').filter(Boolean).pop() || ''
  if (!code) return
  window.location.assign(`/join/${code}`)
}

watch(() => props.id, load)

onMounted(load)
</script>

<template>
  <div>
    <SkeletonBlock v-if="loading" :rows="5" />

    <template v-else-if="space">
      <!-- 非成员：只给"可以用邀请码加入"，不暴露人数/所有者 -->
      <section v-if="restricted" class="card space-restricted">
        <div class="card__body">
          <EmptyState
            title="你还不是这个空间的成员"
            hint="向空间所有者要一条邀请链接，粘贴到下面即可加入"
            icon="lock"
          />
        </div>
        <div class="card__foot join-box">
          <input
            v-model="joinCode"
            class="field__input"
            type="text"
            placeholder="粘贴邀请链接或邀请码"
            @keyup.enter="goJoin"
          />
          <button type="button" class="btn btn--primary btn--sm" :disabled="!joinCode.trim()" @click="goJoin">
            去加入
          </button>
        </div>
      </section>

      <template v-else>
        <div class="space-tabs">
          <button
            v-for="item in TABS"
            :key="item.key"
            type="button"
            class="space-tabs__item"
            :class="{ 'space-tabs__item--active': tab === item.key }"
            @click="tab = item.key"
          >
            {{ item.label }}
          </button>
        </div>

        <!-- 文件：与云空间同一套树 + 预览 + 在线编辑（组件自带边框，不套 .card） -->
        <FileExplorer
          v-if="tab === 'files'"
          owner-type="space"
          :owner-id="spaceId"
          :root-label="space.name"
          @changed="onFilesChanged"
        />

        <!-- 成员与邀请 -->
        <div v-else-if="tab === 'members'" class="space-stack">
          <section class="card">
            <div class="card__head">
              <h2 class="card__title">成员与权限</h2>
              <span class="space-head__side">
                <span v-if="card.quota && card.quota.used_text" class="meta">
                  {{ card.quota.occupied_text || card.quota.used_text }} /
                  {{ card.quota.capacity_text }}
                </span>
                <Badge :text="`${card.member_count} 人`" tone="muted" />
              </span>
            </div>
            <div class="card__body">
              <MemberTable
                :members="members"
                :role-options="roleOptions"
                :can-manage="card.can_manage"
                :can-transfer="canTransfer"
                @change-role="changeRole"
                @remove="removeMember"
                @transfer="transferOwner"
              />
            </div>
          </section>

          <section class="card">
            <div class="card__head">
              <h2 class="card__title">邀请码</h2>
              <span class="meta">对方在「加入空间」里粘贴邀请码即成为成员</span>
            </div>
            <div class="card__body">
              <InvitePanel :space-id="spaceId" :can-manage="card.can_manage" />
            </div>
          </section>
        </div>

        <!-- 共享链接 -->
        <div v-else class="space-stack">
          <div class="space-links__head">
            <h2 class="card__title">共享链接</h2>
            <button
              type="button"
              class="btn btn--ghost btn--sm"
              :disabled="!card.can_reshare"
              :title="card.can_reshare ? '' : '只读成员无创建链接权限'"
              @click="shareModalOpen = true"
            >
              <Icon name="plus" :size="14" />新建共享链接
            </button>
          </div>

          <ShareLinkCard
            v-for="link in links"
            :key="link.id"
            :link="link"
            :can-reshare="card.can_reshare"
            @toggle="toggleLink"
            @copy="onCopied"
            @copy-code="onCodeCopied"
            @edit="openEditShare"
            @delete="deleteLink"
          />

          <p v-if="!links.length" class="meta">还没有共享链接。链接给匿名访客看内容，和「邀请加入」不是一回事。</p>
        </div>
      </template>
    </template>

    <EmptyState
      v-else
      title="空间不存在或你无权访问"
      hint="可以回到共享空间列表重新选择"
      icon="ban"
      action-label="返回共享空间"
      action-to="/spaces"
    />

    <NewShareModal
      v-if="space"
      :open="shareModalOpen"
      :space-id="spaceId"
      :space-name="space.name"
      @close="shareModalOpen = false"
      @created="onShareCreated"
    />

    <EditShareModal
      v-if="space"
      :open="editShareOpen"
      :link="editingLink"
      :space-id="spaceId"
      @close="editShareOpen = false"
      @saved="onShareSaved"
    />
  </div>
</template>

<style scoped>
.space-tabs {
  display: flex;
  gap: 4px;
  border-bottom: 1px solid var(--color-border);
  margin: 0 0 16px;
}

.space-tabs__item {
  padding: 8px 14px;
  border: 0;
  background: none;
  cursor: pointer;
  font-size: 13px;
  color: var(--color-text-muted);
  border-bottom: 2px solid transparent;
}

.space-tabs__item--active {
  color: inherit;
  font-weight: 600;
  border-bottom-color: var(--color-success);
}

.space-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 成员卡片标题右侧：配额文本 + 人数徽标，两个都靠右对齐成一组 */
.space-head__side {
  display: flex;
  align-items: center;
  gap: 10px;
}

.join-box {
  display: flex;
  gap: 8px;
  align-items: center;
}

.join-box .field__input {
  flex: 1;
}
</style>
