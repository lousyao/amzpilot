<script setup lang="ts">
/**
 * 采集类目管理。
 */
import {
  collectCategoryTree,
  fetchCategories,
  fetchCategoryTreeStatus,
  saveCategories,
} from '@/api/selection'

const categories = ref<any[]>([])
const loading = ref(true)
const saving = ref(false)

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

onMounted(() => {
  treeTimer = setInterval(loadTreeStatus, 3000)
})
onBeforeUnmount(() => {
  if (treeTimer) clearInterval(treeTimer)
})

async function load() {
  loading.value = true
  try {
    categories.value = (await fetchCategories()) || []
  } catch (error) {
    console.error('[categories] 加载失败', error)
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    await saveCategories(categories.value)
  } catch (error) {
    console.error('[categories] 保存失败', error)
  } finally {
    saving.value = false
  }
}

function addRow() {
  categories.value.push({ id: '', name: '', path: '', url: '', enabled: true })
}

function removeRow(index: number) {
  categories.value.splice(index, 1)
}

onMounted(load)
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">采集类目</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">共 {{ categories.length }} 个类目</p>
      </div>
      <div class="d-flex ga-2">
        <VBtn variant="text" size="small" @click="addRow">新增</VBtn>
        <VBtn color="primary" size="small" :loading="saving" @click="save">保存</VBtn>
      </div>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <!-- 亚马逊全站类目树采集 -->
    <VCard class="mb-4">
      <VCardItem>
        <VCardTitle class="text-body-1">亚马逊全站类目树</VCardTitle>
        <VCardSubtitle>
          用于「浏览商品」页的类目菜单 · 已采集 {{ treeStatus.last_stats?.nodes ?? 0 }} 个节点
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
            采集中（约 200 个请求/分钟级的慢速抓取）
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

    <VTable density="compact">
      <thead>
        <tr>
          <th>ID</th>
          <th>名称</th>
          <th>URL</th>
          <th class="text-center">启用</th>
          <th class="text-right">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, index) in categories" :key="index">
          <td><VTextField v-model="row.id" density="compact" hide-details variant="outlined" style="min-width: 14rem" /></td>
          <td><VTextField v-model="row.name" density="compact" hide-details variant="outlined" style="min-width: 12rem" /></td>
          <td><VTextField v-model="row.url" density="compact" hide-details variant="outlined" style="min-width: 20rem" /></td>
          <td class="text-center"><VSwitch v-model="row.enabled" density="compact" hide-details /></td>
          <td class="text-right"><VBtn size="x-small" variant="text" color="error" @click="removeRow(index)">删除</VBtn></td>
        </tr>
      </tbody>
    </VTable>
  </div>
</template>
