<script setup lang="ts">
/**
 * 优选清单 —— 规则引擎的排序结果。
 */
import { fetchSelection, type ProductItem } from '@/api/selection'

const items = ref<ProductItem[]>([])
const rejected = ref<any[]>([])
const stats = ref<Record<string, any>>({})
const loading = ref(true)

async function load() {
  loading.value = true
  try {
    const result = await fetchSelection({ limit: 60 })
    items.value = result.items || []
    rejected.value = result.rejected || []
    stats.value = result.stats || {}
  } catch (error) {
    console.error('[shortlist] 加载失败', error)
  } finally {
    loading.value = false
  }
}

onMounted(load)
onActivated(load)
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">优选清单</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          扫描 {{ stats.total_scanned ?? 0 }} · 通过 {{ stats.passed ?? 0 }} · 剔除 {{ stats.rejected ?? 0 }}
        </p>
      </div>
      <VBtn variant="text" size="small" @click="load">刷新</VBtn>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VTable v-if="items.length" density="compact" hover>
      <thead>
        <tr>
          <th>商品</th>
          <th class="text-right">得分</th>
          <th class="text-right">价格</th>
          <th class="text-right">销量</th>
          <th>趋势</th>
          <th class="text-right">毛利</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in items" :key="item.asin">
          <td>
            <div class="d-flex align-center ga-3">
              <VAvatar rounded size="40" :image="item.image_url" />
              <div class="text-truncate" style="max-width: 26rem">
                <div class="text-body-2 text-truncate">{{ item.title || item.asin }}</div>
                <div class="text-caption text-medium-emphasis">{{ item.asin }}</div>
              </div>
            </div>
          </td>
          <td class="text-right">
            <VChip size="small" color="primary" variant="tonal" class="num">{{ item.score?.toFixed(1) }}</VChip>
          </td>
          <td class="text-right num">{{ item.price != null ? `$${item.price.toFixed(2)}` : '—' }}</td>
          <td class="text-right num">{{ item.sales_30d ?? item.est_sales_30d ?? '—' }}</td>
          <td>
            <VChip v-if="item.trend" size="x-small" variant="tonal" :color="item.trend === 'rising' ? 'success' : item.trend === 'falling' ? 'error' : 'default'">
              {{ item.trend }}
            </VChip>
          </td>
          <td class="text-right num">{{ item.gross_margin != null ? `${item.gross_margin.toFixed(0)}%` : '—' }}</td>
        </tr>
      </tbody>
    </VTable>

    <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">
      <VIcon icon="mdi-star-outline" size="64" class="mb-4" />
      <div class="text-h6 mb-1">暂无优选结果</div>
      <div class="text-body-2">先采集榜单，再回到这里查看规则优选结果</div>
    </div>
  </div>
</template>
