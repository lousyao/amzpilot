<script setup lang="ts">
/**
 * 采集类目管理 —— 两块，刻意分开：
 *
 *   ① 优先级排序：采集队列顺序（先采谁），带分页（参考 MP 的分页表格）；
 *   ② 配置采集 / 跳过：类目树 + 勾选 + 批量操作（参考 MP 的批量操作条）。
 *
 * 🔴 之前把「排序」和「开关」混在一张长列表里，500+ 子类目根本没法看；
 *    同类目不同大类重名也分不清 —— 树里天然带父级路径，不用靠名字猜。
 */
import {
  batchToggleCategoryTargets,
  clearCategoryTargetPin,
  collectCategoryTree,
  expandDeepCategoryTree,
  fetchCategoryChildren,
  fetchCategoryTree,
  fetchCategoryTreeStatus,
  fetchCollectionTargets,
  fetchExpandStatus,
  fetchSystem,
  prioritizeCategoryTarget,
  reorderCategoryTargets,
  type CategoryTreeNode,
  type CollectionTarget,
} from '@/api/selection'
import CategoryConfigNode from '@/components/selection/CategoryConfigNode.vue'

const tab = ref<'order' | 'config'>('order')

const loading = ref(true)
const busy = ref<string | null>(null)
const perRun = ref<number | null>(null)
const toast = ref('')
const showToast = ref(false)
function notify(text: string) {
  toast.value = text
  showToast.value = true
  setTimeout(() => { showToast.value = false }, 2500)
}

// ---------------- 树采集状态 ----------------
const treeStatus = ref<Record<string, any>>({})
let treeTimer: ReturnType<typeof setInterval> | null = null

async function loadTreeStatus() {
  try {
    treeStatus.value = (await fetchCategoryTreeStatus()) || {}
  } catch { /* 忽略 */ }
}

async function collectTree() {
  try {
    // 不再提供「快速 1 层 / 标准 2 层」——默认一路采到叶子
    await collectCategoryTree(8)
    await loadTreeStatus()
  } catch (error: any) {
    console.error('[categories] 采集类目树失败', error)
    notify(error?.message || '采集失败')
  }
}

// ---------------- 深层类目展开（增量） ----------------
const expandStatus = ref<Record<string, any>>({})
let expandTimer: ReturnType<typeof setInterval> | null = null

async function loadExpandStatus() {
  try {
    expandStatus.value = (await fetchExpandStatus()) || {}
  } catch { /* 忽略 */ }
}

async function expandDeep() {
  try {
    await expandDeepCategoryTree(200, 12)
    await loadExpandStatus()
    notify('深层展开已开始，会自动跳过正在采集的时段')
  } catch (error: any) {
    console.error('[categories] 展开深层类目失败', error)
    notify(error?.message || '启动失败')
  }
}

function fmtEta(seconds?: number | null) {
  if (!seconds || seconds <= 0) return ''
  const m = Math.round(seconds / 60)
  return m >= 60 ? `${Math.floor(m / 60)} 小时 ${m % 60} 分` : `${m} 分钟`
}

async function loadSystem() {
  try {
    const sys = await fetchSystem()
    perRun.value = Number(sys?.max_categories_per_run ?? sys?.system?.max_categories_per_run ?? 3) || 3
  } catch { /* 忽略 */ }
}

// ---------------- ① 优先级排序（分页） ----------------
const targets = ref<CollectionTarget[]>([])
const search = ref('')
const page = ref(1)
const perPage = ref(25)

async function loadTargets() {
  try {
    targets.value = (await fetchCollectionTargets(1000, true)) || []
  } catch (error) {
    console.error('[categories] 加载采集队列失败', error)
    targets.value = []
  } finally {
    loading.value = false
  }
}

/** 采集中的类目，已按后端给好的顺序（置顶 → 手动顺序 → 轮转） */
const queue = computed(() => targets.value.filter(t => t.enabled))

