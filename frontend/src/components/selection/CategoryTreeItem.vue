<script setup lang="ts">
/**
 * 类目树单项（递归组件）。
 *
 * 🔴 亚马逊的类目是 3~5 层，之前只渲染两层，第三层以后永远看不见。
 *    这里用自引用组件按 depth 递归缩进，层级不设上限。
 */
import type { CategoryTreeNode } from '@/api/selection'

const props = defineProps<{
  node: CategoryTreeNode
  depth: number
  expanded: Set<string>
  selected: string | null
}>()

const emit = defineEmits<{
  toggle: [id: string]
  select: [node: CategoryTreeNode]
  expand: [id: string]
}>()

const hasChildren = computed(() => (props.node.children?.length ?? 0) > 0)
const isOpen = computed(() => props.expanded.has(props.node.id))
const isActive = computed(() => props.selected === props.node.id)
const count = computed(() => props.node.product_count || 0)
/** 叶子但还没抓到子类目、且没到亚马逊最深一层 → 显示「展开下一层」 */
const canExpand = computed(
  () => !hasChildren.value && (props.node.level ?? 0) < 4 && Boolean(props.node.id),
)

/** 点击行：选中类目；有子类目时同时展开 */
function onRowClick() {
  if (hasChildren.value && !isOpen.value) emit('toggle', props.node.id)
  emit('select', props.node)
}
</script>

<template>
  <div class="cat-node">
    <div
      class="cat-node__row"
      :class="{
        'cat-node__row--active': isActive,
        'cat-node__row--parent': hasChildren,
      }"
      :style="{ paddingInlineStart: `${depth * 14}px` }"
      @click="onRowClick"
    >
      <VBtn
        v-if="hasChildren"
        :icon="isOpen ? 'mdi-chevron-down' : 'mdi-chevron-right'"
        size="x-small"
        variant="text"
        density="comfortable"
        class="cat-node__chevron"
        @click.stop="emit('toggle', node.id)"
      />
      <VBtn
        v-else-if="canExpand"
        icon="mdi-plus-box-outline"
        size="x-small"
        variant="text"
        density="comfortable"
        class="cat-node__chevron cat-node__expand"
        title="展开下一层（现场抓取）"
        @click.stop="emit('expand', node.id)"
      />
      <span v-else class="cat-node__leaf" />

      <span class="cat-node__label text-truncate" :title="node.name">{{ node.name }}</span>

      <span v-if="count" class="cat-node__count">{{ count }}</span>
    </div>

    <div v-if="hasChildren && isOpen" class="cat-node__children">
      <CategoryTreeItem
        v-for="child in node.children"
        :key="child.id"
        :node="child"
        :depth="depth + 1"
        :expanded="expanded"
        :selected="selected"
        @toggle="id => emit('toggle', id)"
        @select="n => emit('select', n)"
        @expand="id => emit('expand', id)"
      />
    </div>
  </div>
</template>

<style scoped>
.cat-node__row {
  display: flex;
  align-items: center;
  gap: 2px;
  min-block-size: 32px;
  padding-block: 1px;
  padding-inline-end: 8px;
  border-radius: 8px;
  cursor: pointer;
  transition: background-color 120ms ease;
}

.cat-node__row:hover {
  background: rgba(var(--v-theme-on-surface), 0.05);
}

.cat-node__row--active {
  background: rgba(var(--v-theme-primary), 0.12);
  color: rgb(var(--v-theme-primary));
  font-weight: 600;
}

.cat-node__chevron {
  flex: 0 0 auto;
  color: inherit;
}

.cat-node__expand {
  opacity: 0.55;
}

.cat-node__expand:hover {
  opacity: 1;
}

/* 叶子节点的占位，保持同层文字左对齐 */
.cat-node__leaf {
  inline-size: 22px;
  flex: 0 0 22px;
}

.cat-node__label {
  flex: 1 1 auto;
  min-inline-size: 0;
  font-size: 0.8125rem;
  line-height: 1.35;
}

.cat-node__row--parent .cat-node__label {
  font-weight: 500;
}

.cat-node__count {
  flex: 0 0 auto;
  margin-inline-start: 6px;
  padding: 0 6px;
  border-radius: 999px;
  background: rgba(var(--v-theme-on-surface), 0.08);
  color: rgba(var(--v-theme-on-surface), 0.72);
  font-size: 0.6875rem;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.cat-node__row--active .cat-node__count {
  background: rgba(var(--v-theme-primary), 0.2);
  color: rgb(var(--v-theme-primary));
}
</style>
