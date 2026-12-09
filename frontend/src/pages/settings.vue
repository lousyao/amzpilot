<script setup lang="ts">
/**
 * 系统设置（复刻 MP 的分区式设置页）。
 *
 * 分区：系统 / 采集调度 / 代理 / 数据备份 / 账户。
 * 🔴 只展示后端已经真实支持的配置，未适配的 MP 功能（消息渠道、Python 插件市场）
 *    不摆空壳，避免用户以为已经可用。
 */
import {
  changePassword,
  createBackup,
  deleteBackup,
  downloadBackup,
  fetchBackupStatus,
  fetchBackups,
  fetchCurrentUser,
  fetchSystem,
  saveSystem,
  updateCurrentUser,
} from '@/api/selection'

const route = useRoute()
const tab = ref<string>('system')

const loading = ref(true)
const saving = ref('')
const toast = ref('')
const showToast = ref(false)

function notify(text: string) {
  toast.value = text
  showToast.value = true
  setTimeout(() => { showToast.value = false }, 2600)
}

const form = reactive({
  browser_mode: 'auto',
  cdp_host: '127.0.0.1',
  cdp_port: 9222,
  chrome_path: '',
  headless: true,
  reuse_existing_tab: true,
  us_zipcode: '10001',
  enabled: true,
  schedule_interval_minutes: 30,
  max_categories_per_run: 6,
  daily_request_budget: 360,
  nav_hard_wait: 22,
  category_gap_seconds: 45,
  min_same_category_gap_minutes: 60,
  captcha_cooldown_minutes: 120,
  proxy_type: 'system',
  proxy_host: '',
  proxy_port: 0,
  listen_proxy_port: 3555,
  listen_api_port: 3556,
})

const proxyActive = ref('')

async function load() {
  loading.value = true
  try {
    const system = (await fetchSystem()) || {}
    Object.assign(form, system)
    if (system.proxy_active) proxyActive.value = system.proxy_active
  } catch (error: any) {
    console.error('[settings] 加载失败', error)
    notify(error?.message || '加载设置失败')
  } finally {
    loading.value = false
  }
}

async function save(keys: string[], label: string) {
  saving.value = label
  try {
    const payload: Record<string, any> = {}
    for (const key of keys) payload[key] = (form as any)[key]
    const res = await saveSystem(payload)
    if (res?.proxy_active !== undefined) proxyActive.value = res.proxy_active || ''
    if (res?.proxy_error) notify(`代理应用失败：${res.proxy_error}`)
    else notify(`${label}已保存`)
  } catch (error: any) {
    console.error('[settings] 保存失败', error)
    notify(error?.message || '保存失败')
  } finally {
    saving.value = ''
  }
}

// ---------------- 数据备份 ----------------
const backups = ref<any[]>([])
const backupStatus = ref<Record<string, any>>({})
const backupLoading = ref(false)

async function loadBackups() {
  backupLoading.value = true
  try {
    const [list, status] = await Promise.all([fetchBackups(), fetchBackupStatus()])
    backups.value = list || []
    backupStatus.value = status || {}
  } catch (error: any) {
    console.error('[settings] 备份列表失败', error)
    notify(error?.message || '读取备份失败')
  } finally {
    backupLoading.value = false
  }
}

async function doBackup() {
  saving.value = 'backup'
  try {
    const res = await createBackup()
    notify(`已创建备份 ${res?.name || ''}`)
    await loadBackups()
  } catch (error: any) {
    console.error('[settings] 创建备份失败', error)
    notify(error?.message || '创建备份失败')
  } finally {
    saving.value = ''
  }
}

const confirmBackup = ref<any>(null)

async function removeBackup() {
  if (!confirmBackup.value) return
  try {
    await deleteBackup(confirmBackup.value.name)
    notify('备份已删除')
    confirmBackup.value = null
    await loadBackups()
  } catch (error: any) {
    notify(error?.message || '删除失败')
  }
}

async function download(item: any) {
  try {
    await downloadBackup(item.name)
  } catch (error: any) {
    notify(error?.message || '下载失败')
  }
}

function fmtSize(size?: number) {
  if (!size) return '—'
  if (size > 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  return `${(size / 1024).toFixed(1)} KB`
}

function fmtTime(value?: string) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
}

