<script setup>
/**
 * 前台外壳：`.sidebar`（240）+ `.topbar` + `.main` + 移动 `.tabbar`。
 *
 * 全部类名沿用 `macros.html` 的 `sidebar/topbar/mobile_tab` 宏，
 * 样式来自 `app.css`，本组件只负责组装与交互。
 */
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'

import AppLogo from '@/components/AppLogo.vue'
import Avatar from '@/components/Avatar.vue'
import Icon from '@/components/Icon.vue'
import NewSpaceModal from '@/components/NewSpaceModal.vue'
import PrefsModal from '@/components/PrefsModal.vue'
import ProfileModal from '@/components/ProfileModal.vue'
import ProgressBar from '@/components/ProgressBar.vue'
import SearchBox from '@/components/SearchBox.vue'
import DropdownMenu from '@/components/DropdownMenu.vue'
import { NAV_ITEMS } from '@/utils/brand'
import { useAuthStore } from '@/stores/auth'
import { useStorageStore } from '@/stores/storage'
import { useThemeStore } from '@/stores/theme'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const auth = useAuthStore()
const storage = useStorageStore()
const theme = useThemeStore()
const ui = useUiStore()

const activeNav = computed(() => route.meta.nav || 'space')
const mobileTabs = computed(() => NAV_ITEMS.slice(0, 4))

/** 面包屑：视图通过 `ui.setCrumbs()` 覆盖，缺省用当前路由标题。 */
const crumbs = computed(() => {
  if (ui.crumbs && ui.crumbs.length) return ui.crumbs
  const title = route.meta.title || auth.brand.app_name
  return [{ name: title, href: route.fullPath }]
})

/** 当前路由是不是某个共享空间详情页（`/spaces/:id`）。 */
const routeSpaceId = computed(() => {
  if (!route.path.startsWith('/spaces/')) return null
  const id = Number(route.params.id)
  return Number.isFinite(id) && id > 0 ? id : null
})

const quota = computed(() => {
  const spaceQuota =
    routeSpaceId.value !== null && storage.spaceId === routeSpaceId.value
      ? storage.spaceQuota
      : null
  return spaceQuota || auth.quota
})

/** 左栏标题：共享空间页显示空间名，其余页面显示"存储空间"。 */
const quotaLabel = computed(() =>
  quota.value === auth.quota ? '存储空间' : `${storage.spaceName || '共享空间'} 存储`,
)

/** 含回收站口径；老响应没有新字段时回落到旧字段。 */
const quotaText = computed(() => quota.value.occupied_text || quota.value.used_text)
const quotaPercent = computed(() =>
  Number(quota.value.occupied_percent ?? quota.value.percent ?? 0),
)
const quotaLevel = computed(() => quota.value.occupied_level || quota.value.level)

/** 账号菜单里的两个弹窗（个人资料 / 偏好设置）。 */
const profileOpen = ref(false)
const prefsOpen = ref(false)

/** 侧栏「新建共享空间」弹窗。 */
const spaceOpen = ref(false)

/**
 * 新建空间成功后整页跳转。
 * 用 `location.assign` 而不是 `router.push`：侧栏的空间列表来自 `auth.spaces`，
 * 只有重新 bootstrap 才会带上新空间，整页跳是最省事也最不会留下陈旧状态的做法。
 * @param {{space_id: number}} data 新建结果
 */
function onSpaceCreated(data) {
  window.location.assign(`/spaces/${data.space_id}`)
}

/**
 * 打开占位功能说明层。
 * @param {string} feature 功能名
 * @param {string} dep 依赖
 */
function placeholder(feature, dep) {
  ui.openPlaceholder(feature, dep)
}
</script>

