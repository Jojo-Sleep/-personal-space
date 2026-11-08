<script setup>
/**
 * D4 共享空间列表 / M4。
 *
 * 卡片数据全部来自 `GET /api/spaces`（含配额水位与所有者），前端不拼任何数字。
 * 新建空间是占位功能（依赖团队目录与邀请邮件服务），统一走 `ui.openPlaceholder()`。
 */
import { onMounted, ref } from 'vue'

import Badge from '@/components/Badge.vue'
import ProgressBar from '@/components/ProgressBar.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as spacesApi from '@/api/spaces'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const toast = useToastStore()
const ui = useUiStore()

const cards = ref([])
const loading = ref(true)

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
        <p class="page-head__sub">共 {{ cards.length }} 个空间 · 成员与链接都在各自页面里</p>
      </div>
      <div class="page-head__actions">
        <button
          type="button"
          class="btn btn--primary"
          @click="ui.openPlaceholder('新建共享空间', '团队目录与邀请邮件服务')"
        >
          <Icon name="plus" :size="16" />新建共享空间
        </button>
      </div>
    </div>

    <SkeletonBlock v-if="loading" :rows="4" />

    <div v-else class="space-list-grid">
      <router-link
        v-for="card in cards"
        :key="card.space.id"
        class="card space-list-card"
        :to="`/spaces/${card.space.id}`"
      >
        <div class="space-list-card__head">
          <h2 class="space-list-card__title">{{ card.space.name }}</h2>
          <Badge :text="`${card.member_count} 人`" tone="muted" />
        </div>
        <p class="space-list-card__desc truncate-2">{{ card.space.description }}</p>
        <div class="space-list-card__quota">
          <span class="meta">{{ card.quota.used_text }} / {{ card.quota.capacity_text }}</span>
          <ProgressBar :value="card.quota.percent" :level="card.quota.level" :label="`${card.space.name} 配额`" />
        </div>
        <p class="meta">所有者 {{ card.owner_name }}</p>
      </router-link>
    </div>
  </div>
</template>
