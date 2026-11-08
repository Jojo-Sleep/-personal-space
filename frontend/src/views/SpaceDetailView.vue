<script setup>
/**
 * D4 共享空间详情 / M4。
 *
 * 关键约束：
 * - 非成员返回 `restricted: true`（HTTP 200，不是 403/404）→ 渲染受限视图：
 *   **只给空间卡 + 人数 + 所有者 + 归属说明，绝不渲染成员邮箱与链接卡**；
 * - 权限位来自 `card.can_manage` / `card.can_reshare`：按钮 disabled 只是体验兜底，
 *   服务端仍会 403（`toast.error` 显示中文原因，不白屏）；
 * - 成员表与链接卡分别复用 `MemberTable` / `ShareLinkCard`（不重写一遍）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import Avatar from '@/components/Avatar.vue'
import Badge from '@/components/Badge.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import MemberTable from '@/components/MemberTable.vue'
import ProgressBar from '@/components/ProgressBar.vue'
import ShareLinkCard from '@/components/ShareLinkCard.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const toast = useToastStore()
const ui = useUiStore()

const loading = ref(true)
const space = ref(null)
const card = ref({ member_count: 0, owner_name: '', quota: {}, can_manage: false, can_reshare: false })
const members = ref([])
const avatars = ref([])
const avatarExtra = ref(0)
const links = ref([])
const restricted = ref(false)
const roleOptions = ref([])
const ownershipNote = ref('')

const spaceId = computed(() => Number(route.params.id))

const title = computed(() => (space.value ? space.value.name : '共享空间'))

const crumbs = computed(() => [
  { name: '共享空间', href: '/spaces' },
  { name: title.value, href: `/spaces/${spaceId.value}` },
])

/** 拉取空间详情。 */
async function load() {
  loading.value = true
  try {
    const data = await spacesApi.spaceDetail(spaceId.value)
    space.value = data.space
    card.value = data.card
    restricted.value = Boolean(data.restricted)
    members.value = data.members || []
    avatars.value = data.avatars || []
    avatarExtra.value = data.avatar_extra || 0
    links.value = data.links || []
    roleOptions.value = data.role_options || []
    ownershipNote.value = data.ownership_note || ''
    ui.setCrumbs(crumbs.value)
    document.title = `${data.space.name} · 知远空间`
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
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
    // 403 / 409 都以中文原因提示，不改变界面状态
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

/** 邀请成员（占位：依赖团队目录与邀请邮件服务）。 */
function invite() {
  ui.openPlaceholder('邀请成员', '团队目录与邀请邮件服务')
}

/** 新建共享链接（占位：依赖分享策略中心）。 */
function createLink() {
  ui.openPlaceholder('新建共享链接', '分享策略中心')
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

watch(() => route.params.id, load)

onMounted(load)
</script>

<template>
  <div>
    <SkeletonBlock v-if="loading" :rows="5" />

    <template v-else-if="space">
      <section class="space-card card">
        <div class="space-card__main">
          <h1 class="space-card__title">{{ space.name }}</h1>
          <p class="space-card__desc">{{ space.description }}</p>
        </div>
        <div class="space-card__side">
          <div class="avatar-stack">
            <Avatar
              v-for="(person, index) in avatars"
              :key="`${person.name}-${index}`"
              :name="person.name"
              :color="person.color"
              :size="32"
            />
            <span v-if="avatarExtra" class="avatar-stack__more">+{{ avatarExtra }}</span>
          </div>
          <p class="meta">
            {{ card.member_count }} 名成员 · 空间配额 {{ card.quota.used_text }} / {{ card.quota.capacity_text }}
          </p>
          <div class="space-card__quota">
            <ProgressBar
              :value="card.quota.percent"
              :level="card.quota.level"
              :label="`${space.name} 配额`"
            />
          </div>
        </div>
        <div v-if="!restricted" class="space-card__actions">
          <button
            type="button"
            class="btn btn--primary"
            :disabled="!card.can_manage"
            :title="card.can_manage ? '' : '只读成员无邀请权限'"
            @click="invite"
          >
            <Icon name="users" :size="16" />邀请成员
          </button>
        </div>
      </section>

      <section v-if="restricted" class="card space-restricted">
        <div class="card__body">
          <EmptyState
            title="你还不是这个空间的成员"
            hint="成员与共享链接仅对空间成员可见，可联系所有者邀请加入"
            icon="lock"
          />
        </div>
        <div class="card__foot">
          <span class="meta">该空间共 {{ card.member_count }} 人 · 所有者 {{ card.owner_name }}</span>
        </div>
      </section>

      <div v-else class="space-grid">
        <section class="card" aria-labelledby="members-title">
          <div class="card__head">
            <h2 id="members-title" class="card__title">成员与权限</h2>
            <button
              type="button"
              class="btn btn--ghost btn--sm space-add"
              :disabled="!card.can_manage"
              :title="card.can_manage ? '' : '只读成员无添加权限'"
              @click="invite"
            >
              <Icon name="plus" :size="14" />添加成员
            </button>
          </div>
          <div class="card__body">
            <MemberTable
              :members="members"
              :role-options="roleOptions"
              :can-manage="card.can_manage"
              @change-role="changeRole"
              @remove="removeMember"
            />
          </div>
        </section>

        <section class="space-links" aria-labelledby="links-title">
          <div class="space-links__head">
            <h2 id="links-title" class="card__title">共享链接</h2>
          </div>

          <ShareLinkCard
            v-for="link in links"
            :key="link.id"
            :link="link"
            :can-reshare="card.can_reshare"
            @toggle="toggleLink"
            @copy="onCopied"
            @placeholder="ui.openPlaceholder($event.feature, $event.dep)"
          />

          <button
            type="button"
            class="link-new"
            :disabled="!card.can_reshare"
            :title="card.can_reshare ? '' : '只读成员无创建链接权限'"
            @click="createLink"
          >
            <Icon name="plus" :size="16" />新建共享链接
          </button>
        </section>
      </div>

      <section class="card ownership-card">
        <div class="card__head">
          <h2 class="card__title">共享空间的文件归属</h2>
        </div>
        <div class="card__body">
          <p class="ownership-card__text">{{ ownershipNote }}</p>
        </div>
      </section>

      <p class="meta">
        <Badge text="演示数据" tone="muted" /> · 角色变更与链接状态会写入审计链
      </p>
    </template>

    <EmptyState
      v-else
      title="空间不存在或你无权访问"
      hint="可以回到共享空间列表重新选择"
      icon="ban"
      action-label="返回共享空间"
      action-to="/spaces"
    />
  </div>
</template>
