<script setup lang="ts">
/**
 * 我的账户 —— 个人信息与改密码。
 */
import { changePassword, fetchCurrentUser, updateCurrentUser } from '@/api/selection'
import { useAuthStore, useUserStore } from '@/stores'

const authStore = useAuthStore()
const userStore = useUserStore()
const profile = ref<Record<string, any>>({})
const email = ref('')

const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const saving = ref(false)
const message = ref('')
const error = ref('')

async function load() {
  try {
    profile.value = (await fetchCurrentUser()) || {}
    email.value = profile.value.email || ''
  } catch (error) {
    console.error('[account] 加载失败', error)
  }
}

async function saveProfile() {
  message.value = ''
  error.value = ''
  saving.value = true
  try {
    profile.value = (await updateCurrentUser({ email: email.value.trim() })) || profile.value
    message.value = '资料已保存'
  } catch (e: any) {
    error.value = e?.message || '保存失败'
  } finally {
    saving.value = false
  }
}

async function submit() {
  error.value = ''
  message.value = ''
  if (newPassword.value !== confirmPassword.value) {
    error.value = '两次输入的新密码不一致'
    return
  }
  saving.value = true
  try {
    await changePassword(oldPassword.value, newPassword.value)
    message.value = '密码已修改'
    oldPassword.value = ''
    newPassword.value = ''
    confirmPassword.value = ''
  } catch (e: any) {
    error.value = e?.message || '修改失败'
  } finally {
    saving.value = false
  }
}

function logout() {
  authStore.logout()
  location.hash = '#/login'
}

onMounted(async () => {
  await load()
  await userStore.loadUser()
})
</script>

<template>
  <div>
    <div class="mb-4">
      <h1 class="text-h5 font-weight-bold">我的账户</h1>
      <p class="text-body-2 text-medium-emphasis mb-0">账号信息与安全设置</p>
    </div>

    <VRow>
      <VCol cols="12" md="6">
        <VCard>
          <VCardItem><VCardTitle>账号信息</VCardTitle></VCardItem>
          <VCardText>
            <div class="stat-tile mb-3">
              <div class="stat-tile__label">用户名</div>
              <div class="stat-tile__value">{{ profile.name || '—' }}</div>
            </div>
            <VTextField v-model="email" label="邮箱" density="compact" variant="outlined" class="mb-3" />
            <VBtn color="primary" size="small" :loading="saving" class="mb-3" @click="saveProfile">保存资料</VBtn>
            <div class="stat-tile mb-3">
              <div class="stat-tile__label">角色</div>
              <div class="stat-tile__value">{{ profile.is_superuser ? '管理员' : '普通用户' }}</div>
            </div>
            <VBtn color="error" variant="text" size="small" @click="logout">退出登录</VBtn>
          </VCardText>
        </VCard>
      </VCol>

      <VCol cols="12" md="6">
        <VCard>
          <VCardItem><VCardTitle>修改密码</VCardTitle></VCardItem>
          <VCardText>
            <VTextField v-model="oldPassword" label="原密码" type="password" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model="newPassword" label="新密码" type="password" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model="confirmPassword" label="确认新密码" type="password" density="compact" variant="outlined" class="mb-3" />
            <VAlert v-if="error" type="error" density="compact" class="mb-3" variant="tonal">{{ error }}</VAlert>
            <VAlert v-if="message" type="success" density="compact" class="mb-3" variant="tonal">{{ message }}</VAlert>
            <VBtn color="primary" :loading="saving" @click="submit">保存</VBtn>
          </VCardText>
        </VCard>
      </VCol>
    </VRow>
  </div>
</template>
