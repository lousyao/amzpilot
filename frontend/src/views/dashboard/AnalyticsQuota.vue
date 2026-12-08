<script setup lang="ts">
/**
 * 今日请求配额卡片。
 *
 * 排版沿用 MoviePilot 的 dashboard-summary-card 规范；
 * 数据来自 /status 的 guard 段（防风控配额）。
 */
import { fetchStatus } from '@/api/selection'

const status = ref<Record<string, any>>({})
const loading = ref(true)

const guard = computed(() => status.value.guard || {})
const used = computed(() => Number(guard.value.daily_used || 0))
const budget = computed(() => Number(guard.value.daily_budget || 120))
const percent = computed(() => (budget.value ? Math.min(100, Math.round((used.value / budget.value) * 100)) : 0))
const inCooldown = computed(() => guard.value.in_cooldown === true)
const cooldownUntil = computed(() => guard.value.cooldown_until || '')

const barColor = computed(() => {
  if (inCooldown.value) return 'error'
  if (percent.value >= 90) return 'error'
  if (percent.value >= 60) return 'warning'
  return 'success'
})

async function load() {
  loading.value = true
  try {
    status.value = (await fetchStatus()) || {}
  } catch (error) {
    console.error('[dashboard] 加载配额失败', error)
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
      <VCardTitle>今日请求配额</VCardTitle>
    </VCardItem>
    <VCardText class="dashboard-summary-content">
      <div class="d-flex align-baseline justify-space-between mb-2">
        <span class="text-h5 font-weight-bold num">{{ used }}</span>
        <span class="text-caption text-medium-emphasis num">/ {{ budget }}</span>
      </div>
      <VProgressLinear
        :model-value="percent"
        :color="barColor"
        height="8"
        rounded
      />
      <div class="text-caption mt-2 text-medium-emphasis">
        <template v-if="inCooldown">
          风控冷却中{{ cooldownUntil ? `（至 ${cooldownUntil}）` : '' }}
        </template>
        <template v-else>已使用 {{ percent }}%</template>
      </div>
    </VCardText>
  </VCard>
</template>
