<script setup>
/**
 * 系统设置 / 共享策略（占位页 + 只读配置）。
 *
 * 后端**没有** settings 接口（配置项是演示常量），所以这里不伪造写操作：
 * - 只读配置 4 项来自 `GET /api/admin/stats` 之外的产品常量，按 SSR 版原样展示；
 * - 权限判定用 `auth.canSettings`（= `settings:view`，仅超级管理员）：
 *   非超管直接进 URL 时渲染「无权限」面板而不是白屏（服务端同样没有该能力）。
 */
import { computed, onMounted } from 'vue'

import Badge from '@/components/Badge.vue'
import EmptyState from '@/components/EmptyState.vue'
import Icon from '@/components/Icon.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()

const canSettings = computed(() => auth.canSettings)
const roleLabel = computed(() => (auth.admin ? auth.admin.role_label : '—'))

onMounted(() => {
  ui.setCrumbs([{ name: '系统设置', href: '/admin/settings' }])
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
          <p class="admin-page-head__sub">共享策略与系统参数 · 仅超级管理员可见</p>
        </div>
        <div class="admin-page-head__actions">
          <Badge text="演示数据" tone="muted" />
        </div>
      </header>

      <section class="card settings-panel">
        <div class="card__head">
          <h2 class="card__title">共享策略与系统设置</h2>
          <Badge text="仅超级管理员可见" tone="muted" />
        </div>
        <div class="card__body">
          <p class="settings-panel__text">
            演示版说明：共享策略与系统设置 需接入 组织策略中心与审计存储，当前展示为占位逻辑。
          </p>
          <dl class="settings-panel__list">
            <div><dt>默认配额</dt><dd class="mono">20 GB</dd></div>
            <div><dt>单文件上限</dt><dd class="mono">20 MB</dd></div>
            <div><dt>回收站保留</dt><dd class="mono">30 天</dd></div>
            <div><dt>审计日志保留</dt><dd class="mono">队列 90 天 · 涉举报 180 天</dd></div>
          </dl>
          <p class="meta">
            <Icon name="lock" :size="13" />
            以上为只读展示；真正的策略下发需要接入组织策略中心（当前无写入接口）。
          </p>
        </div>
      </section>
    </template>
  </div>
</template>
