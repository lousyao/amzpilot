<script setup lang="ts">
/**
 * 走势分析 —— 单品的排名/价格/销量历史。
 */
import { fetchRankings, fetchTrend, type ProductItem } from '@/api/selection'

const items = ref<ProductItem[]>([])
const selected = ref<string>('')
const trend = ref<Record<string, any>>({})
const loading = ref(false)

const points = computed<any[]>(() => trend.value.points || [])

/** 简易折线图坐标（不用图表库，保持依赖轻量） */
const chart = computed(() => {
  const list = points.value
  if (list.length < 2) return null
  const width = 100
  const height = 40
  const ranks = list.map((p: any) => p.rank).filter((r: any) => r != null)
  if (!ranks.length) return null
  const min = Math.min(...ranks)
  const max = Math.max(...ranks)
  const span = max - min || 1
  const coords = list
    .map((p: any, i: number) => {
      if (p.rank == null) return null
      const x = (i / (list.length - 1)) * width
      const y = height - ((p.rank - min) / span) * height
      return `${x.toFixed(2)},${y.toFixed(2)}`
    })
    .filter(Boolean)
  return { points: coords.join(' '), width, height, min, max }
})

async function loadList() {
  try {
    items.value = (await fetchRankings({ limit: 100 })) || []
    if (!selected.value && items.value.length) selected.value = items.value[0].asin
  } catch (error) {
    console.error('[trends] 加载列表失败', error)
  }
}

async function loadTrend() {
  if (!selected.value) return
  loading.value = true
  try {
    trend.value = (await fetchTrend(selected.value)) || {}
  } catch (error) {
    console.error('[trends] 加载走势失败', error)
  } finally {
    loading.value = false
  }
}

watch(selected, loadTrend)

onMounted(async () => {
  await loadList()
  await loadTrend()
})
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">走势分析</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">数据来自数据库历史快照序列</p>
      </div>
      <VAutocomplete
        v-model="selected"
        :items="items"
        :item-title="(i: any) => i.title || i.asin"
        return-object="false"
        density="compact"
        hide-details
        style="min-width: 20rem"
        prepend-inner-icon="mdi-magnify"
      />
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VRow v-if="points.length">
      <VCol cols="12" md="8">
        <VCard>
          <VCardItem>
            <VCardTitle>排名走势</VCardTitle>
            <VCardSubtitle>数值越低越靠前</VCardSubtitle>
          </VCardItem>
          <VCardText>
            <svg v-if="chart" viewBox="0 0 100 40" preserveAspectRatio="none" style="width: 100%; height: 220px">
              <polyline
                :points="chart.points"
                fill="none"
                stroke="rgb(var(--v-theme-primary))"
                stroke-width="0.6"
                vector-effect="non-scaling-stroke"
                stroke-linejoin="round"
                stroke-linecap="round"
              />
            </svg>
            <div v-else class="text-center text-medium-emphasis py-8">历史数据不足（至少需要两次采样）</div>
          </VCardText>
        </VCard>
      </VCol>

      <VCol cols="12" md="4">
        <VCard>
          <VCardItem><VCardTitle>关键指标</VCardTitle></VCardItem>
          <VCardText>
            <div class="stat-tile mb-3">
              <div class="stat-tile__label">趋势</div>
              <div class="stat-tile__value">{{ trend.trend || '—' }}</div>
            </div>
            <div class="stat-tile mb-3">
              <div class="stat-tile__label">采样次数</div>
              <div class="stat-tile__value num">{{ trend.appearances ?? 0 }}</div>
            </div>
            <div class="stat-tile mb-3">
              <div class="stat-tile__label">估算月销</div>
              <div class="stat-tile__value num">{{ trend.est_sales_30d ?? '—' }}</div>
            </div>
            <div class="stat-tile">
              <div class="stat-tile__label">销量来源</div>
              <div class="stat-tile__value">{{ trend.sales_source || 'none' }}</div>
            </div>
          </VCardText>
        </VCard>
      </VCol>
    </VRow>

    <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">
      <VIcon icon="mdi-chart-line" size="64" class="mb-4" />
      <div class="text-h6 mb-1">暂无历史数据</div>
      <div class="text-body-2">多次采集后这里会显示走势曲线</div>
    </div>
  </div>
</template>
