<script setup>
/**
 * G4 审计日志。
 *
 * 四个筛选项（时间范围 / 队列 / 动作类型 / 含系统自动）都写进 URL（`router.replace`），
 * 刷新与分享链接都能还原；后端 `GET /api/audit` 已经做了同样的收敛（非法值回落默认）。
 *
 * 导出走**保留的显式路由** `/admin/audit/export.csv`，用 `<a download>` 触发：
 * 不能用 fetch —— 那是流式 CSV（带 BOM），`response.json()` 会直接炸。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Badge from '@/components/Badge.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as adminApi from '@/api/admin'
import { formatNumber } from '@/utils/format'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const loading = ref(true)
const data = ref({
  rows: [],
  total: 0,
  chain_total: 0,
  tail_seq: 0,
  tail_hash: '',
  tail_hash_short: '',
  snapshot_at: '',
  retention_note: '',
  sample_note: '',
  filters: { range_key: '24h', queue_key: 'all', action_key: 'all', include_system: true, keyword: '' },
  options: { time_ranges: [], queue_groups: [], actions: [] },
  can_export: false,
  can_verify: false,
})

const keyword = ref('')
const expanded = ref([])
const verifying = ref(false)
const verifyText = ref('未校验 · 点击后从 seq=1 重算全部哈希')
const verifyTone = ref('')

const subLine = computed(() => `仅追加不可修改 · ${data.value.retention_note}`)

/** 导出链接（带上当前筛选，`<a download>` 直接用）。 */
const exportHref = computed(() => {
  const filters = data.value.filters || {}
  const params = new URLSearchParams({
    range: filters.range_key || '24h',
    queue: filters.queue_key || 'all',
    action: filters.action_key || 'all',
    system: filters.include_system ? '1' : '0',
    q: filters.keyword || '',
  })
  return `/admin/audit/export.csv?${params.toString()}`
})

/** 当前筛选 → URL query。 */
function currentQuery(patch = {}) {
  const filters = data.value.filters || {}
  return {
    range: filters.range_key || '24h',
    queue: filters.queue_key || 'all',
    action: filters.action_key || 'all',
    system: filters.include_system ? '1' : '0',
    q: filters.keyword || undefined,
    ...patch,
  }
}

