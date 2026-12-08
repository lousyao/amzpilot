<script setup lang="ts">
/**
 * 采集类目管理。
 */
import { fetchCategories, saveCategories } from '@/api/selection'

const categories = ref<any[]>([])
const loading = ref(true)
const saving = ref(false)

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
