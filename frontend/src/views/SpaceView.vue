<script setup>
/**
 * D1 个人空间首页 / M1 移动首页。
 *
 * 一个视图同时服务桌面与移动（差异全在 `app.css` 的 `@media` 与 `html[data-vp="390"]`）。
 * 所有数字来自 `GET /api/dashboard`，组件里**不硬编码** 328 / 1,286 之类。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import Avatar from '@/components/Avatar.vue'
import Badge from '@/components/Badge.vue'
import EmptyState from '@/components/EmptyState.vue'
import FileRow from '@/components/FileRow.vue'
import Icon from '@/components/Icon.vue'
import NewSpaceModal from '@/components/NewSpaceModal.vue'
import SkeletonBlock from '@/components/SkeletonBlock.vue'
import * as miscApi from '@/api/misc'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { useUiStore } from '@/stores/ui'

const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()
const ui = useUiStore()

const loading = ref(true)
/** 新建共享空间弹窗开关（R1：接真实组件，不再走 ui.openPlaceholder 占位层）。 */
const newSpaceOpen = ref(false)
const data = ref({
  greeting: '',
  display_name: '',
  date_line: '',
  stats: [],
  recent_files: [],
  todos: [],
  todo_done: 0,
  todo_total: 0,
  recent_notes: [],
  activities: [],
  quota: auth.quota,
  spaces: [],
  file_total: 0,
})

const progressText = computed(() => `${data.value.todo_done}/${data.value.todo_total}`)

/** 拉取首页聚合数据。 */
async function load() {
  loading.value = true
  try {
    data.value = await miscApi.getDashboard()
  } catch (error) {
    toast.error(error)
  } finally {
    loading.value = false
  }
}

/**
 * 勾选待办。
 * @param {object} todo 待办项
 */
async function toggleTodo(todo) {
  const next = !todo.done
  todo.done = next
  try {
    const result = await miscApi.toggleTodo(todo.id, next)
    data.value.todo_done = result.progress.done
    data.value.todo_total = result.progress.total
  } catch (error) {
    todo.done = !next
    toast.error(error)
  }
}

/**
 * 打开最近文件（跳云空间并带抽屉参数）。
 * @param {object} item 文件项
 */
function openFile(item) {
  router.push(`/drive?panel=${item.id}`)
}

/**
 * 打开最近笔记。
 * @param {number} id 笔记 id
 */
function openNote(id) {
  router.push(`/notes?note=${id}`)
}

/**
 * 新建共享空间成功：关弹窗并跳到新空间详情。
 *
 * 成功提示由 `NewSpaceModal.vue:59` 自己 `toast.success` 发出，这里**不再重复**，
 * 否则用户会看到两条一模一样的 toast；`/spaces` 页也只在父组件里做跳转。
 * 跳转用 `router.push` 而不是 `window.location.assign`：首页不该整页刷新。
 * @param {{space_id: number, name: string}} data 新建结果
 */
function onSpaceCreated(data) {
  newSpaceOpen.value = false
  const spaceId = data ? data.space_id : null
  if (!spaceId) return
  router.push(`/spaces/${spaceId}`)
}

onMounted(() => {
  ui.setCrumbs([
    { name: '我的空间', href: '/space' },
    { name: '概览', href: '/space' },
  ])
  load()
})
</script>

