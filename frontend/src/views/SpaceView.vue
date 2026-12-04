<script setup>
/**
 * D1 个人空间首页 / M1 移动首页。
 *
 * 一个视图同时服务桌面与移动（差异全在 `app.css` 的 `@media` 与 `html[data-vp="390"]`）。
 * 所有数字来自 `GET /api/dashboard`，组件里**不硬编码** 328 / 1,286 之类。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import Avatar from '@/components/Avatar.vue'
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

const progressText = computed(() =>
  data.value.todo_total ? `${data.value.todo_done}/${data.value.todo_total}` : '0 条',
)

/** 新增待办：标题、日常开关、备忘录来源面板与操作菜单。 */
const newTodoTitle = ref('')
const newTodoRoutine = ref(false)
const addingTodo = ref(false)
const todoInput = ref(null)
const pickerOpen = ref(false)
const loadingMemoTasks = ref(false)
const memoTasks = ref([])
/** 当前选中的备忘录待办（标题未改动时随新增一起提交，建立双向同步关系）。 */
const pickedTask = ref(null)
const openMenuId = ref(null)

/** 展开/收起「从备忘录选择」，首次展开时加载未完成待办。 */
async function togglePicker() {
  pickerOpen.value = !pickerOpen.value
  if (!pickerOpen.value || memoTasks.value.length || loadingMemoTasks.value) return
  loadingMemoTasks.value = true
  try {
    const result = await miscApi.getNoteTasks()
    memoTasks.value = result.items || []
  } catch (error) {
    toast.error(error)
  } finally {
    loadingMemoTasks.value = false
  }
}

/**
 * 选中一条备忘录待办：回填标题，等用户确认后加入今日待办。
 * @param {{note_id: number, line: number, title: string}} task 备忘录待办
 */
function pickMemoTask(task) {
  pickedTask.value = { note_id: task.note_id, line: task.line, title: task.title }
  newTodoTitle.value = task.title
  pickerOpen.value = false
  todoInput.value?.focus()
}

/** 展开/收起某条待办的操作菜单。 */
function toggleTodoMenu(todo) {
  openMenuId.value = openMenuId.value === todo.id ? null : todo.id
}

/** 关闭操作菜单（点击页面空白处）。 */
function closeTodoMenu() {
  openMenuId.value = null
}

/** 每天 00:00 自动刷新待办列表的定时器。 */
let midnightTimer = null

/**
 * 安排下一次本地 00:00 的刷新。
 * 偏移 500ms 触发，给后端跨天结算留出余量。
 */
function scheduleMidnightRefresh() {
  if (midnightTimer) clearTimeout(midnightTimer)
  const now = new Date()
  const next = new Date(now)
  next.setHours(24, 0, 0, 500)
  midnightTimer = setTimeout(() => {
    load(true)
    scheduleMidnightRefresh()
  }, next.getTime() - now.getTime())
}

/** 拉取首页聚合数据。 */
async function load(silent = false) {
  if (!silent) loading.value = true
  try {
    data.value = await miscApi.getDashboard()
  } catch (error) {
    toast.error(error)
  } finally {
    if (!silent) loading.value = false
  }
}

/**
 * 勾选待办。
 * @param {object} todo 待办项
 */
async function toggleTodo(todo) {
  const next = !todo.done
  todo.done = next
  data.value.todo_done += next ? 1 : -1
  try {
    await miscApi.toggleTodo(todo.id, next)
  } catch (error) {
    todo.done = !next
    data.value.todo_done += next ? -1 : 1
    toast.error(error)
  }
}

/** 快速添加一条今日待办（回车或点「添加」）。 */
async function addTodo() {
  const title = newTodoTitle.value.trim()
  if (!title || addingTodo.value) return
  addingTodo.value = true
  // 标题没改过才保留来源关系：改了标题就当成一条全新的手动待办
  const source =
    pickedTask.value && pickedTask.value.title === title ? pickedTask.value : null
  try {
    const result = await miscApi.createTodo(title, newTodoRoutine.value, source)
    data.value.todos.push({
      id: result.id,
      title: result.title,
      done: false,
      routine: Boolean(result.routine),
    })
    data.value.todo_total += 1
    newTodoTitle.value = ''
    newTodoRoutine.value = false
    pickedTask.value = null
    pickerOpen.value = false
    toast.success(source ? '已添加到今日待办，将与备忘录同步' : '已添加到今日待办')
  } catch (error) {
    toast.error(error)
  } finally {
    addingTodo.value = false
    todoInput.value?.focus()
  }
}

/**
 * 切换「日常」标记：日常任务每天 00:00 刷新后保留，普通任务次日移除。
 * @param {object} todo 待办项
 */
