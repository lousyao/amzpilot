<script setup lang="ts">
/**
 * 榜单速览卡片 —— 显示最近采集到的商品。
 *
 * 排版沿用 MoviePilot 的 dashboard 卡片规范（VCard + 网格）。
 */
import { fetchRankings, type ProductItem } from '@/api/selection'

const items = ref<ProductItem[]>([])
const loading = ref(true)

const topItems = computed(() => items.value.slice(0, 8))

function formatPrice(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}

async function load() {
  loading.value = true
  try {
    items.value = (await fetchRankings({ limit: 8 })) || []
  } catch (error) {
    console.error('[dashboard] 加载榜单失败', error)
  } finally {
    loading.value = false
  }
}

onMounted(load)
onActivated(load)
</script>

<template>
  <VCard class="dashboard-grid-fill" :loading="loading">
    <VCardItem class="pb-2">
      <VCardTitle>榜单速览</VCardTitle>
      <VCardSubtitle>按排名升序</VCardSubtitle>
    </VCardItem>
    <VCardText>
      <VList v-if="topItems.length" density="compact" lines="two">
        <VListItem
          v-for="item in topItems"
          :key="item.asin"
          :to="`/rankings?asin=${item.asin}`"
          rounded="lg"
        >
          <template #prepend>
            <div class="d-flex align-center justify-center mr-3 dashboard-rank-badge">
              {{ item.rank ?? '—' }}
            </div>
          </template>
          <VListItemTitle class="text-truncate">
            {{ item.title || item.asin }}
          </VListItemTitle>
          <VListItemSubtitle>
            <span v-if="item.sales_30d">近30天 {{ item.sales_30d }} 件</span>
            <span v-else-if="item.est_sales_30d">销量估算 {{ item.est_sales_30d }} 件</span>
            <span v-else>销量待积累</span>
          </VListItemSubtitle>
          <template #append>
            <span class="font-weight-bold num text-primary">{{ formatPrice(item.price) }}</span>
          </template>
        </VListItem>
      </VList>
      <div v-else class="text-center text-medium-emphasis py-6">
        暂无数据，点右上角「立即采集」抓取榜单
      </div>
    </VCardText>
  </VCard>
</template>
