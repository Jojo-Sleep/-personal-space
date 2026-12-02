<script setup>
/**
 * G2 用户与配额。
 *
 * 表格里的 `pct` / `level` / `quota.summary` / `status_label` / `last_login_text`
 * 全部来自接口；`已满 · 已暂停上传` 的文案由后端 `adminsvc.PAUSE_TEXT` 下发（`pause_text`），
 * 前端不硬编码，避免和后端口径漂移。
 *
 * 行内「···」打开账号抽屉：详情来自 `/api/admin/users/{id}/detail`，
 * 四个写操作（改配额 / 禁用启用 / 踢下线 / 重置密码）都走既有接口，只读角色全部 disabled。
 *
 * 页头「新建用户」打开表单弹窗（`POST /api/admin/users`）：关闭演示种子
 * （`PS_SEED_DEMO_DATA=false`）的生产空库里，这是唯一的建号入口。
 * 校验以**后端为准**：重复用户名回 409、字段不合法回 422，
 * 这里只做一次"别让用户白等一趟网络"的粗筛，错误统一显示在弹窗内的 `.field__error`。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Avatar from '@/components/Avatar.vue'
import Badge from '@/components/Badge.vue'
import Chip from '@/components/Chip.vue'
import Icon from '@/components/Icon.vue'
import Modal from '@/components/Modal.vue'
import Pagination from '@/components/Pagination.vue'
import ProgressBar from '@/components/ProgressBar.vue'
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
  summary: {},
  chips: [],
  filter: 'all',
  q: '',
  page: 1,
  pages: 1,
  total: 0,
  quota_rules: [],
  pause_text: '已满 · 已暂停上传',
})

const keyword = ref('')
const filterKey = computed(() => (typeof route.query.filter === 'string' ? route.query.filter : 'all'))

const detail = ref({ open: false, userId: null, loading: false, user: null, error: '' })
const quotaInput = ref('')
const resetResult = ref('')

/** 新建用户弹窗：表单状态与错误提示（错误只显示在弹窗内，不弹 toast）。 */
const create = ref({ open: false, saving: false, error: '' })
/** 用户名字段级校验：失焦或提交后显示，输入时实时更新。 */
const usernameError = ref('')
const usernameTouched = ref(false)

/** 校验用户名，合法返回空串。 */
function validateUsername(value) {
  return USERNAME_PATTERN.test(String(value || '').trim()) ? '' : USERNAME_HINT
}

function onUsernameInput() {
  if (usernameTouched.value) usernameError.value = validateUsername(form.value.username)
}

function onUsernameBlur() {
  usernameTouched.value = true
  usernameError.value = validateUsername(form.value.username)
}

/** 新建用户表单初值：配额 20 GB 与 `User.quota_bytes` 的默认值一致。 */
function emptyForm() {
  return {
    username: '',
    password: '',
    quota_gb: 20,
  }
}

const form = ref(emptyForm())

/** 与后端 `adminsvc.USERNAME_PATTERN` 同一条规则：中文 / 字母 / 数字 / 下划线 / 点号。 */
const USERNAME_PATTERN = /^[A-Za-z0-9_.\u4e00-\u9fa5]{1,32}$/
const USERNAME_HINT = '用户名需为 1–32 位，可包含中文、字母、数字、下划线、点号（可任意组合）'
const PASSWORD_MIN_LENGTH = 8
const QUOTA_MIN_GB = 1
const QUOTA_MAX_GB = 1024

const subLine = computed(() => {
  const summary = data.value.summary || {}
  return `共 ${formatNumber(summary.total)} 个账号 · ${formatNumber(summary.disabled)} 个已禁用 · 默认配额 ${summary.default_quota_text || '—'}`
})

const noteLine = computed(() => {
  const summary = data.value.summary || {}
  return `演示数据：展示 ${summary.real_total ?? 0} / 统计口径 ${formatNumber(summary.total)}`
})

