<script setup lang="ts">
/**
 * 最近采集记录卡片。
 */
import { fetchRuns, type RunOut } from '@/api/selection'

const runs = ref<RunOut[]>([])
const loading = ref(true)

const statusColor: Record<string, string> = {
  success: 'success',
  running: 'warning',
  failed: 'error',
  skipped: 'medium-emphasis',
}

async function load() {
  loading.value = true
  try {
    runs.value = (await fetchRuns(8)) || []
  } catch (error) {
    console.error('[dashboard] 加载运行记录失败', error)
  } finally {
    loading.value = false
  }
}

function formatTime(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

onMounted(load)
onActivated(load)
</script>

<template>
  <VCard class="dashboard-grid-fill" :loading="loading">
    <VCardItem class="pb-2">
      <VCardTitle>最近采集</VCardTitle>
    </VCardItem>
    <VCardText>
      <VList v-if="runs.length" density="compact">
        <VListItem v-for="run in runs" :key="run.id" rounded="lg">
          <template #prepend>
            <VChip :color="statusColor[run.status] || 'default'" size="x-small" variant="tonal">
              {{ run.status }}
            </VChip>
          </template>
          <VListItemTitle class="text-body-2">
            {{ run.categories_ok }}/{{ run.categories_total }} 类目 · {{ run.items_total }} 条
          </VListItemTitle>
          <VListItemSubtitle>{{ formatTime(run.started_at) }}</VListItemSubtitle>
        </VListItem>
      </VList>
      <div v-else class="text-center text-medium-emphasis py-6">暂无运行记录</div>
    </VCardText>
  </VCard>
</template>