/** 拉取审计行。 */
async function load() {
  loading.value = true
  try {
    const params = {
      range: typeof route.query.range === 'string' ? route.query.range : '24h',
      queue: typeof route.query.queue === 'string' ? route.query.queue : 'all',
      action: typeof route.query.action === 'string' ? route.query.action : 'all',
      system: typeof route.query.system === 'string' ? route.query.system : '1',
      q: typeof route.query.q === 'string' ? route.query.q : '',
    }
    keyword.value = params.q
    data.value = await adminApi.auditLogs(params)
    expanded.value = []
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 改变筛选项（下拉/复选框立即生效）。
 * @param {string} key 字段名
 * @param {string|boolean} value 新值
 */
async function changeFilter(key, value) {
  const patch = {}
  if (key === 'range') patch.range = value
  if (key === 'queue') patch.queue = value
  if (key === 'action') patch.action = value
  if (key === 'system') patch.system = value ? '1' : '0'
  await router.replace({ name: 'admin-audit', query: currentQuery(patch) })
}

/** 关键词检索（回车提交）。 */
async function submitSearch() {
  await router.replace({
    name: 'admin-audit',
    query: currentQuery({ q: keyword.value.trim() || undefined }),
  })
}

/**
 * 展开 / 收起一行。
 * @param {number} seq 序号
 */
function toggleRow(seq) {
  expanded.value = expanded.value.includes(seq)
    ? expanded.value.filter((item) => item !== seq)
    : [...expanded.value, seq]
}

/** 校验全链。 */
async function verifyChain() {
  if (!data.value.can_verify || verifying.value) return
  verifying.value = true
  verifyText.value = '校验中…'
  verifyTone.value = ''
  try {
    const result = await adminApi.verifyChain()
    if (result.ok) {
      verifyText.value = `完整 · 已重算 ${formatNumber(result.count)} 条哈希，未发现断裂`
      verifyTone.value = 'ok'
      toast.success('哈希链完整')
    } else {
      verifyText.value = `断裂于 seq=${result.broken_seq}（共 ${formatNumber(result.count)} 条）`
      verifyTone.value = 'error'
      toast.push({ message: `哈希链在 seq=${result.broken_seq} 处断裂`, tone: 'error' })
    }
  } catch (error) {
    verifyText.value = '校验失败 · 请稍后重试'
    verifyTone.value = 'error'
    toast.error(error)
  } finally {
    verifying.value = false
  }
}

/** 导出被禁用时的说明。 */
function explainExport() {
  if (!data.value.can_export) {
    toast.push({ message: '仅超级管理员可导出案件文件', tone: 'warn' })
  }
}

watch(() => route.fullPath, load)

onMounted(() => {
  ui.setCrumbs([{ name: '审计日志', href: '/admin/audit' }])
  load()
})
</script>

<template>
  <div>
    <header class="admin-page-head">
      <div>
        <h1 class="admin-page-head__title">审计日志</h1>
        <p class="admin-page-head__sub">{{ subLine }}</p>
      </div>
      <div class="admin-page-head__actions">
        <form class="admin-search" @submit.prevent="submitSearch">
          <input
            v-model="keyword"
            class="input admin-search__input"
            type="search"
            placeholder="按用户、内容 ID 或政策码检索"
            aria-label="检索审计日志"
          />
        </form>
        <a
          v-if="data.can_export"
          class="btn btn--primary"
          :href="exportHref"
          download
        >
          导出案件文件
        </a>
        <button
          v-else
          type="button"
          class="btn btn--primary"
          disabled
          title="仅超级管理员可导出，当前角色为只读审计员"
          @click="explainExport"
        >
          导出案件文件
        </button>
      </div>
    </header>

    <form class="admin-filter-row admin-audit-filters" @submit.prevent="submitSearch">
      <select
        class="select admin-audit-select"
        aria-label="时间范围"
        :value="data.filters.range_key"
        @change="changeFilter('range', $event.target.value)"
      >
        <option v-for="item in data.options.time_ranges" :key="item.value" :value="item.value">
          {{ item.label }} ›
        </option>
      </select>

      <select
        class="select admin-audit-select"
        aria-label="队列"
        :value="data.filters.queue_key"
        @change="changeFilter('queue', $event.target.value)"
      >
        <option v-for="item in data.options.queue_groups" :key="item.value" :value="item.value">
          {{ item.label }} ›
        </option>
      </select>

      <select
        class="select admin-audit-select"
        aria-label="动作类型"
        :value="data.filters.action_key"
        @change="changeFilter('action', $event.target.value)"
      >
        <option value="all">全部动作类型 ›</option>
        <option v-for="item in data.options.actions" :key="item.value" :value="item.value">
          {{ item.value }} · {{ item.label }}
        </option>
      </select>

      <label class="admin-audit-toggle">
        <input
          type="checkbox"
          :checked="data.filters.include_system"
          @change="changeFilter('system', $event.target.checked)"
        />
        <span>含系统自动</span>
      </label>

      <button type="submit" class="btn btn--ghost btn--sm">应用筛选</button>
      <span class="admin-audit-count meta">
        当前 {{ data.total }} 条 · 链上共 {{ formatNumber(data.chain_total) }} 条
      </span>
    </form>

    <SkeletonBlock v-if="loading" :rows="8" />

    <template v-else>
      <section class="card admin-table-card">
        <table class="table admin-audit-table">
          <thead>
            <tr>
              <th class="admin-col-time">时间</th>
              <th class="admin-col-actor">执行者</th>
              <th class="admin-col-event">事件</th>
              <th class="admin-col-target">对象</th>
              <th class="admin-col-change">状态变更</th>
              <th class="admin-col-reason">理由码</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="row in data.rows" :key="row.seq">
              <tr
                class="admin-audit-row"
                tabindex="0"
                :aria-expanded="expanded.includes(row.seq) ? 'true' : 'false'"
                @click="toggleRow(row.seq)"
                @keyup.enter="toggleRow(row.seq)"
              >
                <td class="admin-col-time mono">{{ row.time_text }}</td>
                <td class="admin-col-actor">
                  <span
                    class="admin-audit-actor"
                    :class="{ 'admin-audit-actor--system': row.is_system }"
                  >
                    {{ row.actor_name }}
                  </span>
                  <span class="admin-audit-role meta">{{ row.actor_role_label }}</span>
                </td>
                <td class="admin-col-event">
                  <span class="admin-audit-action mono">{{ row.action }}</span>
                  <span class="admin-audit-action-label meta">{{ row.action_label }}</span>
                </td>
                <td class="admin-col-target mono truncate">{{ row.target_label }}</td>
                <td class="admin-col-change">
                  <span class="admin-audit-change">{{ row.status_before }}</span>
                  <span class="admin-audit-arrow" aria-hidden="true">→</span>
                  <span class="admin-audit-change admin-audit-change--after">
                    {{ row.status_after }}
                  </span>
                </td>
                <td class="admin-col-reason">
                  <span class="chip chip--code mono">{{ row.reason_code }}</span>
                </td>
              </tr>

              <tr v-if="expanded.includes(row.seq)" class="admin-audit-detail">
                <td colspan="6">
                  <div class="admin-audit-detail__grid">
                    <div>
                      <p class="admin-audit-detail__label meta">before</p>
                      <pre class="admin-audit-json mono">{{ row.before_json }}</pre>
                    </div>
                    <div>
                      <p class="admin-audit-detail__label meta">after</p>
                      <pre class="admin-audit-json mono">{{ row.after_json }}</pre>
                    </div>
                  </div>
                  <dl class="admin-audit-hashes mono">
                    <div><dt>seq</dt><dd>{{ row.seq }}</dd></div>
                    <div><dt>prev_hash</dt><dd>{{ row.prev_hash }}</dd></div>
                    <div><dt>hash</dt><dd>{{ row.hash }}</dd></div>
                  </dl>
                  <p class="meta">
                    {{ row.date_text }} {{ row.time_text }} · {{ row.actor_name }}（{{
                      row.actor_role_label
                    }}）· 对象类型 {{ row.target_type }} · 理由 {{ row.reason_code }}
                    {{ row.reason_label }}
                  </p>
                </td>
              </tr>
            </template>

            <tr v-if="!data.rows.length">
              <td colspan="6">
                <EmptyState
                  title="当前筛选条件下没有记录"
                  hint="把时间范围放宽到近 30 天，或清空关键词"
                  icon="lock"
                />
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <p class="admin-note meta">{{ data.sample_note }}</p>

      <section class="card admin-integrity">
        <div class="card__head">
          <h2 class="card__title">日志完整性</h2>
          <Badge :text="`哈希链 · ${formatNumber(data.chain_total)} 条`" tone="moss" />
        </div>
        <div class="card__body">
          <p class="admin-integrity__text">每条记录包含前序哈希，任何删改都会导致校验失败。</p>
          <p class="admin-integrity__text admin-integrity__text--muted">
            仅超级管理员可导出，导出行为本身同样记入本日志。
          </p>
          <dl class="admin-integrity__facts mono">
            <div><dt>最新序号</dt><dd>{{ data.tail_seq }}</dd></div>
            <div><dt>最新哈希</dt><dd class="truncate">{{ data.tail_hash_short }}…</dd></div>
            <div><dt>数据截至</dt><dd>{{ data.snapshot_at }}</dd></div>
          </dl>
          <div class="admin-integrity__actions">
            <button
              type="button"
              class="btn btn--ghost btn--sm"
              :disabled="!data.can_verify || verifying"
              @click="verifyChain"
            >
              校验全链
            </button>
            <span class="admin-integrity__result meta" :data-tone="verifyTone || null">
              {{ verifyText }}
            </span>
          </div>
        </div>
      </section>
    </template>

    <p v-if="!auth.canExport" class="meta">
      <Icon name="lock" :size="13" />
      当前角色不可导出 CSV（导出接口同样会 403）。
    </p>
  </div>
</template>