const filteredQueue = computed(() => {
  const kw = search.value.trim().toLowerCase()
  if (!kw) return queue.value
  return queue.value.filter(
    t =>
      (t.name || '').toLowerCase().includes(kw) ||
      (t.node_id || '').includes(kw) ||
      (t.path_names || []).some(n => (n || '').toLowerCase().includes(kw)),
  )
})

const totalPages = computed(() => Math.max(1, Math.ceil(filteredQueue.value.length / perPage.value)))
const pagedQueue = computed(() =>
  filteredQueue.value.slice((page.value - 1) * perPage.value, page.value * perPage.value),
)

/** 顺序号 = 在完整队列里的位置（分页后依然连续） */
function orderOf(nodeId: string): number {
  return filteredQueue.value.findIndex(t => t.node_id === nodeId) + 1
}

watch([search, perPage], () => { page.value = 1 })
watch(totalPages, (n) => { if (page.value > n) page.value = n })

// ---------------- 拖拽排序 ----------------
const dragging = ref<string | null>(null)
const savingOrder = ref(false)

function onDragStart(row: CollectionTarget, event: DragEvent) {
  // 搜索状态下顺序是筛选后的子集，拖拽会算错全局位置
  if (search.value.trim() || row.pinned) {
    event.preventDefault()
    return
  }
  dragging.value = row.node_id
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', row.node_id)
  }
}

function onDragOver(row: CollectionTarget, event: DragEvent) {
  if (!dragging.value || dragging.value === row.node_id || row.pinned) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
}

async function onDrop(row: CollectionTarget) {
  const fromId = dragging.value
  dragging.value = null
  if (!fromId || fromId === row.node_id || row.pinned) return
  const arr = [...queue.value]
  const from = arr.findIndex(t => t.node_id === fromId)
  const to = arr.findIndex(t => t.node_id === row.node_id)
  if (from < 0 || to < 0) return
  const [moved] = arr.splice(from, 1)
  arr.splice(to, 0, moved)
  savingOrder.value = true
  try {
    await reorderCategoryTargets(arr.map(t => t.node_id))
    await loadTargets()
    notify(`已把「${moved.name}」移到第 ${to + 1} 位`)
  } catch (error: any) {
    console.error('[categories] 保存排序失败', error)
    notify(error?.message || '保存排序失败')
  } finally {
    savingOrder.value = false
  }
}

// ---------------- 置顶（3 天有效） ----------------
function pinDaysLeft(row: CollectionTarget): number {
  if (!row.pin_until) return 0
  const left = new Date(row.pin_until).getTime() - Date.now()
  return Math.max(0, Math.ceil(left / 86400000))
}

async function prioritize(row: CollectionTarget) {
  busy.value = row.node_id
  try {
    await prioritizeCategoryTarget(row.node_id)
    await loadTargets()
    page.value = 1
    notify(`${row.name} 已置顶 3 天`)
  } catch (error: any) {
    console.error('[categories] 置顶失败', error)
    notify(error?.message || '置顶失败')
  } finally {
    busy.value = null
  }
}

async function unpin(row: CollectionTarget) {
  busy.value = row.node_id
  try {
    await clearCategoryTargetPin(row.node_id)
    await loadTargets()
    notify(`${row.name} 已取消置顶`)
  } catch (error: any) {
    console.error('[categories] 取消置顶失败', error)
    notify(error?.message || '取消置顶失败')
  } finally {
    busy.value = null
  }
}

// ---------------- ② 配置采集 / 跳过（类目树 + 批量） ----------------
const tree = ref<CategoryTreeNode[]>([])
const treeLoading = ref(false)
const treeSearch = ref('')
const expanded = ref<Set<string>>(new Set())
const selected = ref<Set<string>>(new Set())
const includeSubtree = ref(true)
const applying = ref(false)
const expanding = ref<string | null>(null)

