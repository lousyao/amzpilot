<script setup lang="ts">
/**
 * 选品库仪表盘 —— 统计概览卡片。
 *
 * 排版沿用 MoviePilot 的 dashboard-summary-card 规范
 * （VCard + VCardItem 标题 + VCardText 内容 + 动画数字），
 * 统计内容换成选品库自己的指标。
 */
import { fetchStats, fetchStatus } from '@/api/selection'

const stats = ref<Record<string, any>>({})
const status = ref<Record<string, any>>({})
const loading = ref(true)

const guard = computed(() => status.value.guard || {})
const dailyUsed = computed(() => Number(guard.value.daily_used || 0))
const dailyBudget = computed(() => Number(guard.value.daily_budget || 120))
const quotaPercent = computed(() =>
  dailyBudget.value ? Math.min(100, Math.round((dailyUsed.value / dailyBudget.value) * 100)) : 0,
)

const products = computed(() => Number(stats.value.products || 0))
const shortlisted = computed(() => Number(stats.value.shortlisted || 0))
const rejected = computed(() => Number(stats.value.rejected || 0))
const snapshots = computed(() => Number(stats.value.snapshots || 0))

const running = computed(() => status.value.running === true)
const inCooldown = computed(() => guard.value.in_cooldown === true)
const cooldownUntil = computed(() => guard.value.cooldown_until || '')

async function load() {
  loading.value = true
  try {
    const [s, st] = await Promise.all([fetchStats(), fetchStatus()])
    stats.value = s || {}
    status.value = st || {}
  } catch (error) {
    console.error('[dashboard] 加载统计失败', error)
  } finally {
    loading.value = false
  }
}

onMounted(load)
onActivated(load)
</script>

<template>
  <VCard class="dashboard-summary-card dashboard-grid-fill" :loading="loading">
    <VCardItem class="pb-2">
      <VCardTitle>选品库总览</VCardTitle>
    </VCardItem>
    <VCardText class="dashboard-summary-content">
      <div class="d-flex flex-wrap ga-4">
        <div class="flex-grow-1">
          <div class="text-caption text-medium-emphasis">在库商品</div>
          <div class="text-h4 font-weight-bold num">{{ products }}</div>
        </div>
        <div class="flex-grow-1">
          <div class="text-caption text-medium-emphasis">已优选</div>
          <div class="text-h4 font-weight-bold num text-success">{{ shortlisted }}</div>
        </div>
        <div class="flex-grow-1">
          <div class="text-caption text-medium-emphasis">已排除</div>
          <div class="text-h4 font-weight-bold num text-medium-emphasis">{{ rejected }}</div>
        </div>
        <div class="flex-grow-1">
          <div class="text-caption text-medium-emphasis">历史采样</div>
          <div class="text-h4 font-weight-bold num text-primary">{{ snapshots }}</div>
        </div>
      </div>
    </VCardText>
  </VCard>
</template>
