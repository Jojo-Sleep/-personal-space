<script setup>
/**
 * G3 内容审核（桌面三栏：队列 / 批量条 / 右 420 上下文面板）。
 *
 * 关键约束：
 * - 理由码 **8 条来自接口**（`/api/review` 与 `/api/review/{id}` 的 `reasons`），前端不硬编码；
 * - 未选理由码点决策 → 只 toast 提示、**不发请求**（后端也会 422 兜底）；
 * - 面板切换走 `GET /api/review/{id}` 按需拉取（不整页重载，列表与计数不闪）；
 * - 媒体区默认模糊，**区域里只有"点击揭示"这一行提示**，文件名放在下方文件卡里；
 * - 快捷键 `A / R / E / ↑`：焦点在 input/textarea/select/contenteditable 内时不触发。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Badge from '@/components/Badge.vue'
import Chip from '@/components/Chip.vue'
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
const rows = ref([])
const chips = ref([])
const counts = ref({})
const bar = ref({ pending: 0, avg_minutes: 0, sla_rate: '—' })
const detail = ref(null)
const canDecide = ref(false)

const selected = ref([])
const reasonCode = ref('IP.3')
const decisionNote = ref('')
const mediaRevealed = ref(false)
const submitting = ref(false)

const queueKey = computed(() => (typeof route.query.queue === 'string' ? route.query.queue : 'all'))
const currentId = computed(() => (detail.value ? detail.value.id : null))
const reasonOptions = computed(() => (detail.value && detail.value.reasons) || [])

const subLine = computed(
  () =>
    `待处理 ${bar.value.pending} 条 · 平均首审 ${bar.value.avg_minutes} 分钟 · SLA ${bar.value.sla_rate}`,
)

const batchDisabled = computed(
  () => !canDecide.value || selected.value.length === 0 || !reasonCode.value,
)

/** 拉取队列（含服务端选中的条目详情，支持 `?item=` 深链）。 */
async function loadQueue() {
  loading.value = true
  try {
    const data = await adminApi.reviewQueue({
      queue: queueKey.value,
      q: typeof route.query.q === 'string' ? route.query.q : '',
      item: route.query.item ? Number(route.query.item) : undefined,
    })
    rows.value = data.rows || []
    chips.value = data.chips || []
    counts.value = data.counts || {}
    bar.value = data.bar || bar.value
    canDecide.value = Boolean(data.can_decide)
    detail.value = data.detail || null
    mediaRevealed.value = false
    selected.value = []
    // 默认理由是 IP.3（与设计稿一致），接口没给就留空
    if (!reasonCode.value && data.reasons && data.reasons.length) {
      reasonCode.value = data.reasons[0].value
    }
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 选中队列里的某一条（只拉详情，不重载列表）。
 * @param {number} id 条目 id
 */
async function selectItem(id) {
  if (!id || (detail.value && detail.value.id === id)) return
  await router.replace({
    name: 'admin-review',
    query: { ...route.query, item: String(id) },
  })
  try {
    detail.value = await adminApi.reviewItem(id)
    mediaRevealed.value = false
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 切换 chips。
 * @param {object} chip 芯片
 */
async function selectChip(chip) {
  const query = { queue: chip.key }
  if (route.query.q) query.q = route.query.q
  await router.replace({ name: 'admin-review', query })
}

/**
 * 勾选 / 取消勾选。
 * @param {number} id 条目 id
 * @param {boolean} checked 是否选中
 */
function toggleSelect(id, checked) {
  if (checked) {
    if (!selected.value.includes(id)) selected.value = [...selected.value, id]
  } else {
    selected.value = selected.value.filter((item) => item !== id)
  }
}

/** 切换媒体可见性。 */
function toggleMedia() {
  mediaRevealed.value = !mediaRevealed.value
}

/**
 * 提交单条决策。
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
  const itemId = detail.value.id
  try {
    const result = await adminApi.decide(itemId, {
      action,
      reason_code: reasonCode.value,
      note: decisionNote.value || undefined,
    })
    toast.success(`${result.action_label} · ${result.reason_label}`)

    rows.value = rows.value.filter((row) => row.id !== itemId)
    bar.value = { ...bar.value, pending: result.remaining }
    chips.value = chips.value.map((chip) =>
      chip.key === 'all' ? { ...chip, count: result.remaining } : chip,
    )
    counts.value = { ...counts.value, all: result.remaining }
    decisionNote.value = ''

    if (result.next_item_id) {
      await router.replace({
        name: 'admin-review',
        query: { ...route.query, item: String(result.next_item_id) },
      })
      detail.value = await adminApi.reviewItem(result.next_item_id)
      mediaRevealed.value = false
    } else {
      detail.value = null
      const query = { ...route.query }
      delete query.item
      await router.replace({ name: 'admin-review', query })
    }
  } catch (error) {
    toast.error(error)
  } finally {
    submitting.value = false
  }
}

/**
 * 批量决策。
 * @param {'approve'|'delete'} action 动作
 */
async function decideBatch(action) {
  if (batchDisabled.value) {
    if (!reasonCode.value) toast.warn('批量操作同样强制填写理由码')
    return
  }
  try {
    const ids = [...selected.value]
    const result = await adminApi.decideBatch({ ids, action, reason_code: reasonCode.value })
    toast.success(`已批量处理 ${result.processed ?? ids.length} 条`)
    await loadQueue()
  } catch (error) {
    toast.error(error)
  }
}

/** 移动到下一条（↑ 快捷键 / 队列末尾后回到第一条）。 */
async function nextItem() {
  if (!rows.value.length) return
  const index = rows.value.findIndex((row) => row.id === currentId.value)
  const next = rows.value[(index + 1) % rows.value.length]
  if (next) await selectItem(next.id)
}

/**
 * 全局快捷键：A 通过 / R 删除 / E 升级 / ↑ 下一条。
 * @param {KeyboardEvent} event 键盘事件
 */
function onKeydown(event) {
  const target = event.target
  const tag = target && target.tagName ? target.tagName : ''
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return
  if (target && target.isContentEditable) return
  if (event.metaKey || event.ctrlKey || event.altKey) return

  const key = event.key.toLowerCase()
  if (key === 'a') {
    event.preventDefault()
    decide('approve')
  } else if (key === 'r') {
    event.preventDefault()
    decide('delete')
  } else if (key === 'e') {
    event.preventDefault()
    decide('escalate')
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    nextItem()
  }
}

watch(() => route.fullPath, loadQueue)

onMounted(() => {
  ui.setCrumbs([{ name: '内容审核', href: '/admin/review' }])
  window.addEventListener('keydown', onKeydown)
  loadQueue()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div>
    <header class="admin-page-head">
      <div>
        <h1 class="admin-page-head__title">内容审核</h1>
        <p class="admin-page-head__sub">{{ subLine }}</p>
      </div>
      <div class="admin-page-head__actions">
        <span class="admin-hotkeys mono">A 通过 · R 删除 · E 升级 · ↑ 下一条</span>
      </div>
    </header>

    <p v-if="!canDecide" class="inline-alert admin-readonly">
      <Icon name="lock" :size="14" />
      只读审计员：可以查看全部队列与历史，但决策与批量操作已禁用（服务端同样返回 403）。
    </p>

    <div class="admin-chips admin-chips--review">
      <Chip
        v-for="chip in chips"
        :key="chip.key"
        :label="chip.label"
        :count="chip.count"
        :active="chip.active"
        @click="selectChip(chip)"
      />
    </div>

    <SkeletonBlock v-if="loading" :rows="6" />

    <div v-else class="admin-split">
      <div class="admin-split__main">
        <section class="card admin-table-card">
          <table class="table admin-review-table">
            <thead>
              <tr>
                <th class="admin-col-check"></th>
                <th>文件 / 信号</th>
                <th class="admin-col-owner">归属与上传者</th>
                <th class="admin-col-wait">等待</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in rows"
                :key="row.id"
                class="admin-review-row"
                :class="{ 'admin-review-row--active': row.id === currentId }"
                @click="selectItem(row.id)"
              >
                <td class="admin-col-check" @click.stop>
                  <input
                    class="admin-check"
                    type="checkbox"
                    :checked="selected.includes(row.id)"
                    :aria-label="`选择 ${row.file_name}`"
                    @change="toggleSelect(row.id, $event.target.checked)"
                  />
                </td>
                <td>
                  <div class="admin-review-file">
                    <Badge
                      :text="row.queue_label"
                      :tone="row.queue === 'ip' ? 'ochre' : 'muted'"
                    />
                    <span class="admin-review-name truncate">{{ row.file_name }}</span>
                  </div>
                  <p class="admin-review-signals mono">
                    {{ (row.signals || []).slice(0, 2).join(' · ') }}
                  </p>
                </td>
                <td class="admin-col-owner">
                  <span class="admin-review-owner">{{ row.owner_label }}</span>
                  <span class="admin-review-uploader">{{ row.uploader }} 上传</span>
                </td>
                <td class="admin-col-wait">
                  <span class="admin-wait mono" :class="{ 'admin-wait--urgent': row.urgent }">
                    {{ row.wait_text }}
                  </span>
                </td>
              </tr>
              <tr v-if="!rows.length">
                <td colspan="4">
                  <p class="meta">队列已清空 · 待处理 0 条，可以返回总览看其它指标</p>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <div v-show="selected.length" class="batch-bar">
          <span>已选 <strong>{{ selected.length }}</strong> 条</span>
          <button
            type="button"
            class="btn btn--sm"
            :disabled="batchDisabled"
            @click="decideBatch('approve')"
          >
            批量通过
          </button>
          <button
            type="button"
            class="btn btn--sm"
            :disabled="batchDisabled"
            @click="decideBatch('delete')"
          >
            批量删除并通知
          </button>
          <span class="batch-bar__hint">批量操作同样强制填写理由码</span>
        </div>
      </div>

      <aside class="panel--context admin-panel" aria-label="审核上下文">
        <template v-if="detail">
          <div class="admin-media">
            <div class="admin-media__placeholder" :class="{ blurred: !mediaRevealed }">
              <Icon name="image" :size="30" />
            </div>
            <button type="button" class="admin-media__reveal" @click="toggleMedia">
              {{ mediaRevealed ? '点击隐藏内容' : '媒体默认模糊 · 点击揭示' }}
            </button>
          </div>

          <div class="admin-panel__filecard">
            <h2 class="admin-panel__file">{{ detail.file_name }}</h2>
            <p class="admin-panel__meta mono">
              {{ detail.mime }}<template v-if="detail.size_bytes">
                · {{ (detail.size_bytes / 1048576).toFixed(1) }} MB</template
              >
              · 上传于 {{ detail.created_text }}
            </p>
          </div>

          <ul class="admin-panel__signals">
            <li v-for="(signal, index) in detail.signals || []" :key="index">{{ signal }}</li>
            <li>风险分 {{ detail.risk_score === null || detail.risk_score === undefined ? '—' : Number(detail.risk_score).toFixed(2) }}</li>
          </ul>

          <div class="admin-panel__history">
            <p class="admin-panel__label">上传者历史 · 近 90 天</p>
            <div class="admin-history-grid">
              <div>
                <p class="admin-history-grid__value mono">{{ detail.history.warnings }}</p>
                <p class="admin-history-grid__label">警告</p>
              </div>
              <div>
                <p class="admin-history-grid__value mono">{{ detail.history.removed }}</p>
                <p class="admin-history-grid__label">内容被移除</p>
              </div>
              <div>
                <p class="admin-history-grid__value mono">{{ detail.history.appeal_pct }}%</p>
                <p class="admin-history-grid__label">申诉撤销率</p>
              </div>
            </div>
            <p class="admin-panel__hint-ok">{{ detail.history.note }}</p>
          </div>

          <div class="admin-panel__decision">
            <p class="admin-panel__label">做出决策</p>
            <label class="field">
              <span class="field__label">理由码（必填）</span>
              <select v-model="reasonCode" class="select" aria-label="理由码">
                <option value="">请选择理由码</option>
                <option v-for="reason in reasonOptions" :key="reason.value" :value="reason.value">
                  {{ reason.label }}
                </option>
              </select>
            </label>
            <label class="field">
              <span class="field__label">备注（可选，一并存入审计）</span>
              <textarea
                v-model="decisionNote"
                class="textarea admin-note-input"
                rows="3"
                placeholder="补充说明，会写入审计日志"
              ></textarea>
            </label>

            <div class="admin-decision-actions">
              <button
                type="button"
                class="btn btn--ghost"
                :disabled="!canDecide || submitting"
                @click="decide('approve')"
              >
                通过并还原
              </button>
              <button
                type="button"
                class="btn btn--ghost"
                :disabled="!canDecide || submitting"
                @click="decide('restrict')"
              >
                限制可见范围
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
                升级专家复核
              </button>
            </div>
            <p class="admin-panel__foot-note meta">
              决策、理由码与内容快照将写入审计日志，保留 180 天
            </p>
          </div>
        </template>
        <p v-else class="meta">队列已清空 · 当前没有待处理条目</p>
      </aside>
    </div>
  </div>
</template>
