/**
 * AmzPilot API 客户端。
 *
 * 沿用 MoviePilot 的 axios 实例与鉴权约定（Bearer Token），
 * 但只保留选品库用到的接口。
 */
import axios from 'axios'

export interface ApiResponse<T = any> {
  success: boolean
  message: string
  data: T
}

const TOKEN_KEY = 'amzpilot_token'

/** 读取本地令牌（登录后写入 localStorage）。 */
export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}

/** 保存令牌。 */
export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token)
}

/** 清除令牌。 */
export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}

const instance = axios.create({
  baseURL: '/api/v1',
  timeout: 120000,
})

instance.interceptors.request.use(config => {
  const token = getToken()
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

instance.interceptors.response.use(
  response => response.data,
  error => {
    // 401 → 令牌失效，回登录页
    if (error.response?.status === 401) {
      clearToken()
      if (!location.hash.startsWith('#/login')) {
        location.hash = '#/login'
      }
    }
    const message =
      error.response?.data?.message ||
      error.response?.data?.detail ||
      error.message ||
      '请求失败'
    return Promise.reject(new Error(message))
  },
)

/** GET 请求（自动解包 data 字段）。 */
export async function apiGet<T = any>(url: string, params?: any): Promise<T> {
  const res: ApiResponse<T> = await instance.get(url, { params })
  if (!res.success) throw new Error(res.message || '请求失败')
  return res.data
}

/** POST 请求。 */
export async function apiPost<T = any>(url: string, payload?: any): Promise<T> {
  const res: ApiResponse<T> = await instance.post(url, payload)
  if (!res.success) throw new Error(res.message || '请求失败')
  return res.data
}

/** PUT 请求。 */
export async function apiPut<T = any>(url: string, payload?: any): Promise<T> {
  const res: ApiResponse<T> = await instance.put(url, payload)
  if (!res.success) throw new Error(res.message || '请求失败')
  return res.data
}

/** DELETE 请求。 */
export async function apiDelete<T = any>(url: string): Promise<T> {
  const res: ApiResponse<T> = await instance.delete(url)
  if (!res.success) throw new Error(res.message || '请求失败')
  return res.data
}

/** PATCH 请求。 */
export async function apiPatch<T = any>(url: string, payload?: any): Promise<T> {
  const res: ApiResponse<T> = await instance.patch(url, payload)
  if (!res.success) throw new Error(res.message || '请求失败')
  return res.data
}

/** 登录：返回令牌并保存。 */
export async function login(name: string, password: string): Promise<string> {
  const res: ApiResponse<{ token: string }> = await instance.post('/auth/login', {
    name,
    password,
  })
  if (!res.success) throw new Error(res.message || '登录失败')
  setToken(res.data.token)
  return res.data.token
}

export default instance