/** 拉取列表。 */
async function load() {
  loading.value = true
  try {
    const q = typeof route.query.q === 'string' ? route.query.q : ''
    keyword.value = q
    const page = route.query.page ? Number(route.query.page) : 1
    data.value = await adminApi.users({ filter: filterKey.value, q, page })
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 切换 chips。
 * @param {object} chip 芯片
 */
async function selectChip(chip) {
  const query = { filter: chip.key }
  if (route.query.q) query.q = route.query.q
  await router.replace({ name: 'admin-users', query })
}

/** 搜索（回车提交，走 replace）。 */
async function submitSearch() {
  const query = { filter: filterKey.value }
  const value = keyword.value.trim()
  if (value) query.q = value
  await router.replace({ name: 'admin-users', query })
}

/**
 * 翻页。
 * @param {number} page 目标页
 */
async function changePage(page) {
  const query = { ...route.query, page: String(page) }
  await router.replace({ name: 'admin-users', query })
}

/** 默认配额调整（占位）。 */
function adjustDefaultQuota() {
  ui.openPlaceholder('调整默认配额', '组织套餐与计费中心')
}

/** 打开「新建用户」弹窗（每次打开都重置表单与上次的错误）。 */
function openCreateUser() {
  if (!auth.canWrite) return
  form.value = emptyForm()
  usernameError.value = ''
  usernameTouched.value = false
  create.value = { open: true, saving: false, error: '' }
}

/** 关闭弹窗（保存中不允许关闭，避免请求回来时找不到落点）。 */
function closeCreateUser() {
  if (create.value.saving) return
  create.value = { open: false, saving: false, error: '' }
}

/**
 * 提交新建用户。
 *
 * 前端只做与后端同规则的粗筛（省一次网络往返），权威判定仍在
 * `POST /api/admin/users`：重复用户名/邮箱 409、字段不合法 422，
 * 拿到的 `error.message` 直接显示在弹窗内的红字里。
 */
async function submitCreateUser() {
  if (!auth.canWrite || create.value.saving) return
  const username = form.value.username.trim()
  const password = String(form.value.password || '')
  const quotaGb = Number(form.value.quota_gb)

  usernameTouched.value = true
  usernameError.value = validateUsername(username)
  if (usernameError.value) {
    create.value = { ...create.value, error: '' }
    return
  }

  let problem = ''
  if (password.length < PASSWORD_MIN_LENGTH) {
    problem = `密码至少 ${PASSWORD_MIN_LENGTH} 位`
  } else if (!Number.isFinite(quotaGb) || quotaGb < QUOTA_MIN_GB || quotaGb > QUOTA_MAX_GB) {
    problem = `配额需在 ${QUOTA_MIN_GB}–${QUOTA_MAX_GB} GB 之间`
  }
  if (problem) {
    create.value = { ...create.value, error: problem }
    return
  }

  create.value = { ...create.value, saving: true, error: '' }
  try {
    const result = await adminApi.createUser({
      username,
      password,
      quota_gb: quotaGb,
    })
    toast.success(`账号「${result.user.username}」已创建，初始配额 0 B / ${result.user.quota_gb} GB`)
    create.value = { open: false, saving: false, error: '' }
    await load()
  } catch (error) {
    if (error.code === 'USERNAME_TAKEN') {
      usernameError.value = error.message
      create.value = { ...create.value, saving: false, error: '' }
    } else {
      create.value = { ...create.value, saving: false, error: error.message || '创建失败，请稍后重试' }
    }
  }
}

/**
 * 打开账号抽屉。
 * @param {object} row 表格行
 */
async function openUser(row) {
  detail.value = { open: true, userId: row.id, loading: true, user: null, error: '' }
  quotaInput.value = String(row.quota.capacity ? Math.round(row.quota.capacity / 1024 ** 3) : 20)
  resetResult.value = ''
  try {
    const user = await adminApi.userDetail(row.id)
    detail.value = { ...detail.value, loading: false, user }
  } catch (error) {
    detail.value = { ...detail.value, loading: false, error: error.message }
    toast.error(error)
  }
}

/**
 * 保存配额。
 */
async function saveQuota() {
  if (!auth.canWrite || !detail.value.userId) return
  const value = Number(quotaInput.value)
  if (!Number.isFinite(value) || value <= 0) {
    toast.warn('请输入大于 0 的配额（GB）')
    return
  }
  try {
    await adminApi.updateUser(detail.value.userId, { quota_gb: value })
    toast.success('配额已更新')
    detail.value.open = false
    await load()
  } catch (error) {
    toast.error(error)
  }
}

/**
 * 启用 / 禁用账号。
 * @param {object} row 行数据
 */
async function toggleStatus(row) {
  if (!auth.canWrite) return
  const next = row.disabled ? 'active' : 'disabled'
  try {
    await adminApi.updateUser(row.id, { status: next })
    toast.success(next === 'active' ? '账号已启用' : '账号已禁用')
    detail.value.open = false
    await load()
  } catch (error) {
    toast.error(error)
  }
}

/** 踢下线。 */
async function kickUser() {
  if (!auth.canWrite || !detail.value.userId) return
  try {
    const result = await adminApi.kick(detail.value.userId)
    toast.success(`已撤销 ${result.revoked} 个会话`)
  } catch (error) {
    toast.error(error)
  }
}

/** 重置密码。 */
async function resetPassword() {
  if (!auth.canWrite || !detail.value.userId) return
  try {
    const result = await adminApi.resetPassword(detail.value.userId)
    resetResult.value = result.temp_password
    toast.success('密码已重置为 12345678')
  } catch (error) {
    toast.error(error)
  }
}

watch(() => route.fullPath, load)

onMounted(() => {
  ui.setCrumbs([{ name: '用户与配额', href: '/admin/users' }])
  load()
})
</script>

<template>
  <div>
    <header class="admin-page-head">
      <div>
        <h1 class="admin-page-head__title">用户与配额</h1>
        <p class="admin-page-head__sub">{{ subLine }}</p>
      </div>
      <div class="admin-page-head__actions">
        <form class="admin-search" @submit.prevent="submitSearch">
          <input
            v-model="keyword"
            class="input admin-search__input"
            type="search"
            placeholder="搜索用户名"
          />
        </form>
        <button
          type="button"
          class="btn btn--primary"
          :disabled="!auth.canWrite"
          :title="auth.canWrite ? '' : '只读角色不可新建用户'"
          @click="openCreateUser"
        >
          新建用户
        </button>
      </div>
    </header>

    <div class="admin-filter-row">
      <div class="admin-chips">
        <Chip
          v-for="chip in data.chips"
          :key="chip.key"
          :label="chip.label"
          :count="chip.count"
          :active="chip.key === filterKey"
          @click="selectChip(chip)"
        />
      </div>
      <button type="button" class="admin-filter-row__quota meta" @click="adjustDefaultQuota">
        默认配额 {{ data.summary.default_quota_text || '—' }} · 调整
      </button>
    </div>

    <p class="admin-note meta">{{ noteLine }}</p>

    <SkeletonBlock v-if="loading" :rows="6" />

    <template v-else>
      <section class="card admin-table-card">
        <table class="table admin-users-table">
          <thead>
            <tr>
              <th>用户</th>
              <th class="admin-col-quota">配额使用</th>
              <th class="admin-col-status">状态</th>
              <th class="admin-col-login">最后登录</th>
              <th class="admin-col-actions"></th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in data.rows"
              :key="row.id"
              class="admin-user-row"
              :class="{
                'admin-user-row--disabled': row.disabled,
                'is-muted': row.disabled,
              }"
            >
              <td>
                <span class="member-cell">
                  <Avatar :name="row.username" :color="row.avatar_color" :size="28" />
                  <span class="member-cell__text">
                    <span class="member-cell__name">{{ row.username }}</span>
                  </span>
                </span>
              </td>
              <td class="admin-col-quota">
                <ProgressBar :value="row.pct" :level="row.level" :label="`${row.username} 配额`" />
                <span class="admin-quota-text mono" :class="{ 'admin-quota-text--warn': row.pct >= 90 }">
                  {{ row.quota.summary }}
                </span>
              </td>
              <td class="admin-col-status">
                <Badge v-if="row.disabled" text="已禁用" tone="muted" />
                <span v-else-if="row.paused" class="admin-status--warn">{{ data.pause_text }}</span>
                <span v-else class="admin-status">正常</span>
              </td>
              <td class="admin-col-login mono">{{ row.last_login_text }}</td>
              <td class="admin-col-actions">
                <button
                  type="button"
                  class="btn btn--quiet btn--icon btn--sm"
                  :aria-label="`${row.username} 更多操作`"
                  @click="openUser(row)"
                >
                  <Icon name="more" :size="16" />
                </button>
              </td>
            </tr>
            <tr v-if="!data.rows.length">
              <td colspan="5">
                <p class="meta">没有匹配该条件的用户</p>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <Pagination
        :page="data.page"
        :pages="data.pages"
        :total="data.total"
        admin
        @change="changePage"
      />

      <section class="card admin-rules">
        <div class="card__head">
          <h2 class="card__title">配额计算规则</h2>
        </div>
        <div class="card__body">
          <ol class="admin-rules__list">
            <li v-for="(rule, index) in data.quota_rules" :key="index">{{ rule }}</li>
          </ol>
        </div>
      </section>
    </template>

    <Modal
      :open="create.open"
      title="新建用户"
      ok-label="创建"
      :ok-disabled="create.saving"
      @close="closeCreateUser"
      @ok="submitCreateUser"
    >
      <label class="field">
        <span class="field__label">用户名</span>
        <span class="field__row">
          <input
            v-model="form.username"
            class="field__input"
            :class="{ 'field__input--invalid': usernameError }"
            type="text"
            maxlength="32"
            autocomplete="off"
            placeholder="1–32 位，中文/字母/数字/下划线/点号可组合"
            @input="onUsernameInput"
            @blur="onUsernameBlur"
          />
        </span>
        <span v-if="usernameError" class="field__error" role="alert">{{ usernameError }}</span>
        <span v-else class="field__hint">用于登录，全站唯一；创建后用户可自行修改</span>
      </label>

      <label class="field">
        <span class="field__label">初始密码</span>
        <span class="field__row">
          <input
            v-model="form.password"
            class="field__input"
            type="password"
            maxlength="128"
            autocomplete="new-password"
            placeholder="至少 8 位"
          />
        </span>
        <span class="field__hint">请线下转告使用者，登录后可自行修改</span>
      </label>

      <label class="field">
        <span class="field__label">配额（GB）</span>
        <span class="field__row">
          <input
            v-model.number="form.quota_gb"
            class="field__input"
            type="number"
            min="1"
            max="1024"
            step="1"
          />
        </span>
        <span class="field__hint">1–1024 GB，新账号初始用量 0 B</span>
      </label>

      <p v-if="create.error" class="field__error" role="alert">{{ create.error }}</p>
    </Modal>

    <Modal
      :open="detail.open"
      :title="detail.user ? detail.user.username : '账号详情'"
      ok-label=""
      @close="detail.open = false"
    >
      <p v-if="detail.loading" class="meta">加载中…</p>
      <template v-else-if="detail.user">
        <p class="meta">{{ detail.user.username }} · {{ detail.user.status_label }}</p>
        <p class="meta">配额：{{ detail.user.quota_text }}</p>

        <div class="field">
          <span class="field__label">调整配额（GB）</span>
          <span class="field__row">
            <input v-model="quotaInput" class="field__input" type="number" min="1" step="1" />
          </span>
        </div>

        <p v-if="resetResult" class="inline-alert">
          重置后的密码：<span class="mono">{{ resetResult }}</span>
        </p>

        <div v-if="detail.user.logins && detail.user.logins.length">
          <p class="meta">最近登录</p>
          <ul>
            <li
              v-for="(login, index) in detail.user.logins"
              :key="index"
              class="meta mono"
            >
              {{ login.time }} · {{ login.account }} · {{ login.success ? '成功' : '失败' }}
            </li>
          </ul>
        </div>

        <p v-if="!auth.canWrite" class="inline-alert admin-readonly">只读角色不可执行写操作</p>

        <div class="admin-decision-actions">
          <button type="button" class="btn btn--primary" :disabled="!auth.canWrite" @click="saveQuota">
            保存配额
          </button>
          <button
            type="button"
            class="btn btn--ghost"
            :disabled="!auth.canWrite"
            @click="toggleStatus(detail.user)"
          >
            {{ detail.user.status_label === '已禁用' ? '启用账号' : '禁用账号' }}
          </button>
          <button type="button" class="btn btn--ghost" :disabled="!auth.canWrite" @click="kickUser">
            踢下线
          </button>
          <button
            type="button"
            class="btn btn--ghost"
            :disabled="!auth.canWrite"
            @click="resetPassword"
          >
            重置密码
          </button>
        </div>
      </template>
      <p v-else class="meta">{{ detail.error || '账号不存在' }}</p>
    </Modal>
  </div>
</template>

<style scoped>
.field__input--invalid {
  border-color: #c0392b;
  box-shadow: 0 0 0 1px rgba(192, 57, 43, 0.25);
}
</style>