<template>
  <!-- 单一根节点：App.vue 的 <Transition> 只能动画元素根，不能用 fragment -->
  <div class="app-shell-root">
    <a class="skip-link" href="#main">跳到主要内容</a>

  <div class="app-shell">
    <aside class="sidebar" aria-label="主导航">
      <router-link class="sidebar__brand" to="/space">
        <AppLogo class="sidebar__logo" />
        <span class="sidebar__brand-text">{{ auth.brand.app_name }}</span>
      </router-link>

      <DropdownMenu class="sidebar__switch-group">
        <template #trigger="{ toggle, open }">
          <button
            class="sidebar__switch"
            type="button"
            :aria-expanded="open ? 'true' : 'false'"
            aria-haspopup="true"
            @click="toggle"
          >
            <Avatar :name="auth.displayName" :color="auth.avatarColor" :size="32" />
            <span class="sidebar__switch-meta">
              <span class="sidebar__switch-title">{{ auth.displayName }}的私人空间</span>
              <span class="meta">切换 · 新建共享空间 ›</span>
            </span>
          </button>
        </template>
        <template #menu="{ open, close }">
          <div v-show="open" class="popover sidebar__switch-menu">
            <router-link
              v-for="space in auth.spaces"
              :key="space.id"
              class="popover__item"
              :to="`/spaces/${space.id}`"
              @click="close"
            >
              <Icon name="users" :size="16" />
              <span class="truncate">{{ space.name }}</span>
            </router-link>
            <button
              type="button"
              class="popover__item"
              @click="close(); spaceOpen = true"
            >
              <Icon name="plus" :size="16" />
              <span>新建共享空间</span>
            </button>
          </div>
        </template>
      </DropdownMenu>

      <nav class="sidebar__nav">
        <router-link
          v-for="item in NAV_ITEMS"
          :key="item.key"
          class="nav-item"
          :class="{ 'nav-item--active': item.key === activeNav }"
          :to="item.href"
          :aria-current="item.key === activeNav ? 'page' : null"
        >
          <Icon :name="item.icon" :size="18" />
          <span class="nav-item__text">{{ item.label }}</span>
        </router-link>
      </nav>

      <div class="sidebar__foot">
        <p class="meta">{{ quotaLabel }}</p>
        <p class="sidebar__quota">{{ quotaText }} / {{ quota.capacity_text }}</p>
        <ProgressBar :value="quotaPercent" :level="quotaLevel" :label="quotaLabel" />
        <button
          type="button"
          class="btn btn--quiet btn--sm sidebar__upgrade"
          @click="placeholder('升级容量', '支付与开票系统')"
        >
          管理 · 升级容量
        </button>
      </div>
    </aside>

    <div class="app-main">
      <header class="topbar">
        <nav class="topbar__crumbs" aria-label="面包屑">
          <template v-for="(crumb, index) in crumbs" :key="`${crumb.href}-${index}`">
            <span v-if="index === crumbs.length - 1" class="topbar__current" aria-current="page">
              {{ crumb.name }}
            </span>
            <template v-else>
              <router-link :to="crumb.href">{{ crumb.name }}</router-link>
              <span class="topbar__sep" aria-hidden="true">/</span>
            </template>
          </template>
        </nav>
        <div class="topbar__spacer"></div>

        <SearchBox />

        <button
          type="button"
          class="btn btn--quiet btn--icon"
          :aria-label="theme.nextLabel"
          :aria-pressed="theme.isDark ? 'true' : 'false'"
          @click="theme.toggle()"
        >
          <Icon :name="theme.iconName" :size="18" />
        </button>

        <DropdownMenu class="topbar__user">
          <template #trigger="{ toggle, open }">
            <button
              type="button"
              class="topbar__avatar"
              :aria-expanded="open ? 'true' : 'false'"
              aria-label="账号菜单"
              @click="toggle"
            >
              <Avatar :name="auth.displayName" :color="auth.avatarColor" :size="28" />
            </button>
          </template>
          <template #menu="{ open, close }">
            <div v-show="open" class="popover topbar__menu">
              <p class="popover__meta">{{ auth.displayName }} · {{ auth.user ? auth.user.email : '' }}</p>
              <button type="button" class="popover__item" @click="close(); profileOpen = true">
                <Icon name="users" :size="16" />个人资料
              </button>
              <button type="button" class="popover__item" @click="close(); prefsOpen = true">
                <Icon name="settings" :size="16" />偏好设置
              </button>
              <button type="button" class="popover__item" @click="close(); auth.logout()">
                <Icon name="logout" :size="16" />退出登录
              </button>
            </div>
          </template>
        </DropdownMenu>
      </header>

      <main class="main" id="main">
        <router-view />
      </main>
    </div>
  </div>

  <nav class="tabbar" aria-label="移动端主导航">
    <router-link
      v-for="item in mobileTabs"
      :key="item.key"
      class="tabbar__item"
      :class="{ 'tabbar__item--active': item.key === activeNav }"
      :to="item.href"
    >
      <Icon :name="item.icon" :size="20" />
      <span>{{ item.mob }}</span>
    </router-link>
  </nav>

  <ProfileModal :open="profileOpen" @close="profileOpen = false" />
  <PrefsModal :open="prefsOpen" @close="prefsOpen = false" />
  <NewSpaceModal
    :open="spaceOpen"
    @close="spaceOpen = false"
    @created="onSpaceCreated"
  />
  </div>
</template>

<style scoped>
/* 侧栏空间切换卡：设计稿是**两行**（标题一行、`切换 · 新建共享空间 ›` 一行）。
   `app.css` 里 `.sidebar__switch-meta` 只有 `min-width: 0`，两个 inline span 会挤在一行，
   这里补上纵向排布（只作用于本组件插槽内的元素，不改设计系统 CSS）。 */
.sidebar__switch-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  text-align: left;
}
</style>
