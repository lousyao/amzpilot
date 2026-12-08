import { createPinia } from 'pinia'
import piniaPluginPersistedstate from 'pinia-plugin-persistedstate'

// 创建 Pinia 实例
const pinia = createPinia()

// 使用持久化插件
pinia.use(piniaPluginPersistedstate)

export default pinia

// 选品库的状态仓库（认证 / 用户 / 全局设置）
import { useAuthStore, useUserStore, useGlobalSettingsStore } from './selection'

export { useAuthStore, useUserStore, useGlobalSettingsStore }
