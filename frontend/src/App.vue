<script lang="ts" setup>
/**
 * AmzPilot 应用根组件。
 *
 * 移植自 MoviePilot 的 App.vue（2026-12-09）：
 * 保留 VApp 容器、主题初始化、路由出口与全局提示，
 * 去掉影视业务专属的玻璃壁纸轮播 / PWA / 原生套壳 / 插件宿主。
 */
import { useTheme } from 'vuetify'
import { useAuthStore, useGlobalSettingsStore, useUserStore } from '@/stores'
import { readThemePreference, applyDocumentThemeChrome } from '@/utils/themePalette'
import '@/styles/themes/glass.scss'
import '@/styles/selection.scss'

const theme = useTheme()
const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const userStore = useUserStore()
const globalSettingsStore = useGlobalSettingsStore()

/** 明暗主题：跟随系统偏好，并同步到 <html> 的 data-theme（MP 的令牌体系依赖它） */
function applyTheme() {
  const preference = readThemePreference()
  theme.global.name.value = preference === 'dark' ? 'glass' : 'plain'
  applyDocumentThemeChrome(preference)
}

watch(
  () => route.fullPath,
  () => {
    // 路由切换后刷新用户与全局设置（登录态可能刚变化）
    if (authStore.token) {
      userStore.loadUser()
      globalSettingsStore.initialize()
    }
  },
  { immediate: true },
)

onMounted(() => {
  applyTheme()
})
</script>

<template>
  <VApp>
    <RouterView />
  </VApp>
</template>
