<script setup lang="ts">
/**
 * 选品库 —— 用户自选跟进清单。
 */
import {
  deleteWatchItem,
  fetchWatchlist,
  fetchWatchlistStats,
  updateWatchItem,
  type WatchItem,
} from '@/api/selection'

const items = ref<WatchItem[]>([])
const stats = ref<Record<string, number>>({})
const loading = ref(true)
const statusFilter = ref('')
const sourceFilter = ref('')
const keyword = ref('')

const STATUS_LABELS: Record<string, string> = {
  new: '新建',
  tracking: '跟踪中',
  shortlisted: '已入选',
  rejected: '已排除',
}

const SOURCE_LABELS: Record<string, string> = {
  ranking: '榜单',
  browser: '浏览',
  manual: '手动',
}

async function load() {
  loading.value = true
  try {
    // 🔴 后端集合接口直接返回数组（统计另走 /watchlist/stats）
    items.value = ((await fetchWatchlist({
      status: statusFilter.value || undefined,
      source: sourceFilter.value || undefined,
      keyword: keyword.value || undefined,
    })) || []) as WatchItem[]
    stats.value = (await fetchWatchlistStats()) || {}
  } catch (error) {
    console.error('[watchlist] 加载失败', error)
  } finally {
    loading.value = false
  }
}

async function changeStatus(item: WatchItem, status: string) {
  try {
    await updateWatchItem(item.id, { status })
    await load()
  } catch (error) {
    console.error('[watchlist] 改状态失败', error)
  }
}

async function remove(item: WatchItem) {
  try {
    await deleteWatchItem(item.id)
    await load()
  } catch (error) {
    console.error('[watchlist] 删除失败', error)
  }
}

onMounted(load)
onActivated(load)
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">选品库</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          共 {{ stats.total ?? 0 }} 条 · 新建 {{ stats.new ?? 0 }} · 跟踪中 {{ stats.tracking ?? 0 }} · 已入选 {{ stats.shortlisted ?? 0 }}
        </p>
      </div>
      <div class="d-flex ga-2 align-center">
        <VSelect
          v-model="statusFilter"
          :items="[{ title: '全部状态', value: '' }, ...Object.entries(STATUS_LABELS).map(([value, title]) => ({ title, value }))]"
          density="compact" hide-details style="min-width: 9rem" @update:model-value="load"
        />
        <VSelect
          v-model="sourceFilter"
          :items="[{ title: '全部来源', value: '' }, ...Object.entries(SOURCE_LABELS).map(([value, title]) => ({ title, value }))]"
          density="compact" hide-details style="min-width: 8rem" @update:model-value="load"
        />
        <VTextField v-model="keyword" density="compact" hide-details placeholder="搜索" style="min-width: 10rem" clearable @keyup.enter="load" />
        <VBtn variant="text" size="small" @click="load">刷新</VBtn>
      </div>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VTable v-if="items.length" density="compact" hover>
      <thead>
        <tr>
          <th>商品</th>
          <th>来源</th>
          <th class="text-right">价格</th>
          <th>状态</th>
          <th class="text-right">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in items" :key="item.id">
          <td>
            <div class="d-flex align-center ga-3">
              <VAvatar rounded size="36" :image="item.image_url" />
              <div>
                <div class="text-body-2">{{ item.title || item.asin }}</div>
                <div class="text-caption text-medium-emphasis">{{ item.asin }} · {{ item.category_name }}</div>
              </div>
            </div>
          </td>
          <td><VChip size="x-small" variant="tonal">{{ SOURCE_LABELS[item.source] || item.source }}</VChip></td>
          <td class="text-right num">{{ item.price != null ? `$${item.price.toFixed(2)}` : '—' }}</td>
          <td>
            <VChip size="x-small" variant="tonal" :color="item.status === 'shortlisted' ? 'success' : item.status === 'rejected' ? 'error' : 'default'">
              {{ STATUS_LABELS[item.status] || item.status }}
            </VChip>
          </td>
          <td class="text-right">
            <VBtn size="x-small" variant="text" @click="changeStatus(item, item.status === 'new' ? 'tracking' : 'shortlisted')">
              {{ item.status === 'new' ? '跟踪' : '入选' }}
            </VBtn>
            <VBtn size="x-small" variant="text" color="error" @click="remove(item)">删除</VBtn>
          </td>
        </tr>
      </tbody>
    </VTable>

    <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">
      <VIcon icon="mdi-bookmark-multiple-outline" size="64" class="mb-4" />
      <div class="text-h6 mb-1">选品库为空</div>
      <div class="text-body-2">在榜单页点「加入选品库」把商品加进来</div>
    </div>
  </div>
</template>
