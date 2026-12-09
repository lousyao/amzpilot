<script setup lang="ts">
/**
 * 用户管理（复刻 MP 的卡片式管理）。
 *
 * 🔴 与 MP 的差异：MP 的 UserCard 依赖订阅统计、`/user/id/*` 等 MP 专属接口，
 *    这里直接复用 AmzPilot 的 `/users` 接口，视觉布局沿用 MP：
 *    卡片网格 + 新增/编辑弹窗 + 当前账号不可删除 + 最后一个管理员保护。
 */
import {
  createUser,
  deleteUser,
  fetchCurrentUser,
  fetchUsers,
  resetUserPassword,
  updateUser,
} from '@/api/selection'

interface UserRow {
  id: number
  name: string
  email?: string
  is_active: boolean
  is_superuser: boolean
  is_default_password?: boolean
  last_login_at?: string | null
  created_at?: string | null
}

const users = ref<UserRow[]>([])
const loading = ref(true)
const currentName = ref('')
const toast = ref('')
const showToast = ref(false)
const busy = ref('')

function notify(text: string) {
  toast.value = text
  showToast.value = true
  setTimeout(() => { showToast.value = false }, 2600)
}

async function load() {
  loading.value = true
  try {
    const [list, me] = await Promise.all([fetchUsers(), fetchCurrentUser()])
    users.value = (list || []) as UserRow[]
    currentName.value = me?.name || ''
  } catch (error: any) {
    console.error('[users] 加载失败', error)
    notify(error?.message || '加载用户失败')
  } finally {
    loading.value = false
  }
}

const adminCount = computed(() => users.value.filter(u => u.is_superuser).length)
const activeCount = computed(() => users.value.filter(u => u.is_active).length)

// ---------------- 新增 / 编辑 ----------------
const dialog = ref(false)
const mode = ref<'add' | 'edit'>('add')
const form = ref({
  name: '',
  email: '',
  password: '',
  is_superuser: false,
  is_active: true,
})
const showPassword = ref(false)
const saving = ref(false)

function openAdd() {
  mode.value = 'add'
  form.value = { name: '', email: '', password: '', is_superuser: false, is_active: true }
  showPassword.value = false
  dialog.value = true
}

function openEdit(user: UserRow) {
  mode.value = 'edit'
  form.value = {
    name: user.name,
    email: user.email || '',
    password: '',
    is_superuser: user.is_superuser,
    is_active: user.is_active,
  }
  showPassword.value = false
  dialog.value = true
}