async function loadTree() {
  treeLoading.value = true
  try {
    tree.value = (await fetchCategoryTree()) || []
  } catch (error) {
    console.error('[categories] 加载类目树失败', error)
    tree.value = []
  } finally {
    treeLoading.value = false
  }
}

/** 搜索：命中节点保留其祖先链 */
const filteredTree = computed<CategoryTreeNode[]>(() => {
  const kw = treeSearch.value.trim().toLowerCase()
  if (!kw) return tree.value
  const filter = (list: CategoryTreeNode[]): CategoryTreeNode[] => {
    const out: CategoryTreeNode[] = []
    for (const node of list) {
      const children = filter(node.children || [])
      if ((node.name || '').toLowerCase().includes(kw) || children.length) {
        out.push({ ...node, children })
      }
    }
    return out
  }
  return filter(tree.value)
})

/** 扁平节点（统计已跳过 / 全选用） */
function flatten(list: CategoryTreeNode[], out: CategoryTreeNode[] = []): CategoryTreeNode[] {
  for (const n of list) {
    out.push(n)
    flatten(n.children || [], out)
  }
  return out
}
const allNodes = computed(() => flatten(tree.value))
const skippedCount = computed(() => allNodes.value.filter(n => n.enabled === false).length)

function toggleOpen(id: string) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function toggleSelect(id: string) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selected.value = next
}

function selectAllVisible() {
  selected.value = new Set(flatten(filteredTree.value).map(n => n.id))
}

function clearSelection() {
  selected.value = new Set()
}

async function apply(enabled: boolean) {
  if (!selected.value.size) {
    notify('先勾选类目')
    return
  }
  applying.value = true
  try {
    const res = await batchToggleCategoryTargets([...selected.value], enabled, includeSubtree.value)
    selected.value = new Set()
    await Promise.all([loadTree(), loadTargets()])
    notify(res?.message || `已${enabled ? '采集' : '跳过'}`)
  } catch (error: any) {
    console.error('[categories] 批量设置失败', error)
    notify(error?.message || '批量设置失败')
  } finally {
    applying.value = false
  }
}

/** 单行「整组采集 / 整组跳过」：直接对该节点（+ 子树）生效，不依赖勾选 */
async function groupToggle(node: CategoryTreeNode, enabled: boolean) {
  busy.value = node.id
  try {
    await batchToggleCategoryTargets([node.id], enabled, true)
    await Promise.all([loadTree(), loadTargets()])
    notify(`${node.name} ${enabled ? '已设为采集' : '已设为跳过'}`)
  } catch (error: any) {
    console.error('[categories] 整组设置失败', error)
    notify(error?.message || '整组设置失败')
  } finally {
    busy.value = null
  }
}

async function expandNode(id: string) {
  if (expanding.value) return
  expanding.value = id
  try {
    const children = await fetchCategoryChildren(id)
    await loadTree()
    expanded.value = new Set([...expanded.value, id])
    if (!children?.length) notify('该类目在亚马逊上没有下一层')
  } catch (error: any) {
    console.error('[categories] 展开子类目失败', error)
    notify(error?.message || '展开失败，可能是防风控冷却')
  } finally {
    expanding.value = null
  }
}

onMounted(async () => {
  loading.value = true
  await Promise.all([loadTargets(), loadTree(), loadTreeStatus(), loadSystem(), loadExpandStatus()])
  loading.value = false
  treeTimer = setInterval(loadTreeStatus, 3000)
  expandTimer = setInterval(loadExpandStatus, 5000)
})
onBeforeUnmount(() => {
  if (treeTimer) clearInterval(treeTimer)
  if (expandTimer) clearInterval(expandTimer)
})
</script>

