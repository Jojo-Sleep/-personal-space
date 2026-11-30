<script setup>
/**
 * 后台外壳：`.admin-shell` 根 + `.admin-sidebar`（运营 / 配置两组）+ `.admin-main`。
 *
 * ⚠️ 根元素必须带 `admin-shell` 类：`admin.css` 的 1,354 行**全部**作用域在
 * `.admin-shell` 下，少这个类整个后台会失去样式（设计文档 §3 关键说明）。
 */
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import AppLogo from '@/components/AppLogo.vue'
import Avatar from '@/components/Avatar.vue'
import Icon from '@/components/Icon.vue'
import { ADMIN_NAV_GROUPS } from '@/utils/brand'
import { useAuthStore } from '@/stores/auth'
import { useThemeStore } from '@/stores/theme'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const auth = useAuthStore()
const theme = useThemeStore()
const ui = useUiStore()

const activeNav = computed(() => route.meta.nav || 'dashboard')

/** 只显示当前身份有权限的导航项（UI 隐藏 + 接口 403 双保险）。 */
const groups = computed(() =>
  ADMIN_NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => !item.cap || auth.caps.includes(item.cap)),
  })).filter((group) => group.items.length > 0),
)

const crumbs = computed(() => {
  if (ui.crumbs && ui.crumbs.length) return ui.crumbs
  return [{ name: route.meta.title || '管理后台', href: route.fullPath }]
})

const pendingReview = computed(() => (auth.admin ? auth.admin.nav_review_count : 0))
const pendingMail = computed(() => (auth.admin ? auth.admin.pending_mail : 0))
</script>

<template>
  <div class="admin-shell">
    <aside class="admin-sidebar" aria-label="后台导航">
      <router-link class="admin-sidebar__brand" to="/admin">
        <AppLogo class="admin-sidebar__logo" />
        <span class="admin-sidebar__brand-text">{{ auth.brand.app_name_admin }}</span>
      </router-link>

      <nav
        v-for="group in groups"
        :key="group.key"
        class="admin-sidebar__group"
        :aria-label="group.label"
      >
        <p class="admin-sidebar__group-title">{{ group.label }}</p>
        <router-link
          v-for="item in group.items"
          :key="item.key"
          class="admin-nav-item"
          :class="{ 'admin-nav-item--active': item.key === activeNav }"
          :to="item.href"
          :aria-current="item.key === activeNav ? 'page' : null"
        >
          <Icon :name="item.icon" :size="16" />
          <span class="admin-nav-item__text">{{ item.label }}</span>
          <span v-if="item.key === 'review' && pendingReview" class="admin-nav-item__count">
            {{ pendingReview }}
          </span>
        </router-link>
      </nav>

      <div class="admin-sidebar__foot">
        <Avatar :name="auth.displayName" :color="auth.avatarColor" :size="28" />
        <span class="admin-sidebar__role">{{ auth.admin ? auth.admin.role_label : '' }}</span>
        <button type="button" class="admin-sidebar__logout-btn" @click="auth.logout()">
          <Icon name="logout" :size="14" />退出
        </button>
      </div>
    </aside>

    <div class="admin-main">
      <header class="admin-topbar">
        <nav class="admin-crumbs" aria-label="面包屑">
          <template v-for="(crumb, index) in crumbs" :key="`${crumb.href}-${index}`">
            <span v-if="index === crumbs.length - 1" class="admin-crumbs__current" aria-current="page">
              {{ crumb.name }}
            </span>
            <template v-else>
              <router-link :to="crumb.href">{{ crumb.name }}</router-link>
              <span class="admin-crumbs__sep" aria-hidden="true">/</span>
            </template>
          </template>
        </nav>
        <div class="admin-topbar__spacer"></div>
        <span class="admin-topbar__demo meta">
          {{ auth.brand.demo_badge }} · {{ auth.brand.demo_anchor }}
        </span>
        <button
          type="button"
          class="btn btn--quiet btn--icon"
          :aria-label="theme.nextLabel"
          @click="theme.toggle()"
        >
          <Icon :name="theme.iconName" :size="18" />
        </button>
      </header>

      <main class="admin-content" id="main">
        <router-view />
      </main>

      <footer class="admin-foot">
        <span>{{ auth.brand.app_name_admin }}</span>
        <span aria-hidden="true">·</span>
        <span class="meta">{{ auth.brand.icp_text }}</span>
        <span class="admin-foot__spacer"></span>
        <span v-if="pendingMail" class="meta">待发通知 {{ pendingMail }} 条</span>
        <span class="meta">v{{ auth.brand.version }}</span>
      </footer>
    </div>
  </div>
</template>