<template>
  <div>
    <div class="mob-head">
      <router-link class="mob-head__user" to="/space">
        <Avatar :name="auth.displayName" :color="auth.avatarColor" :size="32" />
      </router-link>
      <p class="mob-head__greet">{{ data.greeting }}，{{ data.display_name }}</p>
      <button
        type="button"
        class="btn btn--quiet btn--icon mob-head__bell"
        aria-label="通知"
        @click="ui.openPlaceholder('通知中心', '站内信与推送服务')"
      >
        <Icon name="bell" :size="18" /><span class="mob-head__dot" aria-hidden="true"></span>
      </button>
    </div>

    <section class="welcome">
      <div class="welcome__text">
        <h1 class="welcome__title">{{ data.greeting }}，{{ data.display_name || auth.displayName }}</h1>
        <p class="welcome__meta mono">{{ data.date_line }}</p>
      </div>
      <div class="welcome__actions">
        <router-link class="btn btn--primary" to="/drive">
          <Icon name="upload" :size="16" />上传文件
        </router-link>
        <router-link class="btn btn--ghost" to="/notes">
          <Icon name="plus" :size="16" />新建笔记
        </router-link>
        <button
          type="button"
          class="btn btn--ghost"
          @click="newSpaceOpen = true"
        >
          <Icon name="users" :size="16" />新建共享空间
        </button>
      </div>
    </section>

    <p class="mob-quota mono">
      今天有 {{ data.todo_done }} 项待办 · 存储 {{ data.quota.occupied_text || data.quota.used_text }} / {{ data.quota.capacity_text }}
    </p>

    <SkeletonBlock v-if="loading" :rows="3" />

    <template v-else>
      <section class="stat-grid" aria-label="概览统计">
        <router-link v-for="card in data.stats" :key="card.key" class="stat-card" :to="card.href">
          <span class="stat-card__head">
            <span class="stat-card__icon"><Icon :name="card.icon" :size="16" /></span>
            <span class="stat-card__label">{{ card.label }}</span>
          </span>
          <span class="stat-card__value">
            {{ card.value }}<span v-if="card.suffix" class="stat-card__suffix">{{ card.suffix }}</span>
          </span>
        </router-link>
      </section>

      <div class="dash-grid">
        <section class="card recent-card" aria-labelledby="recent-title">
          <div class="card__head">
            <h2 id="recent-title" class="card__title">最近文件</h2>
            <router-link class="card__link" to="/drive">按最近修改 ›</router-link>
          </div>
          <div class="card__body recent-list">
            <template v-if="data.recent_files.length">
              <FileRow
                v-for="item in data.recent_files"
                :key="item.id"
                :item="item"
                @open="openFile"
              />
            </template>
            <EmptyState
              v-else
              title="还没有文件"
              hint="上传第一个文件，空间会从这里开始"
              icon="folder"
              action-label="上传文件"
              action-to="/drive"
            />
          </div>
          <div class="card__foot recent-foot">
            <span class="recent-foot__ok">
              <span class="dot dot--moss" aria-hidden="true"></span>自动备份已开启 · 手机相册
            </span>
            <router-link class="card__link" to="/drive">
              查看全部 {{ data.file_total }} 个文件 ›
            </router-link>
          </div>
        </section>

        <aside class="dash-side">
          <section class="card" aria-labelledby="todo-title">
            <div class="card__head">
              <h2 id="todo-title" class="card__title">今日待办</h2>
              <span class="todo-count mono">{{ progressText }}</span>
            </div>
            <div class="card__body">
              <ul v-if="data.todos.length" class="todo-list">
                <li
                  v-for="todo in data.todos"
                  :key="todo.id"
                  class="todo"
                  :class="{ 'todo--done': todo.done }"
                >
                  <label class="todo__label">
                    <input
                      class="todo__input"
                      type="checkbox"
                      :checked="todo.done"
                      @change="toggleTodo(todo)"
                    />
                    <span class="todo__text">{{ todo.title }}</span>
                  </label>
                </li>
              </ul>
              <EmptyState v-else title="今天没有待办" hint="添加一条，从最小的一件事开始" icon="check" />
            </div>
          </section>

          <section class="card" aria-labelledby="notes-title">
            <div class="card__head">
              <h2 id="notes-title" class="card__title">最近笔记</h2>
              <router-link class="card__link" to="/notes">全部 ›</router-link>
            </div>
            <div class="card__body">
              <ul class="mini-list">
                <li v-for="item in data.recent_notes" :key="item.id" class="mini-item">
                  <button type="button" class="mini-item__link" @click="openNote(item.id)">
                    <span class="mini-item__title truncate">{{ item.title }}</span>
                    <span class="mini-item__meta mono">
                      {{ item.time_text }}<template v-if="item.tags.length"> · #{{ item.tags[0] }}</template>
                    </span>
                  </button>
                </li>
                <li v-if="!data.recent_notes.length" class="mini-item">
                  <span class="meta">还没有笔记</span>
                </li>
              </ul>
            </div>
          </section>

          <section class="card" aria-labelledby="act-title">
            <div class="card__head">
              <h2 id="act-title" class="card__title">共享动态</h2>
            </div>
            <div class="card__body">
              <ul class="activity-list">
                <li v-for="(item, index) in data.activities" :key="index" class="activity">
                  <span class="activity__icon"><Icon :name="item.icon" :size="15" /></span>
                  <span class="activity__text">
                    <strong>{{ item.actor }}</strong> {{ item.text }}
                    <span class="activity__time mono"> · {{ item.time_text }}</span>
                  </span>
                </li>
                <li v-if="!data.activities.length" class="activity">
                  <span class="meta">最近还没有共享动态</span>
                </li>
              </ul>
            </div>
          </section>
        </aside>
      </div>
    </template>

    <p class="meta">
      <Badge :text="auth.brand.demo_badge" tone="muted" />
      · 演示时钟 {{ auth.brand.demo_anchor }}
    </p>

    <NewSpaceModal
      :open="newSpaceOpen"
      @close="newSpaceOpen = false"
      @created="onSpaceCreated"
    />
  </div>
</template>