<template>
  <div>
    <VSnackbar v-model="showToast" :timeout="2500" location="top" color="primary">{{ toast }}</VSnackbar>

    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">采集类目</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          采集中 {{ queue.length }} 个 · 已跳过 {{ skippedCount }} 个 · 每轮 {{ perRun ?? 3 }} 个
        </p>
      </div>
      <VBtn variant="text" size="small" prepend-icon="mdi-refresh" @click="() => { loadTargets(); loadTree() }">
        刷新
      </VBtn>
    </div>

    <VProgressLinear v-if="loading || treeLoading" indeterminate color="primary" class="mb-4" />

    <!-- 类目树采集入口 -->
    <VCard class="mb-4" variant="tonal">
      <VCardText class="d-flex align-center ga-3 flex-wrap py-3">
        <VIcon icon="mdi-file-tree" />
        <div class="text-body-2">
          亚马逊全站类目树：已 {{ treeStatus.last_stats?.nodes ?? allNodes.length }} 个节点
          <template v-if="treeStatus.last_run"> · 上次 {{ new Date(treeStatus.last_run).toLocaleString('zh-CN', { hour12: false }) }}</template>
        </div>
        <VChip size="x-small" color="primary" variant="tonal">只采最底层（含 4 层以上）</VChip>
        <VSpacer />
        <VBtn
          color="primary"
          size="small"
          variant="flat"
          prepend-icon="mdi-cloud-download-outline"
          :disabled="treeStatus.running"
          @click="collectTree"
        >
          {{ treeStatus.running ? '采集中…' : '采集类目树' }}
        </VBtn>
        <VChip v-if="treeStatus.running" size="small" color="warning" variant="tonal">采集中</VChip>
        <VChip v-if="treeStatus.error" size="small" color="error" variant="tonal">{{ treeStatus.error }}</VChip>
      </VCardText>

      <!-- 深层补全：全站几千节点，后台按浅→深增量展开，随时可续 -->
      <VDivider />
      <VCardText class="d-flex align-center ga-3 flex-wrap py-3">
        <VIcon icon="mdi-file-tree-outline" />
        <div class="text-body-2">
          深层补全：已展开 {{ expandStatus.expanded ?? 0 }} / {{ expandStatus.nodes ?? allNodes.length }} 节点
          <template v-if="expandStatus.pending"> · 待展开 {{ expandStatus.pending }}</template>
          <template v-if="expandStatus.max_level != null"> · 最深 {{ expandStatus.max_level }} 层</template>
        </div>
        <VBtn
          size="small"
          color="secondary"
          variant="flat"
          prepend-icon="mdi-arrow-expand-down"
          :disabled="expandStatus.running"
          @click="expandDeep"
        >
          {{ expandStatus.running ? '展开中…' : '补全深层类目' }}
        </VBtn>
        <template v-if="expandStatus.running">
          <span class="text-caption">
            {{ expandStatus.done }} / {{ expandStatus.total }} · 新增 {{ expandStatus.added }} 子类目
            <template v-if="expandStatus.current"> · {{ expandStatus.current }}</template>
            <template v-if="expandStatus.eta_seconds"> · 预计 {{ fmtEta(expandStatus.eta_seconds) }}</template>
          </span>
        </template>
        <span v-else class="text-caption text-medium-emphasis">
          按浅→深逐个展开，采集任务运行时自动让路；也可在类目树里点「+」按需展开
        </span>
        <span v-if="expandStatus.last_error" class="text-caption text-error">{{ expandStatus.last_error }}</span>
      </VCardText>
      <VProgressLinear
        v-if="expandStatus.running && expandStatus.total"
        :model-value="(expandStatus.done / expandStatus.total) * 100"
        color="secondary"
        height="3"
      />
    </VCard>

    <VTabs v-model="tab" class="mb-3">
      <VTab value="order" prepend-icon="mdi-sort-numeric-ascending">优先级排序</VTab>
      <VTab value="config" prepend-icon="mdi-checkbox-multiple-marked-outline">配置采集 / 跳过</VTab>
    </VTabs>

    <!-- ① 优先级排序 -->
    <VCard v-show="tab === 'order'">
      <VCardItem class="pb-2">
        <div class="d-flex align-center justify-space-between flex-wrap ga-2">
          <div>
            <VCardTitle class="text-body-1">采集队列</VCardTitle>
            <VCardSubtitle>当前末梢类目（顶层永不采；深层补全会自动把中间层移出队列）。拖动行调整顺序，「置顶」有效期 3 天</VCardSubtitle>
          </div>
          <VTextField
            v-model="search"
            density="compact"
            variant="outlined"
            hide-details
            placeholder="搜索类目 / 父级路径 / node"
            prepend-inner-icon="mdi-magnify"
            clearable
            style="min-width: 16rem"
          />
        </div>
      </VCardItem>

      <VCardText class="pt-0">
        <div v-if="!filteredQueue.length" class="text-center text-medium-emphasis py-8">
          {{ queue.length ? '没有匹配的类目' : '还没有启用的类目，去「配置采集 / 跳过」里打开' }}
        </div>

        <template v-else>
          <div class="queue">
            <div class="queue__head">
              <span>顺序</span>
              <span>类目</span>
              <span class="text-end">商品</span>
              <span class="text-end">操作</span>
            </div>
            <div
              v-for="row in pagedQueue"
              :key="row.node_id"
              class="queue__row"
              :class="{
                'queue__row--dragging': dragging === row.node_id,
                'queue__row--pinned': row.pinned,
              }"
              :draggable="!search.trim() && !row.pinned"
              @dragstart="onDragStart(row, $event)"
              @dragover="onDragOver(row, $event)"
              @drop.prevent="onDrop(row)"
              @dragend="dragging = null"
            >
              <span class="queue__order">{{ orderOf(row.node_id) }}</span>
              <span class="queue__name">
                <VIcon
                  icon="mdi-drag-vertical"
                  size="14"
                  class="queue__grip"
                  :class="{ 'queue__grip--disabled': row.pinned || !!search.trim() }"
                />
                <span class="queue__label" :title="row.path">
                  <span v-if="row.path_names?.length" class="queue__parent">
                    {{ row.path_names.join(' › ') }} ›
                  </span>
                  <span class="text-truncate">{{ row.name }}</span>
                </span>
                <VChip
                  v-if="!row.leaf_confirmed"
                  size="x-small"
                  color="warning"
                  variant="tonal"
                  class="ms-2"
                >
                  待确认底层
                </VChip>
                <VChip
                  v-if="row.pinned"
                  size="x-small"
                  color="primary"
                  variant="tonal"
                  class="ms-2"
                >
                  置顶 · 剩 {{ pinDaysLeft(row) }} 天
                </VChip>
              </span>
              <span class="queue__meta text-end">{{ row.product_count || '' }}</span>
              <span class="queue__actions">
                <VBtn
                  v-if="row.pinned"
                  size="x-small"
                  variant="text"
                  color="error"
                  :loading="busy === row.node_id"
                  @click="unpin(row)"
                >
                  取消置顶
                </VBtn>
                <VBtn
                  v-else
                  size="x-small"
                  variant="text"
                  color="primary"
                  :loading="busy === row.node_id"
                  @click="prioritize(row)"
                >
                  置顶 3 天
                </VBtn>
              </span>
            </div>
          </div>

          <div class="d-flex align-center justify-space-between flex-wrap ga-2 mt-3">
            <span class="text-caption text-medium-emphasis">
              共 {{ filteredQueue.length }} 个 · 第 {{ (page - 1) * perPage + 1 }}–{{ Math.min(page * perPage, filteredQueue.length) }} 个
            </span>
            <div class="d-flex align-center ga-3">
              <VSelect
                v-model="perPage"
                :items="[10, 25, 50, 100]"
                density="compact"
                variant="outlined"
                hide-details
                style="max-width: 7rem"
                label="每页"
              />
              <VPagination v-model="page" :length="totalPages" :total-visible="7" density="compact" />
            </div>
          </div>
        </template>
      </VCardText>
    </VCard>

    <!-- ② 配置采集 / 跳过 -->
    <VCard v-show="tab === 'config'">
      <VCardItem class="pb-2">
        <div class="d-flex align-center justify-space-between flex-wrap ga-2">
          <div>
            <VCardTitle class="text-body-1">采集开关</VCardTitle>
            <VCardSubtitle>勾选后用批量条一次提交；也可单行「整组」直接作用于该类目及其子树</VCardSubtitle>
          </div>
          <VTextField
            v-model="treeSearch"
            density="compact"
            variant="outlined"
            hide-details
            placeholder="搜索类目"
            prepend-inner-icon="mdi-magnify"
            clearable
            style="min-width: 14rem"
          />
        </div>
      </VCardItem>

      <!-- 批量操作条（仿 MP） -->
      <VCardText class="py-2">
        <div class="bulk-bar">
          <span class="text-body-2">已选 <b>{{ selected.size }}</b> 个</span>
          <VBtn size="x-small" variant="text" @click="selectAllVisible">全选当前</VBtn>
          <VBtn size="x-small" variant="text" :disabled="!selected.size" @click="clearSelection">清空</VBtn>
          <VDivider vertical />
          <VSwitch v-model="includeSubtree" density="compact" hide-details label="含子类目" class="bulk-bar__switch" />
          <VBtn
            size="small"
            color="success"
            variant="flat"
            prepend-icon="mdi-play"
            :loading="applying"
            :disabled="!selected.size"
            @click="apply(true)"
          >
            设为采集
          </VBtn>
          <VBtn
            size="small"
            color="error"
            variant="flat"
            prepend-icon="mdi-skip-next"
            :loading="applying"
            :disabled="!selected.size"
            @click="apply(false)"
          >
            设为跳过
          </VBtn>
        </div>
      </VCardText>

      <VCardText class="pt-0">
        <div v-if="treeLoading" class="text-center text-medium-emphasis py-6">加载类目树…</div>
        <div v-else-if="!filteredTree.length" class="text-center text-medium-emphasis py-8">
          {{ tree.length ? '没有匹配的类目' : '还没有类目数据，先采集类目树' }}
        </div>
        <div v-else class="cfg-tree">
          <CategoryConfigNode
            v-for="node in filteredTree"
            :key="node.id"
            :node="node"
            :depth="0"
            :expanded="expanded"
            :selected="selected"
            @expand="expandNode"
            @toggle-open="toggleOpen"
            @toggle-select="toggleSelect"
            @group="groupToggle"
          />
        </div>
        <div v-if="expanding" class="text-caption text-medium-emphasis mt-2">正在抓取子类目…</div>
      </VCardText>
    </VCard>
  </div>
