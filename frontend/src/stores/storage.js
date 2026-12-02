import { defineStore } from 'pinia'

/**
 * 左栏「存储空间」的上下文配额。
 *
 * 个人空间用 `auth.quota`（登录时带回、文件变动后 `auth.refresh()` 会更新）；
 * 共享空间没有对应的全局状态，由 `SpaceDetailView` 进入时写入这里，
 * 外壳只按当前路由取对应空间的那一份。
 */
export const useStorageStore = defineStore('storage', {
  state: () => ({
    /** 最近一次打开的空间 id（路由切换后用于判断是否还是同一个空间）。 */
    spaceId: null,
    spaceName: '',
    /** 该空间的配额视图（与 `auth.quota` 同结构）。 */
    spaceQuota: null,
  }),
  actions: {
    /**
     * 记录当前空间及其配额。
     * @param {number} id 空间 id
     * @param {string} name 空间名
     * @param {object} quota 配额视图
     */
    setSpace(id, name, quota) {
      this.spaceId = Number(id)
      this.spaceName = name || ''
      this.spaceQuota = quota || null
    },
    /** 离开共享空间时清空，避免把上一个空间的数字带到别处。 */
    clearSpace() {
      this.spaceId = null
      this.spaceName = ''
      this.spaceQuota = null
    },
  },
})
