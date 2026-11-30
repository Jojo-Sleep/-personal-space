/**
 * 路由表（16 条路径 + 1 条 catch-all）。
 *
 * `createWebHistory('/')` 固定 `'/'`：前端独立部署在站点根下，产物与路由同源同前缀。
 */

import { createRouter, createWebHistory } from 'vue-router'

import AppShell from '@/layouts/AppShell.vue'
import AdminShell from '@/layouts/AdminShell.vue'
import PublicLayout from '@/layouts/PublicLayout.vue'
import BlankLayout from '@/layouts/BlankLayout.vue'

import LoginView from '@/views/LoginView.vue'
import SpaceView from '@/views/SpaceView.vue'
import DriveView from '@/views/DriveView.vue'
import NotesView from '@/views/NotesView.vue'
import SpacesView from '@/views/SpacesView.vue'
import SpaceDetailView from '@/views/SpaceDetailView.vue'
import ShareView from '@/views/ShareView.vue'
import JoinView from '@/views/JoinView.vue'
import AdminDashboardView from '@/views/AdminDashboardView.vue'
import AdminUsersView from '@/views/AdminUsersView.vue'
import AdminReviewView from '@/views/AdminReviewView.vue'
import AdminReviewItemView from '@/views/AdminReviewItemView.vue'
import AdminAuditView from '@/views/AdminAuditView.vue'
import AdminSettingsView from '@/views/AdminSettingsView.vue'
import TokensView from '@/views/TokensView.vue'
import NotFoundView from '@/views/NotFoundView.vue'

import { setupGuards } from './guards'

const routes = [
  // 0 · 根路径：由守卫按身份分流（管理员 → /admin，其余 → /space，未登录 → /login）
  { path: '/', name: 'root', component: BlankLayout },

  // 1 · 登录（桌面 L1 / 移动 L2 共用同一视图，差异全在 CSS）
  {
    path: '/login',
    name: 'login',
    component: LoginView,
    meta: { public: true, title: '登录' },
  },

  // 2–7 · 前台外壳
  {
    path: '/',
    component: AppShell,
    children: [
      {
        path: 'space',
        name: 'space',
        component: SpaceView,
        meta: { requiresAuth: true, nav: 'space', title: '我的空间' },
      },
      {
        path: 'drive',
        name: 'drive',
        component: DriveView,
        meta: { requiresAuth: true, nav: 'drive', title: '云空间' },
      },
      {
        path: 'drive/trash',
        name: 'drive-trash',
        component: DriveView,
        props: { mode: 'trash' },
        meta: { requiresAuth: true, nav: 'trash', title: '回收站' },
      },
      {
        path: 'notes',
        name: 'notes',
        component: NotesView,
        meta: { requiresAuth: true, nav: 'notes', title: '备忘录' },
      },
      {
        path: 'spaces',
        name: 'spaces',
        component: SpacesView,
        meta: { requiresAuth: true, nav: 'spaces', title: '共享空间' },
      },
      {
        path: 'spaces/:id(\\d+)',
        name: 'space-detail',
        component: SpaceDetailView,
        // 详情页用 props 拿 id（组件内不再直接读 route.params）
        props: true,
        meta: { requiresAuth: true, nav: 'spaces', title: '共享空间' },
      },
    ],
  },

  // 8 · 公开分享页（独立 layout：无侧栏、无顶栏）
  {
    path: '/s/:code',
    component: PublicLayout,
    children: [
      {
        path: '',
        name: 'share',
        component: ShareView,
        meta: { public: true, bare: true, title: '分享链接' },
      },
    ],
  },

  // 8b · 邀请加入（免登录可见；点加入时才要求登录）
  {
    path: '/join/:code',
    component: PublicLayout,
    children: [
      {
        path: '',
        name: 'join',
        component: JoinView,
        meta: { public: true, bare: true, title: '邀请加入' },
      },
    ],
  },

  // 9–14 · 后台外壳（admin.css 全部作用域在 .admin-shell 下）
  {
    path: '/admin',
    component: AdminShell,
    children: [
      {
        path: '',
        name: 'admin',
        component: AdminDashboardView,
        meta: { requiresAuth: true, requiresAdmin: true, cap: 'admin:view', nav: 'dashboard', title: '运营总览' },
      },
      {
        path: 'users',
        name: 'admin-users',
        component: AdminUsersView,
        meta: { requiresAuth: true, requiresAdmin: true, cap: 'users:view', nav: 'users', title: '用户与配额' },
      },
      {
        path: 'review',
        name: 'admin-review',
        component: AdminReviewView,
        meta: { requiresAuth: true, requiresAdmin: true, cap: 'review:view', nav: 'review', title: '内容审核' },
      },
      {
        path: 'review/:id(\\d+)',
        name: 'admin-review-item',
        component: AdminReviewItemView,
        meta: {
          requiresAuth: true,
          requiresAdmin: true,
          cap: 'review:view',
          nav: 'review',
          mobileFocus: true,
          title: '审核处理',
        },
      },
      {
        path: 'audit',
        name: 'admin-audit',
        component: AdminAuditView,
        meta: { requiresAuth: true, requiresAdmin: true, cap: 'audit:view', nav: 'audit', title: '审计日志' },
      },
      {
        path: 'settings',
        name: 'admin-settings',
        component: AdminSettingsView,
        // 故意**不加** cap：非超管直接进 URL 时由页面渲染「无权限」面板
        // （服务端没有 settings 接口，用 `auth.canSettings` 判定即可，避免白屏或静默跳走）
        meta: { requiresAuth: true, requiresAdmin: true, nav: 'settings', title: '系统设置' },
      },
    ],
  },

  // 15 · 设计令牌
  {
    path: '/tokens',
    name: 'tokens',
    component: TokensView,
    meta: { public: true, title: '设计令牌' },
  },

  // 16 · catch-all
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: NotFoundView,
    meta: { public: true, title: '页面不存在' },
  },
]

const router = createRouter({
  history: createWebHistory('/'),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

setupGuards(router)

export default router