</template>

<style scoped>
.queue {
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  max-block-size: calc(100vh - 30rem);
  min-block-size: 8rem;
  overflow-y: auto;
  scrollbar-width: thin;
}

.queue__head,
.queue__row {
  display: grid;
  grid-template-columns: 3.5rem minmax(0, 1fr) 4rem 5.5rem;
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
  cursor: grab;
}

.queue__row--dragging {
  opacity: 0.45;
}

.queue__row--pinned {
  background: rgba(var(--v-theme-primary), 0.05);
}

.queue__grip {
  flex: 0 0 auto;
  margin-inline-end: 2px;
  opacity: 0.45;
}

.queue__grip--disabled {
  opacity: 0.12;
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

.queue__meta {
  font-size: 0.8125rem;
  color: rgba(var(--v-theme-on-surface), 0.7);
}

.queue__actions {
  display: flex;
  justify-content: flex-end;
  gap: 2px;
}

.bulk-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 6px 10px;
  border-radius: 8px;
  background: rgba(var(--v-theme-primary), 0.06);
}

.bulk-bar__switch {
  flex: 0 0 auto;
}

.cfg-tree {
  max-block-size: calc(100vh - 30rem);
  min-block-size: 10rem;
  overflow-y: auto;
  scrollbar-width: thin;
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.08);
}
</style>
