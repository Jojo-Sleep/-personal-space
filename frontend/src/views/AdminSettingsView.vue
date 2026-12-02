<script setup>
/**
 * 系统设置 · 存储管理（仅超级管理员）。
 *
 * 口径：
 * - 「磁盘」来自服务器真实磁盘（`shutil.disk_usage`），不是配额相加；
 * - 「已分配」= 所有用户配额 + 所有空间配额之和；
 * - 「实际占用」含回收站（与左栏、空间卡片一致）。
 *
 * 用户配额也能在这里改；共享空间以前只能在创建时定配额，这里补上调整入口。
 */
import { computed, onMounted, ref } from 'vue'

import Badge from '@/components/Badge.vue'
import EmptyState from '@/components/EmptyState.vue'
import ProgressBar from '@/components/ProgressBar.vue'
import * as adminApi from '@/api/admin'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const canSettings = computed(() => auth.canSettings)
const roleLabel = computed(() => (auth.admin ? auth.admin.role_label : '—'))

const loading = ref(true)
const data = ref(null)
/** 正在保存的行：`user-3` / `space-2`。 */
const savingId = ref('')
const userDrafts = ref({})
const spaceDrafts = ref({})

const diskLevel = computed(() => {
  const percent = data.value ? Number(data.value.disk.percent) : 0
  if (percent >= 100) return 'full'
  if (percent >= 90) return 'warn'
  return 'ok'
})

/** 把字节数换算成 GB 输入框的初值。 */
function toGb(bytes) {
  return Math.round(Number(bytes || 0) / 1024 ** 3)
}

/** 校验并返回 1–1024 的整数配额（GB）。 */
function quotaGb(value, row) {
  const gb = Number(value)
  if (!Number.isFinite(gb) || gb < 1 || gb > 1024) {
    toast.warn(`「${row.name}」的配额需为 1–1024 GB`)
    return null
  }
  return Math.round(gb)
}

