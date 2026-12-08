<script lang="ts" setup>
/**
 * AmzPilot 主布局。
 *
 * 移植自 MoviePilot 的 DefaultLayout.vue（2026-12-09）：
 * 保留【排版骨架】—— VerticalNavLayout + 顶栏 + 内容区 + Footer，
 * 去掉影视业务组件（插件商店 / 媒体源 / AI 助手 / 通知中心 / 快捷入口）。
 *
 * 导航菜单来自 @/router/selection-menu（选品库自己的菜单）。
 */
import VerticalNavLayout from '@layouts/components/VerticalNavLayout.vue'
import VerticalNavLink from '@layouts/components/VerticalNavLink.vue'
import VerticalNavSectionTitle from '@layouts/components/VerticalNavSectionTitle.vue'
import { getNavMenus } from '@/router/selection-menu'
import { useUserStore } from '@/stores'
import { triggerRun } from '@/api/selection'

const userStore = useUserStore()
const menus = getNavMenus()

/** 顶栏状态 */
const running = ref(false)
const triggering = ref(false)

async function runNow() {
  triggering.value = true
  try {
    await triggerRun()
  } catch (error) {
    console.error('[layout] 触发采集失败', error)
  } finally {
    triggering.value = false
  }
}
</script>

<template>
  <VerticalNavLayout>
    <!-- 👉 Navbar -->
    <template #navbar="{ toggleVerticalOverlayNavActive }">
      <div class="theme-navbar-row d-flex h-16 align-center mx-1">
        <VBtn
          class="ms-n2 d-md-none"
          icon="mdi-menu"
          variant="text"
          @click="toggleVerticalOverlayNavActive(true)"
        />
        <VSpacer />
        <div class="theme-navbar-actions d-flex align-center ga-1">
          <VChip
            size="small"
            variant="tonal"
            :color="running ? 'warning' : 'success'"
            class="mr-1"
          >
            {{ running ? '采集中' : '就绪' }}
          </VChip>
          <VBtn
            color="primary"
            size="small"
            :loading="triggering"
            prepend-icon="mdi-refresh"
            @click="runNow"
          >
            立即采集
          </VBtn>
        </div>
      </div>
    </template>

    <!-- 👉 Nav Items（垂直导航内容） -->
    <template #vertical-nav-content>
      <!-- 🔴 MP 的 VerticalNavLink 只接受 item prop（见 @layouts/components/VerticalNavLink.vue）。
           之前散传 to/title/icon → 链接为空 → 侧栏菜单全是空的。照抄 MP 的 :item="item"。 -->
      <VerticalNavSectionTitle>选品</VerticalNavSectionTitle>
      <template v-for="item in menus" :key="item.to">
        <VerticalNavSectionTitle v-if="item.header">{{ item.header }}</VerticalNavSectionTitle>
        <VerticalNavLink :item="item" />
      </template>
    </template>

    <!-- 👉 Page Content -->
    <div class="main-content-wrapper">
      <slot />
    </div>
  </VerticalNavLayout>
</template>
