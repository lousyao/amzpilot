<script setup lang="ts">
/**
 * 用户管理。
 */
import { fetchUsers } from '@/api/selection'

const users = ref<any[]>([])
const loading = ref(true)

async function load() {
  loading.value = true
  try {
    users.value = (await fetchUsers()) || []
  } catch (error) {
    console.error('[users] 加载失败', error)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">用户管理</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">共 {{ users.length }} 个账号</p>
      </div>
      <VBtn variant="text" size="small" @click="load">刷新</VBtn>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VTable v-if="users.length" density="compact" hover>
      <thead>
        <tr>
          <th>用户名</th>
          <th>邮箱</th>
          <th>角色</th>
          <th>状态</th>
          <th>最后登录</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="user in users" :key="user.id">
          <td class="font-weight-medium">{{ user.name }}</td>
          <td class="text-body-2">{{ user.email || '—' }}</td>
          <td>
            <VChip size="x-small" variant="tonal" :color="user.is_superuser ? 'primary' : 'default'">
              {{ user.is_superuser ? '管理员' : '普通用户' }}
            </VChip>
          </td>
          <td>
            <VChip size="x-small" variant="tonal" :color="user.is_active ? 'success' : 'error'">
              {{ user.is_active ? '启用' : '停用' }}
            </VChip>
          </td>
          <td class="text-body-2 num">{{ user.last_login_at ? new Date(user.last_login_at).toLocaleString('zh-CN', { hour12: false }) : '—' }}</td>
        </tr>
      </tbody>
    </VTable>

    <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">暂无用户</div>
  </div>
</template>
