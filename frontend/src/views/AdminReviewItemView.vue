<script setup>
/**
 * G5 移动审核（桌面打开也单列居中，max-width 520 —— 宽度由 `admin.css` 控制）。
 *
 * 与 G3 共用同一批接口：`GET /api/review/{id}` 取详情 + `reasons`，
 * `POST /api/review/{id}/decide`、`POST /api/review/{id}/skip` 做动作。
 * 理由码同样**必填**（未选只提示、不发请求）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Badge from '@/components/Badge.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as adminApi from '@/api/admin'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const loading = ref(true)
const detail = ref(null)
const canDecide = ref(true)
const reasonCode = ref('IP.3')
const mediaRevealed = ref(false)
const submitting = ref(false)
const finished = ref(false)

const itemId = computed(() => Number(route.params.id))
/** 位置文案：`position=0` 说明这条已被处理过（不在待处理队列里），不能显示「第 0」。 */
const positionText = computed(() => {
  if (!detail.value) return '待处理'
  const position = Number(detail.value.position || 0)
  const total = Number(detail.value.total || 0)
  if (position > 0) return `第 ${position} / ${total} 条待处理`
  return `该条目已处理 · 当前还有 ${total} 条待处理`
})

/** 拉取单条详情。 */
async function load() {
  loading.value = true
  finished.value = false
  try {
    detail.value = await adminApi.reviewItem(itemId.value)
    canDecide.value = auth.caps.includes('review:decide')
    mediaRevealed.value = false
  } catch (error) {
    toast.error(error)
    detail.value = null
  } finally {
    loading.value = false
  }
}

/**
 * 提交决策。
 * @param {string} action `approve` / `restrict` / `delete` / `escalate`
 */
async function decide(action) {
  if (!detail.value) return
  if (!canDecide.value) {
    toast.warn('只读角色不可执行审核操作')
    return
  }
  if (!reasonCode.value) {
    toast.warn('请先选择理由码，再提交决策')
    return
  }
  if (submitting.value) return
  submitting.value = true
  try {
    const result = await adminApi.decide(detail.value.id, {
      action,
      reason_code: reasonCode.value,
    })
    toast.success(`${result.action_label} · ${result.reason_label}`)
    if (result.next_item_id) {
      await router.replace({ name: 'admin-review-item', params: { id: result.next_item_id } })
    } else {
      finished.value = true
      detail.value = null
    }
  } catch (error) {
    toast.error(error)
  } finally {
    submitting.value = false
  }
}

/** 跳过并看下一条。 */
async function skip() {
  if (!detail.value) return
  try {
    const result = await adminApi.skip(detail.value.id)
    if (result.next_item_id) {
      await router.replace({ name: 'admin-review-item', params: { id: result.next_item_id } })
    } else {
      finished.value = true
      detail.value = null
    }
  } catch (error) {
    toast.error(error)
  }
}

/** 切换媒体可见性。 */
function toggleMedia() {
  mediaRevealed.value = !mediaRevealed.value
}

onMounted(() => {
  ui.setCrumbs([
    { name: '内容审核', href: '/admin/review' },
    { name: '审核处理', href: `/admin/review/${itemId.value}` },
  ])
  load()
})
</script>

<template>
  <div class="admin-mobile-review">
    <header class="mobile-review-head">
      <router-link class="btn btn--quiet btn--icon" to="/admin/review" aria-label="返回队列">
        <Icon name="chevron-left" :size="18" />
      </router-link>
      <span class="mobile-review-head__pos mono">{{ positionText }}</span>
      <button
        type="button"
        class="btn btn--quiet btn--icon"
        aria-label="更多"
        @click="ui.openPlaceholder('更多操作', '桌面端详情页')"
      >
        <Icon name="more" :size="18" />
      </button>
    </header>

    <SkeletonBlock v-if="loading" :rows="5" />

    <EmptyState
      v-else-if="finished || !detail"
      title="队列已清空"
      hint="已经处理完所有待审条目，可以返回队列或总览"
      icon="check"
      action-label="返回审核台"
      action-to="/admin/review"
    />

    <template v-else>
      <p v-if="!canDecide" class="inline-alert admin-readonly">
        只读审计员：决策按钮已禁用（服务端同样返回 403）
      </p>

      <article class="card mobile-review-card">
        <div class="mobile-review-card__head">
          <Badge :text="detail.queue_label" tone="ochre" />
          <span class="mobile-review-wait mono">等待 {{ detail.wait_text }}</span>
        </div>

        <h1 class="mobile-review-title">{{ detail.file_name }}</h1>
        <p class="mobile-review-source">
          {{ detail.owner_label }} · {{ detail.uploader_label }} 上传
          <template v-if="detail.history"> · 被举报 {{ detail.history.warnings }} 次</template>
        </p>

        <div class="admin-media mobile-review-media">
          <div class="admin-media__placeholder" :class="{ blurred: !mediaRevealed }">
            <Icon name="image" :size="26" />
          </div>
          <button type="button" class="admin-media__reveal" @click="toggleMedia">
            {{ mediaRevealed ? '点击隐藏内容' : '点击查看内容' }}
          </button>
        </div>

        <p class="mobile-review-signal">
          {{ (detail.signals && detail.signals[0]) || `风险分 ${detail.risk_score}` }}
        </p>
        <p class="mobile-review-history meta">
          上传者近 90 天：警告 {{ detail.history.warnings }} · 移除 {{ detail.history.removed }}
        </p>

        <div class="mobile-review-reason">
          <label class="field">
            <span class="field__label">理由码</span>
            <select v-model="reasonCode" class="select" aria-label="理由码">
              <option value="">请选择理由码</option>
              <option v-for="reason in detail.reasons" :key="reason.value" :value="reason.value">
                {{ reason.label }}
              </option>
            </select>
          </label>
          <p class="meta">理由码为必填项，用于事后追溯</p>
        </div>
      </article>

      <div class="mobile-actions">
        <button
          type="button"
          class="btn mobile-actions__ok"
          :disabled="!canDecide || submitting"
          @click="decide('approve')"
        >
          通过
        </button>
        <button
          type="button"
          class="btn btn--ghost"
          :disabled="!canDecide || submitting"
          @click="decide('restrict')"
        >
          限制可见
        </button>
        <button
          type="button"
          class="btn btn--primary"
          :disabled="!canDecide || submitting"
          @click="decide('delete')"
        >
          删除并通知
        </button>
        <button
          type="button"
          class="btn btn--ghost"
          :disabled="!canDecide || submitting"
          @click="decide('escalate')"
        >
          升级
        </button>
      </div>

      <button type="button" class="mobile-skip" :disabled="!canDecide" @click="skip">
        跳过并看下一条 ›
      </button>
    </template>
  </div>
</template>
