<script setup lang="ts">
/**
 * 亚马逊式类目菜单（浏览商品左侧）。
 *
 * 数据来自后端 /categories/tree —— 由 app/collectors/category_tree.py 采集
 * 亚马逊美国站 zgbs 导航得到，节点 ID 与商品 category_id 有对应关系。
 */
import type { CategoryTreeNode } from '@/api/selection'

import CategoryTreeItem from './CategoryTreeItem.vue'

const props = defineProps<{
  nodes: CategoryTreeNode[]
  modelValue?: string | null
}>()

const emit = defineEmits<{
  'update:modelValue': [string | null]
  expand: [id: string]
}>()

const search = ref('')
const expanded = ref<Set<string>>(new Set())

/** 搜索过滤：命中节点保留，同时保留其祖先链 */
const filteredTree = computed<CategoryTreeNode[]>(() => {
  const kw = search.value.trim().toLowerCase()
  if (!kw) return props.nodes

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
  return filter(props.nodes)
})

/** 有商品的节点总数（顶层层级展示用） */
const rootCount = computed(() =>
  props.nodes.reduce((sum, n) => sum + (n.product_count || 0), 0),
)

watch(search, (kw) => {
  if (!kw) return
  // 搜索时把命中分支全部展开，避免「搜到了但看不见」
  const next = new Set<string>()
  const walk = (list: CategoryTreeNode[]) => {
    for (const node of list) {
      if (node.children?.length) {
        next.add(node.id)
        walk(node.children)
      }
    }
  }
  walk(filteredTree.value)
  expanded.value = next
})

/** 选中项变化时，自动展开它的祖先链 */
watch(
  () => props.modelValue,
  (id) => {
    if (!id) return
    const path = findPath(props.nodes, id)
    if (!path.length) return
    const next = new Set(expanded.value)
    for (const node of path) next.add(node.id)
    expanded.value = next
  },
  { immediate: true },
)

function findPath(list: CategoryTreeNode[], id: string, chain: CategoryTreeNode[] = []): CategoryTreeNode[] {
  for (const node of list) {
    const here = [...chain, node]
    if (node.id === id) return here
    const found = findPath(node.children || [], id, here)
    if (found.length) return found
  }
  return []
}

function toggle(id: string) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function select(node: CategoryTreeNode) {
  // 再次点击已选中的节点 = 取消筛选，回到全部
  emit('update:modelValue', props.modelValue === node.id ? null : node.id)
}

function clear() {
  emit('update:modelValue', null)
}
</script>

<template>
  <VCard class="browse-tree__card">
    <VCardItem class="pb-1">
      <div class="d-flex align-center justify-space-between">
        <VCardTitle class="text-body-1 font-weight-bold">类目</VCardTitle>
        <span v-if="rootCount" class="text-caption text-medium-emphasis">{{ rootCount }} 件</span>
      </div>
    </VCardItem>

    <VCardText class="pt-1 pb-2">
      <VTextField
        v-model="search"
        density="compact"
        variant="outlined"
        hide-details
        placeholder="搜索类目"
        prepend-inner-icon="mdi-magnify"
        clearable
        class="mb-2"
      />

      <div class="browse-tree__scroll">
        <!-- 全部类目 -->
        <div
          class="cat-node__row cat-node__row--parent browse-tree__all"
          :class="{ 'browse-tree__item--active': !modelValue }"
          @click="clear"
        >
          <span class="cat-node__leaf" />
          <span class="cat-node__label">全部类目</span>
        </div>

        <CategoryTreeItem
          v-for="node in filteredTree"
          :key="node.id"
          :node="node"
          :depth="0"
          :expanded="expanded"
          :selected="modelValue || null"
          @toggle="toggle"
          @select="select"
          @expand="id => emit('expand', id)"
        />

        <div v-if="!filteredTree.length" class="text-center text-medium-emphasis py-6 text-body-2">
          {{ search ? '没有匹配的类目' : '暂无类目数据' }}
        </div>
      </div>
    </VCardText>
  </VCard>
</template>

<style scoped>
.browse-tree__card {
  display: flex;
  flex-direction: column;
  /* 顶栏 4rem + 内容区上下留白，菜单不能顶出视口 */
  max-block-size: calc(100vh - 11rem);
}

/* 🔴 卡片是 flex 列：正文要能收缩，滚动区才有自己的高度；
   否则卡片按内容撑高后被 max-block-size 硬裁，最后一行被切一半。 */
.browse-tree__card :deep(.v-card-text) {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-block-size: 0;
}

.browse-tree__scroll {
  flex: 1 1 auto;
  min-block-size: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  padding-inline-end: 4px;
}

.browse-tree__all {
  margin-block-end: 4px;
  border-block-end: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  border-radius: 0;
}

.browse-tree__item--active {
  background: rgba(var(--v-theme-primary), 0.12);
  color: rgb(var(--v-theme-primary));
  font-weight: 600;
}

/* 复用 CategoryTreeItem 的行样式（scoped 样式不跨组件，这里补一份） */
.cat-node__row {
  display: flex;
  align-items: center;
  gap: 2px;
  min-block-size: 32px;
  padding-inline-end: 8px;
  border-radius: 8px;
  cursor: pointer;
  transition: background-color 120ms ease;
}

.cat-node__row:hover {
  background: rgba(var(--v-theme-on-surface), 0.05);
}

.cat-node__leaf {
  inline-size: 22px;
  flex: 0 0 22px;
}

.cat-node__label {
  flex: 1 1 auto;
  min-inline-size: 0;
  font-size: 0.8125rem;
}
</style>