// ---------------- 账户 ----------------
const profile = ref<Record<string, any>>({})
const profileEmail = ref('')
const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')

async function loadProfile() {
  try {
    const me = await fetchCurrentUser()
    profile.value = me || {}
    profileEmail.value = me?.email || ''
  } catch (error: any) {
    console.error('[settings] 读取账户失败', error)
  }
}

async function saveProfile() {
  saving.value = 'profile'
  try {
    const res = await updateCurrentUser({ email: profileEmail.value.trim() })
    profile.value = res || profile.value
    notify('账户资料已保存')
  } catch (error: any) {
    notify(error?.message || '保存失败')
  } finally {
    saving.value = ''
  }
}

async function savePassword() {
  if (!oldPassword.value || !newPassword.value) {
    notify('请填写原密码和新密码')
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    notify('两次输入的新密码不一致')
    return
  }
  saving.value = 'password'
  try {
    await changePassword(oldPassword.value, newPassword.value)
    oldPassword.value = ''
    newPassword.value = ''
    confirmPassword.value = ''
    notify('密码已修改')
  } catch (error: any) {
    notify(error?.message || '修改密码失败')
  } finally {
    saving.value = ''
  }
}

const tabs = computed(() => [
  { value: 'system', title: '系统', icon: 'mdi-server-network' },
  { value: 'collection', title: '采集调度', icon: 'mdi-clock-outline' },
  { value: 'proxy', title: '代理', icon: 'mdi-lan-connect' },
  { value: 'backup', title: '数据备份', icon: 'mdi-database-arrow-down-outline' },
  { value: 'account', title: '账户', icon: 'mdi-account-outline' },
])

onMounted(async () => {
  const queryTab = String(route.query.tab || '')
  if (tabs.value.some(t => t.value === queryTab)) tab.value = queryTab
  await Promise.all([load(), loadBackups(), loadProfile()])
})
</script>