async function toggleRoutine(todo) {
  const next = !todo.routine
  todo.routine = next
  openMenuId.value = null
  try {
    await miscApi.setTodoRoutine(todo.id, next)
    toast.success(next ? '已设为日常待办，每天自动保留' : '已取消日常，明天会自动清除')
  } catch (error) {
    todo.routine = !next
    toast.error(error)
  }
}

/**
 * 删除待办。
 * @param {object} todo 待办项
 */
async function removeTodo(todo) {
  openMenuId.value = null
  try {
    await miscApi.deleteTodo(todo.id)
    const index = data.value.todos.findIndex((item) => item.id === todo.id)
    if (index >= 0) data.value.todos.splice(index, 1)
    data.value.todo_total = Math.max(0, data.value.todo_total - 1)
    if (todo.done) data.value.todo_done = Math.max(0, data.value.todo_done - 1)
    toast.success('已删除待办')
  } catch (error) {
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
  scheduleMidnightRefresh()
  document.addEventListener('click', closeTodoMenu)
})

onUnmounted(() => {
  if (midnightTimer) clearTimeout(midnightTimer)
  document.removeEventListener('click', closeTodoMenu)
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
                  <span v-if="todo.routine" class="todo__badge" title="日常待办：每天自动保留">
                    日常
                  </span>
                  <div class="todo__menu-wrap">
                    <button
                      type="button"
                      class="todo__more"
                      aria-label="待办操作"
                      aria-haspopup="menu"
                      :aria-expanded="openMenuId === todo.id ? 'true' : 'false'"
                      @click.stop="toggleTodoMenu(todo)"
                    >
                      <Icon name="more" :size="14" />
                    </button>
                    <div
                      v-if="openMenuId === todo.id"
                      class="popover todo__menu"
                      role="menu"
                      @click.stop
                    >
                      <button
                        type="button"
                        class="popover__item"
                        role="menuitem"
                        @click="toggleRoutine(todo)"
                      >
                        {{ todo.routine ? '取消日常' : '设为日常待办' }}
                      </button>
                      <button
                        type="button"
                        class="popover__item todo__menu-danger"
                        role="menuitem"
                        @click="removeTodo(todo)"
                      >
                        删除待办
                      </button>
                    </div>
                  </div>
                </li>
              </ul>

              <div v-else class="todo-empty">
                <EmptyState
                  title="今天没有待办"
                  hint="写下最重要的一件小事，回车即可添加"
                  icon="check"
                />
                <router-link class="card__link todo-empty__link" to="/notes">
                  去备忘录整理待办 ›
                </router-link>
              </div>

              <form class="todo-add" @submit.prevent="addTodo">
                <span class="todo-add__plus" aria-hidden="true">＋</span>
                <input
                  ref="todoInput"
                  v-model="newTodoTitle"
                  class="todo-add__input"
                  type="text"
                  maxlength="200"
                  placeholder="添加今天的待办…"
                  :disabled="addingTodo"
                />
                <button
                  class="todo-add__btn"
                  type="submit"
                  :disabled="addingTodo || !newTodoTitle.trim()"
                >
                  {{ addingTodo ? '添加中…' : '添加' }}
                </button>
              </form>

              <div class="todo-add__meta">
                <label class="todo-check">
                  <input v-model="newTodoRoutine" type="checkbox" />
                  <span>设为日常待办</span>
                </label>
                <button
                  type="button"
                  class="todo-pick__toggle"
                  :aria-expanded="pickerOpen ? 'true' : 'false'"
                  @click.stop="togglePicker"
                >
                  {{ pickerOpen ? '收起备忘录' : '从备忘录选择' }}
                </button>
              </div>

              <div v-if="pickerOpen" class="todo-picker" @click.stop>
                <p v-if="loadingMemoTasks" class="todo-picker__tip">加载中…</p>
                <p v-else-if="!memoTasks.length" class="todo-picker__tip">
                  备忘录里没有未完成的待办
                </p>
                <ul v-else class="todo-picker__list">
                  <li v-for="task in memoTasks" :key="`${task.note_id}-${task.line}`">
                    <button type="button" class="todo-picker__item" @click="pickMemoTask(task)">
                      <span class="todo-picker__title truncate">{{ task.title }}</span>
                      <span class="todo-picker__note truncate">{{ task.note_title }}</span>
                    </button>
                  </li>
                </ul>
              </div>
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

    <NewSpaceModal
      :open="newSpaceOpen"
      @close="newSpaceOpen = false"
      @created="onSpaceCreated"
    />
  </div>
</template>
