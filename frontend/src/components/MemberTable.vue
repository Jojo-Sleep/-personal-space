<script setup>
/**
 * 成员表：与 `spaces/detail.html` 的 `.member-table` 结构一致。
 *
 * 所有者行不可改；`canManage` 为 false 时角色降级为徽章，与后端 403 双保险。
 *
 * 行尾从"点一下就移除"改成了真正的下拉菜单（`DropdownMenu`）：
 * 删除是不可撤销的，误点代价太大；菜单里还能放「转让所有权」。
 */
import Avatar from './Avatar.vue'
import DropdownMenu from './DropdownMenu.vue'
import Icon from './Icon.vue'

defineProps({
  /** 成员行（`/api/spaces/{id}` 的 `members`）。 */
  members: { type: Array, default: () => [] },
  /** 角色下拉选项。 */
  roleOptions: { type: Array, default: () => [] },
  /** 当前用户是否可管理成员。 */
  canManage: { type: Boolean, default: false },
  /** 当前用户是否可转让所有权（仅所有者，且目标行不是自己）。 */
  canTransfer: { type: Boolean, default: false },
})

const emit = defineEmits(['change-role', 'remove', 'transfer'])
</script>

<template>
  <table class="table member-table">
    <thead>
      <tr>
        <th>成员</th>
        <th>角色</th>
        <th>加入时间</th>
        <th></th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="row in members" :key="row.user_id">
        <td>
          <span class="member-cell">
            <Avatar :name="row.display_name" :color="row.avatar_color" :size="28" />
            <span class="member-cell__text">
              <span class="member-cell__name">{{ row.display_name }}</span>
              <span class="member-cell__mail mono">{{ row.email }}</span>
            </span>
          </span>
        </td>
        <td>
          <span v-if="row.is_owner" class="badge badge--owner">所有者</span>
          <select
            v-else-if="canManage"
            class="role-select"
            :class="`role-select--${row.role}`"
            :value="row.role"
            :aria-label="`修改 ${row.display_name} 的角色`"
            @change="emit('change-role', { userId: row.user_id, role: $event.target.value, name: row.display_name })"
          >
            <option v-for="option in roleOptions" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
          <span
            v-else
            class="badge"
            :class="row.role === 'viewer' ? 'badge--viewer' : 'badge--editor'"
          >
            {{ row.role_label }}
          </span>
        </td>
        <td class="mono">{{ row.joined_text }}</td>
        <td class="member-table__actions">
          <DropdownMenu v-if="canManage && !row.is_owner" class="member-table__menu">
            <template #trigger="{ toggle, open }">
              <button
                type="button"
                class="btn btn--quiet btn--icon btn--sm"
                aria-haspopup="menu"
                :aria-expanded="open ? 'true' : 'false'"
                :aria-label="`${row.display_name} 的成员操作`"
                @click="toggle"
              >
                <Icon name="more" :size="16" />
              </button>
            </template>
            <template #menu="{ open, close }">
              <div v-show="open" class="popover member-table__popover" role="menu">
                <button
                  v-if="canTransfer"
                  type="button"
                  class="popover__item"
                  role="menuitem"
                  @click="close(); emit('transfer', { userId: row.user_id, name: row.display_name })"
                >
                  <Icon name="user-check" :size="15" />转让所有权
                </button>
                <button
                  type="button"
                  class="popover__item popover__item--danger"
                  role="menuitem"
                  @click="close(); emit('remove', { userId: row.user_id, name: row.display_name })"
                >
                  <Icon name="trash" :size="15" />移出空间
                </button>
              </div>
            </template>
          </DropdownMenu>
        </td>
      </tr>
      <tr v-if="!members.length">
        <td colspan="4"><p class="meta">还没有成员</p></td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
/* 菜单锚点：单元格是右对齐的窄列，弹层从按钮右缘向左展开 */
.member-table__menu {
  position: relative;
  display: inline-flex;
}

.member-table__popover {
  top: 100%;
  right: 0;
  margin-top: 4px;
  white-space: nowrap;
}

.popover__item--danger {
  color: var(--color-danger);
}
</style>
