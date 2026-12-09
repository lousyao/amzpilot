<script setup lang="ts">
/**
 * 采集类目管理。
 *
 * 🔴 2026-12-09 逻辑改为「树驱动」：
 *   采集目标不再由用户手填 URL/名称，而是直接用采集到的全站类目树。
 *   用户只需要做两件事：哪些类目【跳过】、哪些类目【优先采集（置顶）】。
 */
import {
  collectCategoryTree,
  fetchCategoryTreeStatus,
  fetchCollectionTargets,
  fetchSystem,
  prioritizeCategoryTarget,
  toggleCategoryTarget,
  type CollectionTarget,
} from '@/api/selection'

const loading = ref(true)
const targets = ref<CollectionTarget[]>([])
const search = ref('')
const showSkipped = ref(false)
const busy = ref<string | null>(null)
const perRun = ref<number | null>(null)

// 类目树采集状态
const treeStatus = ref<Record<string, any>>({})
let treeTimer: ReturnType<typeof setInterval> | null = null

/** 展开层数：1 = 顶层 + 一级子类目（几分钟）；2 = 再多一层（更慢、更易触发风控） */
const treeDepth = ref(1)

async function loadTreeStatus() {
  try {
    treeStatus.value = (await fetchCategoryTreeStatus()) || {}
  } catch { /* 忽略 */ }
}

async function collectTree() {
  try {
    await collectCategoryTree(treeDepth.value)
    await loadTreeStatus()
  } catch (error: any) {
    console.error('[categories] 采集类目树失败', error)
  }
}

async function loadSystem() {
  try {
    const sys = await fetchSystem()
    perRun.value = Number(sys?.max_categories_per_run ?? sys?.system?.max_categories_per_run ?? 3) || 3
  } catch { /* 忽略 */ }
}

async function loadTargets() {
  loading.value = true
  try {
    targets.value = (await fetchCollectionTargets(600, true)) || []
  } catch (error) {
    console.error('[categories] 加载采集队列失败', error)
    targets.value = []
  } finally {
    loading.value = false
  }
}

/** 展示列表：搜索命中；默认只显示「采集」中的类目 */
const visibleTargets = computed(() => {
  const kw = search.value.trim().toLowerCase()
  let list = targets.value
  if (!showSkipped.value) list = list.filter(t => t.enabled)
  if (kw) {
    list = list.filter(
      t => (t.name || '').toLowerCase().includes(kw) || (t.node_id || '').includes(kw),
    )
  }
  return list.slice(0, 300)
})

const enabledCount = computed(() => targets.value.filter(t => t.enabled).length)
const skippedCount = computed(() => targets.value.filter(t => !t.enabled).length)

/** 当前最靠前的优先级（只有它显示「置顶」，否则一堆负值都挂置顶标签） */
const topPrio = computed(() => {
  const ps = targets.value.filter(t => t.enabled).map(t => t.prio)
  return ps.length ? Math.min(...ps) : 0
})

/** 采集顺序号（按 prio/层级排序后，只对「采集」中的类目编号） */
const orderMap = computed(() => {
  const map = new Map<string, number>()
  let n = 0
  for (const t of targets.value) {
    if (!t.enabled) continue
    n += 1
    map.set(t.node_id, n)
  }
  return map
})

async function toggle(row: CollectionTarget) {
  busy.value = row.node_id
  try {
    await toggleCategoryTarget(row.node_id, !row.enabled)
    await loadTargets()
  } catch (error: any) {
    console.error('[categories] 更新采集开关失败', error)
  } finally {
    busy.value = null
  }
}

async function prioritize(row: CollectionTarget) {
  busy.value = row.node_id
  try {
    await prioritizeCategoryTarget(row.node_id)
    await loadTargets()
  } catch (error: any) {
    console.error('[categories] 置顶失败', error)
  } finally {
    busy.value = null
  }
}

