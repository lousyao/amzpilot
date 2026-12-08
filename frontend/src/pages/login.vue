<script setup lang="ts">
/**
 * 登录页。
 */
import { useAuthStore } from '@/stores'

const authStore = useAuthStore()
const name = ref('admin')
const password = ref('')
const loading = ref(false)
const error = ref('')

async function submit() {
  if (loading.value) return  // 🔴 防重复点击：loading 中忽略后续点击
  if (!name.value || !password.value) {
    error.value = '请输入用户名与密码'
    return
  }
  loading.value = true
  error.value = ''
  try {
    await authStore.login(name.value, password.value)
    // 🔴 用 router.push 而非 location.hash，让守卫与路由状态一致
    await router.push('/dashboard')
  } catch (e: any) {
    error.value = e?.message || '登录失败（请检查用户名密码或服务状态）'
  } finally {
    loading.value = false
  }
}

const router = useRouter()
</script>

<template>
  <div class="d-flex align-center justify-center fill-height pa-6">
    <VCard width="400" class="pa-2">
      <VCardItem>
        <VCardTitle class="text-h5">AmzPilot 选品库</VCardTitle>
        <VCardSubtitle>Amazon New Releases 榜单实时采集与规则化选品</VCardSubtitle>
      </VCardItem>
      <VCardText>
        <VTextField v-model="name" label="用户名" density="comfortable" variant="outlined" prepend-inner-icon="mdi-account" class="mb-3" @keyup.enter="submit" />
        <VTextField v-model="password" label="密码" type="password" density="comfortable" variant="outlined" prepend-inner-icon="mdi-lock" class="mb-3" @keyup.enter="submit" />
        <VAlert v-if="error" type="error" density="compact" class="mb-3" variant="tonal">{{ error }}</VAlert>
        <VBtn color="primary" block size="large" :loading="loading" @click="submit">登录</VBtn>
      </VCardText>
    </VCard>
  </div>
</template>