<template>
  <div>
    <VSnackbar v-model="showToast" :timeout="2600" location="top" color="primary">{{ toast }}</VSnackbar>

    <div class="mb-4">
      <h1 class="text-h5 font-weight-bold">系统设置</h1>
      <p class="text-body-2 text-medium-emphasis mb-0">
        写入本地 config.json；采集与代理即时生效，浏览器模式/端口需重启
      </p>
    </div>

    <VTabs v-model="tab" class="mb-4 settings-tabs" density="comfortable">
      <VTab v-for="item in tabs" :key="item.value" :value="item.value" :prepend-icon="item.icon">
        {{ item.title }}
      </VTab>
    </VTabs>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <!-- 系统 -->
    <VCard v-if="tab === 'system'">
      <VCardItem>
        <VCardTitle class="text-body-1">浏览器接入</VCardTitle>
        <VCardSubtitle>采集器如何连接本机 Chrome；CDP 模式会复用现有登录态</VCardSubtitle>
      </VCardItem>
      <VCardText>
        <VRow>
          <VCol cols="12" md="6">
            <VSelect
              v-model="form.browser_mode"
              :items="[
                { title: '自动（优先 CDP）', value: 'auto' },
                { title: 'CDP 连接现有 Chrome', value: 'cdp' },
                { title: '内置无头浏览器', value: 'headless' },
              ]"
              label="浏览器模式"
              density="compact"
              variant="outlined"
              class="mb-3"
            />
            <VTextField v-model="form.chrome_path" label="Chrome 可执行文件路径" density="compact" variant="outlined" class="mb-3" placeholder="留空自动探测" />
            <VSwitch v-model="form.headless" label="无头模式运行内置浏览器" density="compact" hide-details class="mb-2" />
          </VCol>
          <VCol cols="12" md="6">
            <div class="d-flex ga-3 mb-3">
              <VTextField v-model="form.cdp_host" label="CDP 主机" density="compact" variant="outlined" />
              <VTextField v-model.number="form.cdp_port" label="CDP 端口" type="number" density="compact" variant="outlined" style="max-width: 11rem" />
            </div>
            <VSwitch v-model="form.reuse_existing_tab" label="复用已打开的标签页" density="compact" hide-details class="mb-2" />
            <VTextField v-model="form.us_zipcode" label="美国配送邮编" density="compact" variant="outlined" hint="影响榜单价格与币种" persistent-hint />
          </VCol>
        </VRow>
        <VAlert type="info" variant="tonal" density="compact" class="mt-4">
          服务端口：反代 {{ form.listen_proxy_port }} / API {{ form.listen_api_port }}。改端口需在面板配置里调整并重启。
        </VAlert>
      </VCardText>
      <VCardActions>
        <VSpacer />
        <VBtn color="primary" :loading="saving === '系统设置'" @click="save(['browser_mode', 'cdp_host', 'cdp_port', 'chrome_path', 'headless', 'reuse_existing_tab', 'us_zipcode'], '系统设置')">
          保存
        </VBtn>
      </VCardActions>
    </VCard>

    <!-- 采集调度 -->
    <VCard v-if="tab === 'collection'">
      <VCardItem>
        <VCardTitle class="text-body-1">采集调度</VCardTitle>
        <VCardSubtitle>控制自动采集频率、每轮类目数与防风控节奏</VCardSubtitle>
      </VCardItem>
      <VCardText>
        <VSwitch v-model="form.enabled" label="启用定时采集" density="compact" hide-details class="mb-4" />
        <VRow>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.schedule_interval_minutes" label="定时周期（分钟）" type="number" density="compact" variant="outlined" />
          </VCol>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.max_categories_per_run" label="单轮类目数" type="number" density="compact" variant="outlined" />
          </VCol>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.daily_request_budget" label="每日请求预算" type="number" density="compact" variant="outlined" />
          </VCol>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.nav_hard_wait" label="导航硬等待（秒）" type="number" density="compact" variant="outlined" />
          </VCol>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.category_gap_seconds" label="类目间隔（秒）" type="number" density="compact" variant="outlined" />
          </VCol>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.min_same_category_gap_minutes" label="同类目最短间隔（分钟）" type="number" density="compact" variant="outlined" />
          </VCol>
          <VCol cols="12" md="4">
            <VTextField v-model.number="form.captcha_cooldown_minutes" label="验证码冷却（分钟）" type="number" density="compact" variant="outlined" />
          </VCol>
        </VRow>
        <VAlert type="warning" variant="tonal" density="compact" class="mt-2">
          调低等待时间会增加风控概率；日预算耗尽后当天不再抓取。
        </VAlert>
      </VCardText>
      <VCardActions>
        <VSpacer />
        <VBtn color="primary" :loading="saving === '采集调度'" @click="save(['enabled', 'schedule_interval_minutes', 'max_categories_per_run', 'daily_request_budget', 'nav_hard_wait', 'category_gap_seconds', 'min_same_category_gap_minutes', 'captcha_cooldown_minutes'], '采集调度')">
          保存
        </VBtn>
      </VCardActions>
    </VCard>

    <!-- 代理 -->
    <VCard v-if="tab === 'proxy'">
      <VCardItem>
        <VCardTitle class="text-body-1">网络代理</VCardTitle>
        <VCardSubtitle>保存后立即注入环境变量与 git 全局代理，无需重启</VCardSubtitle>
      </VCardItem>
      <VCardText>
        <VSelect
          v-model="form.proxy_type"
          :items="[
            { title: '跟随 Windows 系统代理', value: 'system' },
            { title: '手动 HTTP 代理', value: 'http' },
            { title: '不使用代理', value: 'none' },
          ]"
          label="代理模式"
          density="compact"
          variant="outlined"
          class="mb-3"
          style="max-width: 22rem"
        />
        <div v-if="form.proxy_type === 'http'" class="d-flex ga-3 mb-3" style="max-width: 30rem">
          <VTextField v-model="form.proxy_host" label="代理主机" density="compact" variant="outlined" placeholder="127.0.0.1" />
          <VTextField v-model.number="form.proxy_port" label="端口" type="number" density="compact" variant="outlined" style="max-width: 9rem" />
        </div>
        <VAlert v-if="proxyActive" type="success" variant="tonal" density="compact">
          当前生效代理：{{ proxyActive }}
        </VAlert>
        <VAlert v-else type="info" variant="tonal" density="compact">
          当前未检测到生效代理。本机与内网地址始终走 NO_PROXY。
        </VAlert>
      </VCardText>
      <VCardActions>
        <VSpacer />
        <VBtn color="primary" :loading="saving === '代理设置'" @click="save(['proxy_type', 'proxy_host', 'proxy_port'], '代理设置')">
          保存并应用
        </VBtn>
      </VCardActions>
    </VCard>

    <!-- 数据备份 -->
    <VCard v-if="tab === 'backup'">
      <VCardItem>
        <div class="d-flex align-center justify-space-between flex-wrap ga-2">
          <div>
            <VCardTitle class="text-body-1">数据备份</VCardTitle>
            <VCardSubtitle>
              本地 SQLite 一致性快照 · 共 {{ backupStatus.count || 0 }} 份 · 数据库 {{ fmtSize(backupStatus.db_size) }}
            </VCardSubtitle>
          </div>
          <VBtn color="primary" size="small" prepend-icon="mdi-database-plus" :loading="saving === 'backup'" @click="doBackup">
            立即备份
          </VBtn>
        </div>
      </VCardItem>
      <VDivider />
      <VCardText class="pa-0">
        <VProgressLinear v-if="backupLoading" indeterminate color="primary" />
        <div v-if="!backups.length && !backupLoading" class="text-center text-medium-emphasis py-10">
          还没有备份，点「立即备份」生成第一份
        </div>
        <VTable v-else density="compact" hover>
          <thead>
            <tr>
              <th>文件名</th>
              <th>大小</th>
              <th>创建时间</th>
              <th class="text-end">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in backups" :key="item.name">
              <td class="text-body-2">{{ item.name }}</td>
              <td class="text-body-2">{{ fmtSize(item.size) }}</td>
              <td class="text-body-2">{{ fmtTime(item.created_at) }}</td>
              <td class="text-end">
                <VBtn size="x-small" variant="text" prepend-icon="mdi-download" @click="download(item)">下载</VBtn>
                <VBtn size="x-small" variant="text" color="error" prepend-icon="mdi-delete" @click="confirmBackup = item">删除</VBtn>
              </td>
            </tr>
          </tbody>
        </VTable>
      </VCardText>
      <VCardText class="text-caption text-medium-emphasis">
        备份目录：{{ backupStatus.dir || 'data/backups' }}；只保留最近 {{ backupStatus.backup_keep || 20 }} 份。备份不含 config.json，避免把 Token 一并下载。
      </VCardText>
    </VCard>

    <!-- 账户 -->
    <VCard v-if="tab === 'account'">
      <VCardItem>
        <VCardTitle class="text-body-1">我的账户</VCardTitle>
        <VCardSubtitle>{{ profile.name }} · {{ profile.is_superuser ? '管理员' : '普通用户' }}</VCardSubtitle>
      </VCardItem>
      <VCardText>
        <VRow>
          <VCol cols="12" md="6">
            <div class="text-subtitle-2 mb-2">基本资料</div>
            <VTextField v-model="profileEmail" label="邮箱" density="compact" variant="outlined" class="mb-3" />
            <VBtn color="primary" size="small" :loading="saving === 'profile'" @click="saveProfile">保存资料</VBtn>
          </VCol>
          <VCol cols="12" md="6">
            <div class="text-subtitle-2 mb-2">修改密码</div>
            <VTextField v-model="oldPassword" label="原密码" type="password" density="compact" variant="outlined" class="mb-2" />
            <VTextField v-model="newPassword" label="新密码（至少 8 位）" type="password" density="compact" variant="outlined" class="mb-2" />
            <VTextField v-model="confirmPassword" label="确认新密码" type="password" density="compact" variant="outlined" class="mb-3" />
            <VBtn color="primary" size="small" :loading="saving === 'password'" @click="savePassword">修改密码</VBtn>
          </VCol>
        </VRow>
      </VCardText>
    </VCard>

    <VDialog :model-value="!!confirmBackup" max-width="420" @update:model-value="confirmBackup = null">
      <VCard>
        <VCardTitle class="text-body-1">删除备份</VCardTitle>
        <VCardText>确定删除 <b>{{ confirmBackup?.name }}</b>？</VCardText>
        <VCardActions>
          <VSpacer />
          <VBtn variant="text" @click="confirmBackup = null">取消</VBtn>
          <VBtn color="error" @click="removeBackup">删除</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>
  </div>
</template>

<style scoped>
.settings-tabs {
  border-block-end: 1px solid rgba(var(--v-theme-on-surface), 0.08);
}
</style>
