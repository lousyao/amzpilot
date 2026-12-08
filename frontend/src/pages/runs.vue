<script setup lang="ts">
/**
 * 运行记录。
 */
import { fetchRuns, triggerRun, type RunOut } from '@/api/selection'

const runs = ref<RunOut[]>([])
const loading = ref(true)
const triggering = ref(false)

const statusColor: Record<string, string> = {
  success: 'success',
  running: 'warning',
  failed: 'error',
  skipped: 'default',
}

const statusText: Record<string, string> = {
  success: '成功',
  running: '运行中',
  failed: '失败',
  skipped: '跳过',
}

async function load() {
  loading.value = true
  try {
    runs.value = (await fetchRuns(50)) || []
  } catch (error) {
    console.error('[runs] 加载失败', error)
  } finally {
    loading.value = false
  }
}

async function trigger() {
  triggering.value = true
  try {
    await triggerRun()
    setTimeout(load, 2000)
  } catch (error) {
    console.error('[runs] 触发失败', error)
  } finally {
    triggering.value = false
  }
}

function formatTime(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

onMounted(load)
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">运行记录</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">共 {{ runs.length }} 条</p>
      </div>
      <VBtn color="primary" size="small" :loading="triggering" @click="trigger">立即采集</VBtn>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VTable v-if="runs.length" density="compact" hover>
      <thead>
        <tr>
          <th>开始</th>
          <th>结束</th>
          <th>状态</th>
          <th>触发</th>
          <th class="text-right">类目</th>
          <th class="text-right">商品</th>
          <th>消息</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="run in runs" :key="run.id">
          <td class="text-body-2 num">{{ formatTime(run.started_at) }}</td>
          <td class="text-body-2 num">{{ formatTime(run.finished_at) }}</td>
          <td>
            <VChip size="x-small" variant="tonal" :color="statusColor[run.status] || 'default'">
              {{ statusText[run.status] || run.status }}
            </VChip>
          </td>
          <td class="text-body-2">{{ run.trigger }}</td>
          <td class="text-right num">{{ run.categories_ok }}/{{ run.categories_total }}</td>
          <td class="text-right num">{{ run.items_total }}</td>
          <td class="text-body-2 text-medium-emphasis">{{ run.message }}</td>
        </tr>
      </tbody>
    </VTable>

    <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">暂无运行记录</div>
  </div>
</template>
