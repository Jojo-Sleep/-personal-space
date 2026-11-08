<script setup>
/**
 * G1 运营总览。
 *
 * 全部数字（含 `delta` / `sla_rate` / 柱高 / 队列剩余时长）都由 `GET /api/admin/stats`
 * 下发，前端只做布局与 `%` 宽度赋值 —— 演示快照是固定锚点，前端不能自己算。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import Badge from '@/components/Badge.vue'
import Modal from '@/components/Modal.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as adminApi from '@/api/admin'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const loading = ref(true)
const windowKey = ref('7d')
const data = ref({
  kpis: [],
  health: {},
  queues: [],
  risks: [],
  captured_at: '',
  period: '近 7 天',
})

const riskModal = ref({ open: false, risk: null })

const subLine = computed(
  () => `数据截至 ${data.value.captured_at || '—'} · 每 5 分钟自动刷新`,
)

/** 拉取 KPI 快照。 */
async function load() {
  loading.value = true
  try {
    data.value = await adminApi.stats(windowKey.value)
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 切换统计区间（演示快照不随时间窗变化，仅重取一次）。
 * @param {Event} event change 事件
 */
async function changeWindow(event) {
  windowKey.value = event.target.value
  await load()
}

/** 导出报表（占位：演示环境没有报表中心）。 */
function exportReport() {
  if (!auth.canExport) return
  ui.openPlaceholder('导出报表', '报表中心与 BI 导出服务')
}

/**
 * 打开风险事件详情。
 * @param {object} risk 风险行
 */
function openRisk(risk) {
  riskModal.value = { open: true, risk }
}

/**
 * 进入某个队列的审核台。
 * @param {object} row 队列行
 */
async function enterQueue(row) {
  await router.replace({ name: 'admin-review', query: { queue: row.key } })
}

onMounted(() => {
  ui.setCrumbs([{ name: '运营总览', href: '/admin' }])
  load()
})
</script>

<template>
  <div>
    <header class="admin-page-head">
      <div>
        <h1 class="admin-page-head__title">运营总览</h1>
        <p class="admin-page-head__sub">{{ subLine }}</p>
      </div>
      <div class="admin-page-head__actions">
        <select class="select admin-period" :value="windowKey" aria-label="统计区间" @change="changeWindow">
          <option value="7d">{{ data.period }} ›</option>
          <option value="30d">近 30 天</option>
        </select>
        <button
          v-if="auth.canExport"
          type="button"
          class="btn btn--primary"
          @click="exportReport"
        >
          导出报表
        </button>
        <button
          v-else
          type="button"
          class="btn btn--primary"
          disabled
          title="仅超级管理员可导出"
        >
          导出报表
        </button>
      </div>
    </header>

    <SkeletonBlock v-if="loading" :rows="6" />

    <template v-else>
      <section class="admin-kpi-grid" aria-label="核心指标">
        <article
          v-for="kpi in data.kpis"
          :key="kpi.key"
          class="card admin-kpi"
          :class="{ 'admin-kpi--warn': kpi.tone === 'warn' }"
        >
          <p class="admin-kpi__label">{{ kpi.label }}</p>
          <p class="admin-kpi__value">
            {{ kpi.value }}<span v-if="kpi.sub" class="admin-kpi__sub"> · {{ kpi.sub }}</span>
          </p>
          <p class="admin-kpi__delta" :class="{ 'admin-kpi__delta--warn': kpi.tone === 'warn' }">
            {{ kpi.delta }}
          </p>
        </article>
      </section>

      <div class="admin-grid-2">
        <section class="card" aria-labelledby="health-title">
          <div class="card__head">
            <h2 id="health-title" class="card__title">审核队列健康度</h2>
            <span class="badge badge--moss admin-health__sla">
              SLA 合规 {{ data.health.sla_rate }}
            </span>
          </div>
          <div class="card__body">
            <div class="admin-health">
              <div class="admin-health__item">
                <p class="admin-health__value mono">{{ data.health.depth }}</p>
                <p class="admin-health__label">当前队列深度</p>
              </div>
              <div class="admin-health__item">
                <p class="admin-health__value mono">{{ data.health.avg_minutes }} 分钟</p>
                <p class="admin-health__label">平均首次审核时长</p>
              </div>
              <div class="admin-health__item admin-health__item--warn">
                <p class="admin-health__value mono">{{ data.health.sla_risk }} 条</p>
                <p class="admin-health__label">2 小时内将超时</p>
              </div>
            </div>

            <div class="barchart admin-chart" role="img" aria-label="近 7 天处理量">
              <div v-for="bar in data.health.chart || []" :key="bar.label" class="barchart__col">
                <div
                  class="barchart__bar"
                  :class="{ 'barchart__bar--today': bar.today }"
                  :style="{ height: `${bar.height}%` }"
                  :title="`${bar.value} 条`"
                ></div>
                <span class="barchart__label">{{ bar.label }}</span>
              </div>
            </div>
            <p class="admin-chart__legend meta">
              今日已处理 {{ data.health.processed_today }} 条 · 深色柱为今日
            </p>
          </div>
        </section>

        <section class="card" aria-labelledby="risk-title">
          <div class="card__head">
            <h2 id="risk-title" class="card__title">近期风险事件</h2>
          </div>
          <div class="card__body">
            <ul class="admin-risk-list">
              <li
                v-for="(risk, index) in data.risks"
                :key="`${risk.title}-${index}`"
                class="admin-risk"
                @click="openRisk(risk)"
              >
                <div class="admin-risk__head">
                  <span class="admin-risk__title truncate">{{ risk.title }}</span>
                  <span
                    class="badge"
                    :class="risk.level === 'low' ? 'badge--muted' : 'badge--ochre'"
                  >
                    {{ risk.level_label }}
                  </span>
                </div>
                <p class="admin-risk__detail">{{ risk.detail }}</p>
                <p class="admin-risk__meta mono">
                  <span>{{ risk.time }}</span>
                  <span aria-hidden="true">·</span>
                  <span>{{ risk.actor_text }}</span>
                </p>
              </li>
            </ul>
          </div>
        </section>
      </div>

      <section class="card admin-queues" aria-labelledby="queues-title">
        <div class="card__head">
          <h2 id="queues-title" class="card__title">各队列待处理</h2>
          <router-link class="btn btn--primary btn--sm admin-queues__cta" to="/admin/review">
            进入审核台
          </router-link>
        </div>
        <div class="card__body">
          <div
            v-for="row in data.queues"
            :key="row.key"
            class="queue-row"
            role="button"
            tabindex="0"
            @click="enterQueue(row)"
            @keyup.enter="enterQueue(row)"
          >
            <span class="queue-row__name">{{ row.name }}</span>
            <span class="queue-row__count mono">{{ row.count }} 条</span>
            <span class="queue-row__bar">
              <span class="queue-row__fill" :style="{ width: `${row.width}%` }"></span>
            </span>
            <span class="queue-row__time" :class="{ 'queue-row__time--urgent': row.urgent }">
              剩余 {{ row.sla }}
            </span>
          </div>
        </div>
      </section>
    </template>

    <Modal
      :open="riskModal.open"
      :title="riskModal.risk ? riskModal.risk.title : ''"
      ok-label="知道了"
      cancel-label="关闭"
      @close="riskModal.open = false"
      @ok="riskModal.open = false"
    >
      <template v-if="riskModal.risk">
        <p><Badge :text="riskModal.risk.level_label" tone="ochre" /> · {{ riskModal.risk.time }}</p>
        <p>{{ riskModal.risk.detail }}</p>
        <p class="meta">处置建议：{{ riskModal.risk.suggestion }}</p>
        <p class="meta">来源：{{ riskModal.risk.actor_text }}</p>
      </template>
    </Modal>
  </div>
</template>