/** 拉取磁盘与细分占用。 */
async function load() {
  loading.value = true
  try {
    data.value = await adminApi.storageOverview()
    userDrafts.value = Object.fromEntries(
      data.value.users.map((row) => [row.id, toGb(row.quota.capacity)]),
    )
    spaceDrafts.value = Object.fromEntries(
      data.value.spaces.map((row) => [row.id, toGb(row.quota.capacity)]),
    )
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 保存共享空间配额。
 * @param {object} row 存储行
 */
async function saveSpace(row) {
  const gb = quotaGb(spaceDrafts.value[row.id], row)
  if (gb === null) return
  savingId.value = `space-${row.id}`
  try {
    await adminApi.setSpaceQuota(row.id, gb)
    toast.success(`「${row.name}」配额已更新为 ${gb} GB`)
    await load()
  } catch (error) {
    toast.error(error)
  } finally {
    savingId.value = ''
  }
}

/**
 * 保存用户配额。
 * @param {object} row 存储行
 */
async function saveUser(row) {
  const gb = quotaGb(userDrafts.value[row.id], row)
  if (gb === null) return
  savingId.value = `user-${row.id}`
  try {
    await adminApi.updateUser(row.id, { quota_gb: gb })
    toast.success(`「${row.name}」配额已更新为 ${gb} GB`)
    await load()
  } catch (error) {
    toast.error(error)
  } finally {
    savingId.value = ''
  }
}

onMounted(() => {
  ui.setCrumbs([{ name: '系统设置', href: '/admin/settings' }])
  if (canSettings.value) load()
})
</script>

<template>
  <div>
    <section v-if="!canSettings" class="card">
      <div class="card__head">
        <h1 class="admin-page-head__title">系统设置</h1>
        <Badge text="无权限" tone="muted" />
      </div>
      <div class="card__body">
        <EmptyState
          title="当前角色不可访问系统设置"
          :hint="`系统设置仅对超级管理员开放，你当前是「${roleLabel}」。如需修改请联系超级管理员。`"
          icon="lock"
          action-label="回到运营总览"
          action-to="/admin"
        />
      </div>
    </section>

    <template v-else>
      <header class="admin-page-head">
        <div>
          <h1 class="admin-page-head__title">系统设置</h1>
          <p class="admin-page-head__sub">存储管理 · 磁盘容量与配额分配</p>
        </div>
        <div class="admin-page-head__actions">
          <Badge text="仅超级管理员" tone="muted" />
        </div>
      </header>

      <section v-if="loading" class="card">
        <div class="card__body"><p class="meta">正在读取磁盘与配额…</p></div>
      </section>

      <template v-else-if="data">
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">磁盘容量</h2>
            <Badge text="真实磁盘" tone="muted" />
          </div>
          <div class="card__body storage-summary">
            <p class="sidebar__quota">{{ data.disk.used_text }} / {{ data.disk.total_text }}</p>
            <ProgressBar :value="data.disk.percent" :level="diskLevel" label="磁盘占用" />
            <p class="meta">
              可用 {{ data.disk.free_text }} · 已分配 {{ data.summary.allocated_text }} ·
              实际占用 {{ data.summary.occupied_text }}（回收站 {{ data.summary.trash_text }}）
            </p>
            <p class="meta">
              已分配是各用户/空间配额之和，可以大于磁盘；磁盘写满前请先上调磁盘或下调配额。
            </p>
          </div>
        </section>

        <section class="card">
          <div class="card__head">
            <h2 class="card__title">共享空间配额</h2>
            <Badge :text="`${data.spaces.length} 个`" tone="muted" />
          </div>
          <div class="card__body">
            <p v-if="!data.spaces.length" class="meta">还没有共享空间。</p>
            <div v-for="row in data.spaces" :key="row.id" class="storage-row">
              <div class="storage-row__main">
                <p class="storage-row__name">
                  {{ row.name }} <span class="meta">· {{ row.note }}</span>
                </p>
                <p class="meta">
                  {{ row.quota.occupied_text }} / {{ row.quota.capacity_text }}
                </p>
                <ProgressBar
                  :value="row.quota.occupied_percent"
                  :level="row.quota.occupied_level"
                  :label="`${row.name} 配额`"
                />
              </div>
              <div class="storage-row__edit">
                <input
                  v-model.number="spaceDrafts[row.id]"
                  class="input storage-row__input"
                  type="number"
                  min="1"
                  max="1024"
                  step="1"
                  :disabled="savingId === `space-${row.id}`"
                />
                <span class="meta">GB</span>
                <button
                  type="button"
                  class="btn btn--ghost btn--sm"
                  :disabled="savingId === `space-${row.id}`"
                  @click="saveSpace(row)"
                >
                  {{ savingId === `space-${row.id}` ? '保存中…' : '保存' }}
                </button>
              </div>
            </div>
          </div>
        </section>

        <section class="card">
          <div class="card__head">
            <h2 class="card__title">用户配额</h2>
            <Badge :text="`${data.users.length} 个`" tone="muted" />
          </div>
          <div class="card__body">
            <div v-for="row in data.users" :key="row.id" class="storage-row">
              <div class="storage-row__main">
                <p class="storage-row__name">
                  {{ row.name }}
                  <span v-if="row.note" class="meta">· {{ row.note }}</span>
                </p>
                <p class="meta">
                  {{ row.quota.occupied_text }} / {{ row.quota.capacity_text }}
                </p>
                <ProgressBar
                  :value="row.quota.occupied_percent"
                  :level="row.quota.occupied_level"
                  :label="`${row.name} 配额`"
                />
              </div>
              <div class="storage-row__edit">
                <input
                  v-model.number="userDrafts[row.id]"
                  class="input storage-row__input"
                  type="number"
                  min="1"
                  max="1024"
                  step="1"
                  :disabled="savingId === `user-${row.id}`"
                />
                <span class="meta">GB</span>
                <button
                  type="button"
                  class="btn btn--ghost btn--sm"
                  :disabled="savingId === `user-${row.id}`"
                  @click="saveUser(row)"
                >
                  {{ savingId === `user-${row.id}` ? '保存中…' : '保存' }}
                </button>
              </div>
            </div>
          </div>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.storage-summary {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.storage-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-3) 0;
  border-top: 1px solid var(--color-border);
}

.storage-row:first-of-type {
  border-top: 0;
  padding-top: 0;
}

.storage-row__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}

.storage-row__name {
  font-weight: 600;
}

.storage-row__edit {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex: none;
}

.storage-row__input {
  width: 88px;
  text-align: right;
}

@media (max-width: 640px) {
  .storage-row {
    align-items: stretch;
    flex-direction: column;
  }
}
</style>
