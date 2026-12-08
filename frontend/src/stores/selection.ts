/**
 * 选品库的状态仓库。
 *
 * 沿用 MoviePilot 的 Pinia 组织方式（stores/index.ts 统一导出），
 * 但只保留选品库需要的：认证、用户、全局设置。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { clearToken, getToken, login as apiLogin, setToken } from '@/api/amzpilot'
import { fetchCurrentUser, fetchSystem } from '@/api/selection'

// ---------------------------------------------------------------- 认证

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string>(getToken())
  const loggedIn = computed(() => !!token.value)

  function setAuthToken(value: string) {
    token.value = value
    setToken(value)
  }

  function logout() {
    token.value = ''
    clearToken()
  }

  async function login(name: string, password: string) {
    const value = await apiLogin(name, password)
    setAuthToken(value)
    return value
  }

  return { token, loggedIn, setAuthToken, logout, login }
})

// ---------------------------------------------------------------- 用户

export interface CurrentUser {
  id: number
  name: string
  email: string
  is_superuser: boolean
  is_active: boolean
  avatar: string
  permissions: Record<string, any>
  settings: Record<string, any>
  is_default_password?: boolean
}

export const useUserStore = defineStore('user', () => {
  const user = ref<CurrentUser | null>(null)
  const superUser = computed(() => user.value?.is_superuser === true)

  async function loadUser() {
    try {
      user.value = await fetchCurrentUser()
    } catch {
      user.value = null
    }
    return user.value
  }

  function reset() {
    user.value = null
  }

  return { user, superUser, loadUser, reset }
})

// ---------------------------------------------------------------- 全局设置

/**
 * 全局设置仓库。
 *
 * MP 的同名 store 用于存影视端的运行时开关（插件、AI 助手等）；
 * 这里存选品库的系统参数（代理、采集节奏、风控阈值等）。
 */
export const useGlobalSettingsStore = defineStore('globalSettings', () => {
  const data = ref<Record<string, any>>({})
  const initialized = ref(false)
  const loading = ref(false)

  async function initialize() {
    if (initialized.value || loading.value) return
    loading.value = true
    try {
      const result = await fetchSystem()
      data.value = result || {}
      initialized.value = true
    } catch (error) {
      console.error('[amzpilot] 加载系统参数失败', error)
    } finally {
      loading.value = false
    }
  }

  function get(key: string) {
    return data.value[key]
  }

  function setData(payload: Record<string, any>) {
    data.value = payload
    initialized.value = true
  }

  function reset() {
    data.value = {}
    initialized.value = false
    loading.value = false
  }

  return { data, initialized, loading, initialize, get, setData, reset }
})
