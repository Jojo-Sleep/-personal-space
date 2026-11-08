<script setup>
/**
 * 成员表：与 `spaces/detail.html` 的 `.member-table` 结构一致。
 *
 * 所有者行不可改；`canManage` 为 false 时角色降级为徽章，与后端 403 双保险。
 */
import Avatar from './Avatar.vue'
import Icon from './Icon.vue'

defineProps({
  /** 成员行（`/api/spaces/{id}` 的 `members`）。 */
  members: { type: Array, default: () => [] },
  /** 角色下拉选项。 */
  roleOptions: { type: Array, default: () => [] },
  /** 当前用户是否可管理成员。 */
  canManage: { type: Boolean, default: false },
})

const emit = defineEmits(['change-role', 'remove'])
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
          <button
            v-if="canManage && !row.is_owner"
            type="button"
            class="btn btn--quiet btn--icon btn--sm"
            :aria-label="`移除 ${row.display_name}`"
            @click="emit('remove', { userId: row.user_id, name: row.display_name })"
          >
            <Icon name="more" :size="16" />
          </button>
        </td>
      </tr>
      <tr v-if="!members.length">
        <td colspan="4"><p class="meta">还没有成员</p></td>
      </tr>
    </tbody>
  </table>
</template>
