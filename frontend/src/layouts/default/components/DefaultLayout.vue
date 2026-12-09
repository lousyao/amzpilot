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
import { useDisplay } from 'vuetify'

const userStore = useUserStore()
const menus = getNavMenus()

/**
 * 窄屏（< lg，MP 在这个宽度下把侧栏改成抽屉）必须给一个入口按钮。
 * 🔴 之前用 d-md-none：在 960~1279px 区间 Vuetify 既不显示侧栏也不显示按钮，
 *    整个菜单完全没法打开。
 */
const { mdAndDown } = useDisplay()

/**
 * 菜单按 header 分组成段落。
 *
 * 🔴 VerticalNavSectionTitle 必须要 item 对象（内部读 item.heading）。
 *    之前直接塞文本 children → item 为 undefined → 控制台报
 *    "Cannot read properties of undefined (reading 'heading')"，段落标题也渲染不出来。
 */
const menuGroups = computed(() => {
  const groups: Array<{ heading: string; items: typeof menus }> = []
  for (const item of menus) {
    const heading = item.header || ''
    const last = groups[groups.length - 1]
    if (last && last.heading === heading) last.items.push(item)
    else groups.push({ heading, items: [item] })
  }
  return groups
})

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
    <!-- 🔴 自定义侧栏 logo —— 覆盖 MP 的 MOVIEPILOTv3 header -->
    <template #vertical-nav-header>
      <RouterLink to="/dashboard" class="d-flex align-center ga-2 pa-4 text-decoration-none" style="color: inherit">
        <img src="/logo.svg" alt="AmzPilot" width="36" height="36" />
        <span class="text-h6 font-weight-bold">AmzPilot</span>
      </RouterLink>
    </template>

    <!-- 👉 Navbar -->
    <template #navbar="{ toggleVerticalOverlayNavActive }">
      <div class="theme-navbar-row d-flex h-16 align-center mx-1">
        <VBtn
          v-if="mdAndDown"
          class="ms-n2"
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
      <template v-for="(group, gi) in menuGroups" :key="gi">
        <VerticalNavSectionTitle v-if="group.heading" :item="{ heading: group.heading }" />
        <VerticalNavLink v-for="item in group.items" :key="item.to" :item="item" />
      </template>
    </template>

    <!-- 👉 Page Content -->
    <div class="main-content-wrapper">
      <slot />
    </div>
  </VerticalNavLayout>
</template>

<style lang="scss">
/* 顶栏高度与内容区留白
   ------------------------------------------------------------------
   🔴 玻璃主题在桌面宽度下按 --layout-navbar-block-size 计算 .layout-page-content
      的 padding-block-start，实测算出 0 → 页面标题被顶栏压住、右上角操作与
      「立即采集」按钮重叠（2026-12-09 1600px 实测）。
   这里直接固定顶栏高度 = 我们的 h-16 顶栏，并保证内容区至少让出一个顶栏。 */
.layout-wrapper.layout-nav-type-vertical:not(.layout-horizontal-nav-active) {
  --layout-navbar-block-size: calc(env(safe-area-inset-top, 0px) + 4rem);

  .layout-navbar .navbar-content-container {
    block-size: 100%;
  }

  .layout-page-content {
    padding-block-start: calc(var(--layout-navbar-block-size) + 1.25rem) !important;
  }
}
</style>
