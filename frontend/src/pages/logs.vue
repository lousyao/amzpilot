<script setup lang="ts">
/**
 * 运行日志 —— SSE 实时推送。
 */
import { getToken } from '@/api/amzpilot'
import { clearLogs, fetchLogs } from '@/api/selection'

interface LogEntry {
  time?: string
  level?: string
  message?: string
}

const entries = ref<LogEntry[]>([])
const levelFilter = ref('')
const keyword = ref('')
const follow = ref(true)
const connected = ref(false)
let source: EventSource | null = null

const visible = computed(() =>
  entries.value.filter((e) => {
    if (levelFilter.value && (e.level || '') !== levelFilter.value) return false
    const kw = keyword.value.trim().toLowerCase()
    if (kw && !(e.message || '').toLowerCase().includes(kw)) return false
    return true
  }),
)

function keyOf(e: LogEntry) {
  return `${(e as any).ts || e.time}|${(e as any).source || ''}|${e.message}`
}

/** 追加并去重：SSE 回放与历史接口可能给到同一条日志 */
function append(list: LogEntry[]) {
  const seen = new Set(entries.value.map(keyOf))
  for (const e of list) {
    const k = keyOf(e)
    if (seen.has(k)) continue
    seen.add(k)
    entries.value.push(e)
  }
  if (entries.value.length > 2000) entries.value.splice(0, entries.value.length - 2000)
}

function connect() {
  source?.close()
  // 🔴 EventSource 不能带 Authorization 头，鉴权中间件支持 ?token=
  //    不带就会 401，页面永远显示「未连接」。
  const token = getToken()
  // 历史已由 fetchLogs 拉过，这里 limit=0 只订阅增量，避免同一条日志出现两遍
  const url = `/api/v1/logging?limit=0${token ? `&token=${encodeURIComponent(token)}` : ''}`
  source = new EventSource(url)
  source.onopen = () => { connected.value = true }
  source.onmessage = (event) => {
    try {
      const payload = JSON.parse(event.data)
      append([payload])
      if (follow.value) {
        nextTick(() => {
          const el = document.querySelector('.log-panel')
          if (el) el.scrollTop = el.scrollHeight
        })
      }
    } catch { /* 忽略非 JSON 行 */ }
  }
  source.onerror = () => { connected.value = false }
}

async function load() {
  try {
    entries.value = []
    append((await fetchLogs(300)) || [])
  } catch (error) {
    console.error('[logs] 加载失败', error)
  }
}

async function clear() {
  try {
    await clearLogs()
    entries.value = []
  } catch (error) {
    console.error('[logs] 清空失败', error)
  }
}

onMounted(async () => {
  await load()
  connect()
})

onBeforeUnmount(() => source?.close())
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">运行日志</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          {{ visible.length }} 条 · {{ connected ? '已连接' : '未连接' }}
        </p>
      </div>
      <div class="d-flex ga-2 align-center">
        <VCheckbox v-model="follow" label="自动滚动" density="compact" hide-details />
        <VSelect
          v-model="levelFilter"
          :items="['INFO', 'WARN', 'ERROR', 'DEBUG']"
          density="compact" hide-details style="min-width: 8rem" clearable placeholder="级别"
        />
        <VTextField v-model="keyword" density="compact" hide-details placeholder="过滤关键字" style="min-width: 12rem" clearable />
        <VBtn variant="text" size="small" @click="clear">清空</VBtn>
      </div>
    </div>

    <VCard>
      <VCardText>
        <div class="log-panel">
          <div v-for="(entry, index) in visible" :key="index" class="log-row" :class="`log-row--${entry.level}`">
            <span class="log-row__time">{{ entry.time }}</span>
            <span class="log-row__level" :class="`log-row__level--${entry.level}`">{{ entry.level }}</span>
            <span class="log-row__msg">{{ entry.message }}</span>
          </div>
          <div v-if="!visible.length" class="text-center text-medium-emphasis py-8">暂无日志</div>
        </div>
      </VCardText>
    </VCard>
  </div>
</template>