async function save() {
  const name = form.value.name.trim()
  if (!name) {
    notify('用户名不能为空')
    return
  }
  if (mode.value === 'add' && !form.value.password) {
    notify('请设置初始密码')
    return
  }
  saving.value = true
  try {
    if (mode.value === 'add') {
      await createUser({
        name,
        password: form.value.password,
        email: form.value.email.trim() || undefined,
        is_superuser: form.value.is_superuser,
      })
      notify(`已创建用户 ${name}`)
    } else {
      await updateUser(name, {
        email: form.value.email.trim(),
        is_active: form.value.is_active,
        is_superuser: form.value.is_superuser,
      })
      if (form.value.password) {
        await resetUserPassword(name, form.value.password)
      }
      notify(`已保存 ${name}`)
    }
    dialog.value = false
    await load()
  } catch (error: any) {
    console.error('[users] 保存失败', error)
    notify(error?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

// ---------------- 删除 ----------------
const confirmTarget = ref<UserRow | null>(null)

async function remove() {
  if (!confirmTarget.value) return
  const name = confirmTarget.value.name
  busy.value = name
  try {
    await deleteUser(name)
    notify(`已删除用户 ${name}`)
    confirmTarget.value = null
    await load()
  } catch (error: any) {
    console.error('[users] 删除失败', error)
    notify(error?.message || '删除失败')
  } finally {
    busy.value = ''
  }
}

function fmtTime(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

onMounted(load)
</script>

<template>
  <div>
    <VSnackbar v-model="showToast" :timeout="2600" location="top" color="primary">{{ toast }}</VSnackbar>

    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-3">
      <div>
        <h1 class="text-h5 font-weight-bold">用户管理</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          共 {{ users.length }} 个账号 · 管理员 {{ adminCount }} · 启用 {{ activeCount }}
        </p>
      </div>
      <div class="d-flex ga-2">
        <VBtn variant="text" size="small" prepend-icon="mdi-refresh" @click="load">刷新</VBtn>
        <VBtn color="primary" size="small" prepend-icon="mdi-account-plus" @click="openAdd">新增用户</VBtn>
      </div>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <div v-if="!loading && !users.length" class="text-center text-medium-emphasis py-12">
      暂无用户，点右上角新增
    </div>

    <VRow v-else>
      <VCol v-for="user in users" :key="user.id" cols="12" sm="6" lg="4">
        <VCard class="user-card h-100" :class="{ 'user-card--inactive': !user.is_active }">
          <VCardText class="d-flex align-start ga-4 pb-2">
            <VAvatar
              size="64"
              rounded="lg"
              :color="user.is_superuser ? 'warning' : 'primary'"
              variant="tonal"
            >
              <span class="text-h5 font-weight-bold">{{ user.name.slice(0, 1).toUpperCase() }}</span>
              <VIcon
                v-if="user.is_superuser"
                icon="mdi-crown"
                size="18"
                color="warning"
                class="user-card__crown"
              />
            </VAvatar>
            <div class="flex-grow-1 min-w-0">
              <div class="d-flex align-center ga-2 flex-wrap">
                <span class="text-h6 font-weight-bold text-truncate">{{ user.name }}</span>
                <VChip v-if="user.name === currentName" size="x-small" color="info" variant="tonal">当前账号</VChip>
              </div>
              <div class="d-flex flex-wrap ga-1 mt-1">
                <VChip
                  size="x-small"
                  :color="user.is_superuser ? 'warning' : 'default'"
                  variant="tonal"
                >
                  {{ user.is_superuser ? '管理员' : '普通用户' }}
                </VChip>
                <VChip
                  size="x-small"
                  :color="user.is_active ? 'success' : 'grey'"
                  variant="tonal"
                >
                  {{ user.is_active ? '启用' : '停用' }}
                </VChip>
                <VChip v-if="user.is_default_password" size="x-small" color="error" variant="tonal">
                  初始密码
                </VChip>
              </div>
            </div>
            <VMenu>
              <template #activator="{ props }">
                <VBtn v-bind="props" icon="mdi-dots-vertical" size="small" variant="text" />
              </template>
              <VList density="compact">
                <VListItem prepend-icon="mdi-pencil" title="编辑" @click="openEdit(user)" />
                <VListItem
                  v-if="user.name !== currentName"
                  prepend-icon="mdi-delete"
                  title="删除"
                  base-color="error"
                  @click="confirmTarget = user"
                />
              </VList>
            </VMenu>
          </VCardText>

          <VCardText class="pt-1">
            <div class="d-flex align-center text-body-2 text-medium-emphasis mb-1">
              <VIcon icon="mdi-email-outline" size="16" class="me-2" />
              <span class="text-truncate">{{ user.email || '未设置邮箱' }}</span>
            </div>
            <div class="d-flex align-center text-caption text-medium-emphasis">
              <VIcon icon="mdi-clock-outline" size="14" class="me-1" />
              最后登录 {{ fmtTime(user.last_login_at) }}
            </div>
          </VCardText>

          <VDivider />
          <VCardActions class="justify-end py-1">
            <VBtn size="small" variant="text" prepend-icon="mdi-pencil" @click="openEdit(user)">编辑</VBtn>
            <VBtn
              v-if="user.name !== currentName"
              size="small"
              variant="text"
              color="error"
              prepend-icon="mdi-delete"
              @click="confirmTarget = user"
            >
              删除
            </VBtn>
          </VCardActions>
        </VCard>
      </VCol>
    </VRow>

    <!-- 新增 / 编辑 -->
    <VDialog v-model="dialog" max-width="560">
      <VCard>
        <VCardItem>
          <VCardTitle>{{ mode === 'add' ? '新增用户' : `编辑 ${form.name}` }}</VCardTitle>
          <VCardSubtitle>用户名创建后不可修改；密码至少 8 位</VCardSubtitle>
        </VCardItem>
        <VCardText>
          <VTextField
            v-model="form.name"
            label="用户名"
            density="compact"
            variant="outlined"
            class="mb-3"
            :disabled="mode === 'edit'"
          />
          <VTextField
            v-model="form.email"
            label="邮箱"
            density="compact"
            variant="outlined"
            class="mb-3"
            placeholder="可选"
          />
          <VTextField
            v-model="form.password"
            :label="mode === 'add' ? '初始密码' : '重置密码（留空不修改）'"
            :type="showPassword ? 'text' : 'password'"
            density="compact"
            variant="outlined"
            class="mb-3"
            :append-inner-icon="showPassword ? 'mdi-eye-off' : 'mdi-eye'"
            @click:append-inner="showPassword = !showPassword"
          />
          <div class="d-flex ga-6">
            <VSwitch v-model="form.is_superuser" label="管理员" density="compact" hide-details />
            <VSwitch
              v-if="mode === 'edit'"
              v-model="form.is_active"
              label="启用账号"
              density="compact"
              hide-details
            />
          </div>
        </VCardText>
        <VCardActions>
          <VSpacer />
          <VBtn variant="text" @click="dialog = false">取消</VBtn>
          <VBtn color="primary" :loading="saving" @click="save">保存</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>

    <!-- 删除确认 -->
    <VDialog :model-value="!!confirmTarget" max-width="420" @update:model-value="confirmTarget = null">
      <VCard>
        <VCardTitle class="text-body-1">删除用户</VCardTitle>
        <VCardText>
          确定删除 <b>{{ confirmTarget?.name }}</b>？该账号将无法再登录，操作不可撤销。
        </VCardText>
        <VCardActions>
          <VSpacer />
          <VBtn variant="text" @click="confirmTarget = null">取消</VBtn>
          <VBtn color="error" :loading="busy === confirmTarget?.name" @click="remove">删除</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>
  </div>
</template>

<style scoped>
.user-card {
  transition: transform 0.2s ease, box-shadow 0.2s ease;
}

.user-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.08);
}

.user-card--inactive {
  opacity: 0.72;
}

.user-card__crown {
  position: absolute;
  inset-block-start: 4px;
  inset-inline-start: 4px;
  transform: rotate(-18deg);
}

.min-w-0 {
  min-inline-size: 0;
}
</style>
