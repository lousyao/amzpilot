<script setup lang="ts">
/**
 * 亚马逊式类目树菜单。
 *
 * 复刻亚马逊站点的类目层级：可展开的父节点 + 叶子节点。
 * 数据来自后端 /categories/tree（采集好的全站子类目）。
 */
interface CategoryNode {
  id: string
  name: string
  node_id?: string
  parent_id?: string | null
  level: number
  children?: CategoryNode[]
  product_count?: number
}

const props = defineProps<{
  nodes: CategoryNode[]
  modelValue?: string | null
}>()

const emit = defineEmits<{ 'update:modelValue': [string | null] }>()

/** 展开状态（按节点 id 记录） */
const expanded = ref<Set<string>>(new Set())

/** 搜索过滤 */
const search = ref('')

/** 过滤后的树：命中节点及其祖先链保留 */
const filteredTree = computed<CategoryNode[]>(() => {
  const kw = search.value.trim().toLowerCase()
  if (!kw) return props.nodes

  const filter = (list: CategoryNode[]): CategoryNode[] => {
    const out: CategoryNode[] = []
    for (const node of list) {
      const children = filter(node.children || [])
      const hit = (node.name || '').toLowerCase().includes(kw)
      if (hit || children.length) {
        out.push({ ...node, children })
      }
    }
    return out
  }
  return filter(props.nodes)
})

/** 过滤时自动展开有命中的分支 */
watch(search, (kw) => {
  if (!kw) return
  const next = new Set<string>()
  const walk = (list: CategoryNode[]) => {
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

function toggle(node: CategoryNode) {
  const set = new Set(expanded.value)
  if (set.has(node.id)) set.delete(node.id)
  else set.add(node.id)
  expanded.value = set
}

function select(node: CategoryNode) {
  emit('update:modelValue', node.id)
}

/** 判断节点是否在展开链上（用于自动展开选中项） */
function isExpanded(node: CategoryNode) {
  return expanded.value.has(node.id)
}
</script>

<template>
  <VCard>
    <VCardItem class="pb-2">
      <VCardTitle class="text-body-1">类目</VCardTitle>
    </VCardItem>
    <VCardText>
      <VTextField
        v-model="search"
        density="compact"
        variant="outlined"
        hide-details
        placeholder="搜索类目"
        prepend-inner-icon="mdi-magnify"
        class="mb-2"
      />
      <VList density="compact" bg-color="transparent" class="browse-tree__list">
        <template v-for="node in filteredTree" :key="node.id">
          <VListItem
            class="browse-tree__item"
            :class="{ 'browse-tree__item--active': modelValue === node.id }"
            rounded="lg"
            @click="select(node)"
          >
            <template #prepend>
              <VBtn
                v-if="node.children?.length"
                :icon="isExpanded(node) ? 'mdi-menu-down' : 'mdi-menu-right'"
                size="x-small"
                variant="text"
                @click.stop="toggle(node)"
              />
              <span v-else style="display: inline-block; width: 28px" />
            </template>
            <VListItemTitle class="text-body-2">{{ node.name }}</VListItemTitle>
            <template v-if="node.product_count" #append>
              <span class="text-caption text-medium-emphasis num">{{ node.product_count }}</span>
            </template>
          </VListItem>

          <VList v-if="node.children?.length && isExpanded(node)" density="compact" bg-color="transparent">
            <VListItem
              v-for="child in node.children"
              :key="child.id"
              class="browse-tree__item"
              :class="{ 'browse-tree__item--active': modelValue === child.id }"
              rounded="lg"
              @click="select(child)"
            >
              <template #prepend>
                <VBtn
                  v-if="child.children?.length"
                  :icon="isExpanded(child) ? 'mdi-menu-down' : 'mdi-menu-right'"
                  size="x-small"
                  variant="text"
                  @click.stop="toggle(child)"
                />
                <span v-else style="display: inline-block; width: 28px" />
              </template>
              <VListItemTitle class="text-body-2">{{ child.name }}</VListItemTitle>
              <template v-if="child.product_count" #append>
                <span class="text-caption text-medium-emphasis num">{{ child.product_count }}</span>
              </template>
            </VListItem>
          </VList>
        </template>
      </VList>
      <div v-if="!filteredTree.length" class="text-center text-medium-emphasis py-4 text-body-2">
        暂无类目数据
      </div>
    </VCardText>
  </VCard>
</template>