onMounted(() => {
  loadTreeStatus()
  loadSystem()
  loadTargets()
  treeTimer = setInterval(loadTreeStatus, 3000)
})
onBeforeUnmount(() => {
  if (treeTimer) clearInterval(treeTimer)
})
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">采集类目</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          采集中 {{ enabledCount }} 个 · 已跳过 {{ skippedCount }} 个
        </p>
      </div>
      <div class="d-flex ga-2">
        <VBtn variant="text" size="small" prepend-icon="mdi-refresh" @click="loadTargets">刷新</VBtn>
      </div>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <!-- 亚马逊全站类目树采集 -->
    <VCard class="mb-4">
      <VCardItem>
        <VCardTitle class="text-body-1">亚马逊全站类目树</VCardTitle>
        <VCardSubtitle>
          类目菜单与采集队列都来自这里 · 已采集 {{ treeStatus.last_stats?.nodes ?? targets.length }} 个节点
          <template v-if="treeStatus.last_run"> · 上次 {{ new Date(treeStatus.last_run).toLocaleString('zh-CN', { hour12: false }) }}</template>
        </VCardSubtitle>
      </VCardItem>
      <VCardText>
        <div class="d-flex align-center ga-3 flex-wrap">
          <VSelect
            v-model="treeDepth"
            :items="[
              { title: '快速：顶层 + 一级子类目', value: 1 },
              { title: '标准：再展开一层', value: 2 },
            ]"
            density="compact"
            variant="outlined"
            hide-details
            style="max-width: 15rem"
            label="展开层数"
          />
          <VBtn
            color="primary"
            size="small"
            prepend-icon="mdi-file-tree"
            :loading="treeStatus.running"
            :disabled="treeStatus.running"
            @click="collectTree"
          >
            {{ treeStatus.running ? '采集中...' : '采集美国站类目树' }}
          </VBtn>
          <VChip v-if="treeStatus.running" size="small" color="warning" variant="tonal">
            采集中（请勿关闭页面）
          </VChip>
          <VChip v-if="treeStatus.error" size="small" color="error" variant="tonal">
            {{ treeStatus.error }}
          </VChip>
        </div>
        <VAlert v-if="treeStatus.progress?.length" type="info" variant="tonal" density="compact" class="mt-3">
          <div style="max-height: 100px; overflow-y: auto">
            <div v-for="(line, i) in treeStatus.progress.slice(-6)" :key="i" class="text-caption">{{ line }}</div>
          </div>
        </VAlert>
      </VCardText>
    </VCard>

    <!-- 采集队列 -->
    <VCard>
      <VCardItem>
        <div class="d-flex align-center justify-space-between flex-wrap ga-2">
          <div>
            <VCardTitle class="text-body-1">采集队列</VCardTitle>
            <VCardSubtitle>
              按顺序从上往下采，每轮抓 {{ perRun ?? 3 }} 个（系统参数里可调）
            </VCardSubtitle>
          </div>
          <div class="d-flex align-center ga-3">
            <VTextField
              v-model="search"
              density="compact"
              variant="outlined"
              hide-details
              placeholder="搜索类目"
              prepend-inner-icon="mdi-magnify"
              clearable
              style="min-width: 12rem"
            />
            <VSwitch v-model="showSkipped" density="compact" hide-details label="显示已跳过" />
          </div>
        </div>
      </VCardItem>
      <VCardText class="pt-0">
        <div v-if="!visibleTargets.length" class="text-center text-medium-emphasis py-8">
          {{ targets.length ? '没有匹配的类目' : '还没有类目数据，先在上方采集类目树' }}
        </div>

        <div v-else class="queue">
          <div class="queue__head">
            <span>顺序</span>
            <span>类目</span>
            <span class="text-end">商品</span>
            <span class="text-end">操作</span>
          </div>
          <div
            v-for="row in visibleTargets"
            :key="row.node_id"
            class="queue__row"
            :class="{ 'queue__row--off': !row.enabled }"
          >
            <span class="queue__order">
              <template v-if="row.enabled">{{ orderMap.get(row.node_id) }}</template>
              <span v-else class="text-medium-emphasis">—</span>
            </span>
            <span class="queue__name">
              <span class="queue__indent" :style="{ paddingInlineStart: `${Math.max(0, row.level - 1) * 12}px` }" />
              <span class="queue__label" :title="[...(row.path_names || []), row.name].join(' › ')">
                <span v-if="row.parent_name" class="queue__parent">{{ row.parent_name }} ›</span>
                <span class="text-truncate">{{ row.name }}</span>
              </span>
              <VChip v-if="row.enabled && topPrio < 0 && row.prio === topPrio" size="x-small" color="primary" variant="tonal" class="ms-2">置顶</VChip>
            </span>
            <span class="queue__meta text-end">{{ row.product_count || '' }}</span>
            <span class="queue__actions">
              <VBtn
                size="x-small"
                variant="text"
                color="primary"
                :loading="busy === row.node_id"
                @click="prioritize(row)"
              >
                优先
              </VBtn>
              <VBtn
                size="x-small"
                variant="text"
                :color="row.enabled ? 'error' : 'success'"
                :loading="busy === row.node_id"
                @click="toggle(row)"
              >
                {{ row.enabled ? '跳过' : '采集' }}
              </VBtn>
            </span>
          </div>
          <div v-if="visibleTargets.length >= 300" class="text-caption text-medium-emphasis pa-3">
            仅显示前 300 条，用搜索框定位其它类目
          </div>
        </div>
      </VCardText>
    </VCard>
  </div>
</template>

<style scoped>
.queue {
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  /* 队列可能几百行：卡内滚动，别把整页拉成 1 万像素 */
  max-block-size: calc(100vh - 26rem);
  overflow-y: auto;
  scrollbar-width: thin;
}

.queue__head,
.queue__row {
  display: grid;
  grid-template-columns: 3.5rem minmax(0, 1fr) 4rem 8.5rem;
  align-items: center;
  gap: 0.5rem;
}

.queue__head {
  position: sticky;
  top: 0;
  z-index: 1;
  background: rgb(var(--v-theme-surface));
  padding-block: 0.5rem;
  font-size: 0.75rem;
  color: rgba(var(--v-theme-on-surface), 0.6);
  border-block-end: 1px solid rgba(var(--v-theme-on-surface), 0.08);
}

.queue__head > span:nth-child(3),
.queue__head > span:nth-child(4) {
  text-align: end;
}

.queue__row {
  min-block-size: 2.25rem;
  border-block-end: 1px solid rgba(var(--v-theme-on-surface), 0.05);
}

.queue__row--off {
  opacity: 0.55;
}

.queue__order {
  font-variant-numeric: tabular-nums;
  font-size: 0.8125rem;
  color: rgba(var(--v-theme-on-surface), 0.7);
  text-align: end;
  padding-inline-end: 0.25rem;
}

.queue__name {
  display: flex;
  align-items: center;
  min-inline-size: 0;
  font-size: 0.8125rem;
}

.queue__label {
  display: flex;
  align-items: baseline;
  gap: 0.35rem;
  min-inline-size: 0;
}

.queue__parent {
  flex: 0 1 auto;
  min-inline-size: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: rgba(var(--v-theme-on-surface), 0.5);
  font-size: 0.75rem;
}

.queue__indent {
  flex: 0 0 auto;
}

.queue__meta {
  font-size: 0.8125rem;
  color: rgba(var(--v-theme-on-surface), 0.7);
}

.queue__actions {
  display: flex;
  justify-content: flex-end;
  gap: 2px;
}
</style>
