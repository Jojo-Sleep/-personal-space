<script setup>
/**
 * D4 共享空间列表 / M4。
 *
 * 卡片数据全部来自 `GET /api/spaces`（含配额水位与所有者），前端不拼任何数字。
 * 新建空间走真实的 `POST /api/spaces`（创建者成为 Owner），不再是占位说明层。
 *
 * 头部有两个入口：「新建共享空间」与「加入共享空间」。后者是给**已经在站内**的
 * 用户用的——他手上往往只有一段从聊天记录里复制的邀请链接，不该被要求去地址栏
 * 拼 URL（站外的邀请链接仍然走 `/join/:code` 落地页）。
 *
 * 卡片右上角是空间操作菜单，两条规则（对应后端 `space_ops`）：
 * - **所有者**：只能「转让所有权（自己退出）」或「解散空间（连文件一起删）」，
 *   没有「直接退出」——空间不能无主；
 * - **普通成员**：只有「退出空间」，他上传的文件留在空间里。
 */
import { onMounted, ref } from 'vue'

import Badge from '@/components/Badge.vue'
import DropdownMenu from '@/components/DropdownMenu.vue'
import EmptyState from '@/components/EmptyState.vue'
import JoinSpaceModal from '@/components/JoinSpaceModal.vue'
import NewSpaceModal from '@/components/NewSpaceModal.vue'
import ProgressBar from '@/components/ProgressBar.vue'
import TransferSpaceModal from '@/components/TransferSpaceModal.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as spacesApi from '@/api/spaces'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const toast = useToastStore()
const ui = useUiStore()
const auth = useAuthStore()

const cards = ref([])
const loading = ref(true)
const createOpen = ref(false)
const joinOpen = ref(false)
const transferOpen = ref(false)
const transferTarget = ref({ id: 0, name: '' })

