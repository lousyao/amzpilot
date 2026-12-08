<script setup lang="ts">
/**
 * 选品库仪表盘。
 *
 * 排版沿用 MoviePilot 的 dashboard：GridStack 拖拽网格 + 可持久化的卡片布局，
 * 卡片内容换成选品库自己的统计。
 */
import { defineAsyncComponent } from 'vue'
import { GridStack } from 'gridstack'
import type { GridStackNode } from 'gridstack'
import 'gridstack/dist/gridstack.min.css'

const dashboardGrid = ref<HTMLElement | null>(null)
let grid: GridStack | null = null

const LAYOUT_KEY = 'AMZPILOT_DASHBOARD_LAYOUT'

/** 卡片定义：id / 标题 / 列宽 / 行高 / 组件 */
const CARDS = [
  { id: 'selection', x: 0, y: 0, w: 6, h: 4, comp: defineAsyncComponent(() => import('@/views/dashboard/AnalyticsSelection.vue')) },
  { id: 'quota', x: 6, y: 0, w: 6, h: 4, comp: defineAsyncComponent(() => import('@/views/dashboard/AnalyticsQuota.vue')) },
  { id: 'rankings', x: 0, y: 4, w: 8, h: 9, comp: defineAsyncComponent(() => import('@/views/dashboard/DashboardRankings.vue')) },
  { id: 'runs', x: 8, y: 4, w: 4, h: 9, comp: defineAsyncComponent(() => import('@/views/dashboard/DashboardRuns.vue')) },
]

/** 拖拽后把布局存到 localStorage */
function saveLayout() {
  if (!grid) return
  const layout: Record<string, any> = {}
  grid.engine.nodes.forEach((node: GridStackNode) => {
    layout[String(node.id)] = { x: node.x, y: node.y, w: node.w, h: node.h }
  })
  localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout))
}

function loadLayout(): Record<string, any> {
  try {
    return JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}')
  } catch {
    return {}
  }
}

function resetLayout() {
  localStorage.removeItem(LAYOUT_KEY)
  location.reload()
}

onMounted(async () => {
  if (!dashboardGrid.value) return
  const saved = loadLayout()
  grid = GridStack.init(
    {
      column: 12,
      cellHeight: 72,
      margin: 8,
      float: true,
      handle: '.dashboard-grid-drag-handle',
      cancel: 'input,textarea,button,select,option,a',
    },
    dashboardGrid.value,
  )
  grid.on('change', saveLayout)
  grid.on('resizestop', saveLayout)

  // 应用保存的布局
  if (Object.keys(saved).length) {
    await nextTick()
    grid.batchUpdate()
    CARDS.forEach((card) => {
      const node = grid?.engine.nodes.find((n) => String(n.id) === card.id)
      const s = saved[card.id]
      if (node && s) {
        node.x = s.x
        node.y = s.y
        node.w = s.w
        node.h = s.h
        grid?.update(node)
      }
    })
    grid.batchUpdate(false)
  }
})

onBeforeUnmount(() => {
  grid?.destroy(false)
  grid = null
})
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">仪表盘</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">选品库运行概览</p>
      </div>
      <VBtn variant="text" size="small" @click="resetLayout">重置布局</VBtn>
    </div>

    <div ref="dashboardGrid" class="dashboard-grid gs-container">
      <div
        v-for="card in CARDS"
        :key="card.id"
        class="dashboard-grid-item"
        :gs-id="card.id"
        :gs-x="card.x"
        :gs-y="card.y"
        :gs-w="card.w"
        :gs-h="card.h"
      >
        <div class="dashboard-grid-item-content">
          <component :is="card.comp" />
        </div>
      </div>
    </div>
  </div>
</template>