/** 拉取空间列表。 */
async function load() {
  loading.value = true
  try {
    const data = await spacesApi.listSpaces()
    cards.value = data.cards || []
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 成员关系变了以后刷两处：本页卡片 + 侧栏空间列表（`auth.nav.spaces`）。
 * 侧栏不刷的话，退出的空间会一直挂在左边，点进去才发现 404。
 */
async function reload() {
  await load()
  try {
    await auth.refresh()
  } catch (error) {
    /* 侧栏刷新失败不影响列表本身，下次整页加载会对齐 */
  }
}

/**
 * 新建成功：直接进新空间的「文件」页（空目录 + 上传引导）。
 * @param {{space_id: number}} data 新建结果
 */
function onCreated(data) {
  createOpen.value = false
  window.location.assign(`/spaces/${data.space_id}`)
}

/**
 * 退出空间（普通成员）。
 * @param {object} card 空间卡
 */
async function leave(card) {
  const accepted = await ui.ask({
    title: `退出「${card.space.name}」？`,
    desc: '你将失去这个空间的访问权限。你上传过的文件会保留在空间里，不会跟着你消失。',
    okLabel: '退出空间',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    await spacesApi.leaveSpace(card.space.id)
    toast.success(`已退出「${card.space.name}」`)
    await reload()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 解散空间（所有者）：文件、链接、成员一起删，不可恢复。
 * @param {object} card 空间卡
 */
async function dissolve(card) {
  const quota = card.quota && card.quota.used_text ? `（当前占用 ${card.quota.occupied_text || card.quota.used_text}）` : ''
  const accepted = await ui.ask({
    title: `解散「${card.space.name}」？`,
    desc: `空间里的全部文件和回收站会被永久删除${quota}，${card.member_count} 名成员同时失去访问权。此操作不可恢复。`,
    okLabel: '解散并删除',
    tone: 'danger',
  })
  if (!accepted) return
  try {
    const data = await spacesApi.dissolveSpace(card.space.id)
    toast.success(`「${data.name}」已解散 · 删除 ${data.files} 个文件`)
    await reload()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 打开「转让所有权」弹窗。
 * @param {object} card 空间卡
 */
function openTransfer(card) {
  transferTarget.value = { id: card.space.id, name: card.space.name }
  transferOpen.value = true
}

onMounted(() => {
  ui.setCrumbs([{ name: '共享空间', href: '/spaces' }])
  load()
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-head__title">共享空间</h1>
        <p class="page-head__sub">
          共 {{ cards.length }} 个空间 · 只显示你参与的空间
        </p>
      </div>
      <div class="page-head__actions">
        <button
          type="button"
          class="btn btn--ghost"
          @click="joinOpen = true"
        >
          <Icon name="link" :size="16" />加入共享空间
        </button>
        <button
          type="button"
          class="btn btn--primary"
          @click="createOpen = true"
        >
          <Icon name="plus" :size="16" />新建共享空间
        </button>
      </div>
    </div>

    <SkeletonBlock v-if="loading" :rows="4" />

    <EmptyState
      v-else-if="!cards.length"
      title="还没有共享空间"
      hint="新建一个空间自己用，或者用别人给的邀请链接加入"
      icon="users"
      action-label="新建共享空间"
      @action="createOpen = true"
    />

    <div v-else class="space-list-grid">
      <div v-for="card in cards" :key="card.space.id" class="card space-list-card">
        <router-link class="space-list-card__link" :to="`/spaces/${card.space.id}`">
          <div class="space-list-card__head">
            <h2 class="space-list-card__title">{{ card.space.name }}</h2>
            <Badge :text="`${card.member_count} 人`" tone="muted" />
          </div>
          <p class="space-list-card__desc truncate-2">{{ card.space.description }}</p>
          <div class="space-list-card__quota">
            <span class="meta">
              {{ card.quota.occupied_text || card.quota.used_text }} /
              {{ card.quota.capacity_text }}
            </span>
            <ProgressBar
              :value="card.quota.occupied_percent ?? card.quota.percent"
              :level="card.quota.occupied_level || card.quota.level"
              :label="`${card.space.name} 配额`"
            />
          </div>
          <p class="meta">
            所有者 {{ card.owner_name }}
            <span v-if="!card.is_owner && card.role_label"> · 我的角色 {{ card.role_label }}</span>
          </p>
        </router-link>

        <DropdownMenu class="space-list-card__menu">
          <template #trigger="{ toggle, open }">
            <button
              type="button"
              class="btn btn--quiet btn--icon btn--sm"
              :aria-expanded="open ? 'true' : 'false'"
              aria-haspopup="true"
              :aria-label="`${card.space.name} 的空间操作`"
              @click="toggle"
            >
              <Icon name="more" :size="16" />
            </button>
          </template>
          <template #menu="{ open, close }">
            <div v-show="open" class="popover space-list-card__popover">
              <button
                v-if="card.is_owner"
                type="button"
                class="popover__item"
                @click="close(); openTransfer(card)"
              >
                <Icon name="user-check" :size="15" />转让所有权
              </button>
              <button
                v-if="card.is_owner"
                type="button"
                class="popover__item popover__item--danger"
                @click="close(); dissolve(card)"
              >
                <Icon name="trash" :size="15" />解散空间
              </button>
              <button
                v-if="!card.is_owner"
                type="button"
                class="popover__item popover__item--danger"
                @click="close(); leave(card)"
              >
                <Icon name="logout" :size="15" />退出空间
              </button>
            </div>
          </template>
        </DropdownMenu>
      </div>
    </div>

    <NewSpaceModal :open="createOpen" @close="createOpen = false" @created="onCreated" />
    <JoinSpaceModal :open="joinOpen" @close="joinOpen = false" />
    <TransferSpaceModal
      :open="transferOpen"
      :space-id="transferTarget.id"
      :space-name="transferTarget.name"
      @close="transferOpen = false"
      @done="reload"
    />
  </div>
</template>

<style scoped>
/* 卡片本体是普通 div，`router-link` 只负责正文区：菜单按钮不能嵌在 <a> 里面。 */
.space-list-card {
  position: relative;
}

.space-list-card__link {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  color: inherit;
  text-decoration: none;
}

/* 右上角让出 34px 给菜单按钮，徽标自然往左收 */
.space-list-card__head {
  padding-right: 34px;
}

.space-list-card__menu {
  position: absolute;
  top: 10px;
  right: 10px;
}

.space-list-card__popover {
  top: 100%;
  right: 0;
  margin-top: 4px;
}

.popover__item--danger {
  color: var(--color-danger);
}
</style>
