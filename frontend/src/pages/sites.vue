<script setup lang="ts">
/**
 * 站点管理（复刻 MP 的「站点」概念，但只管亚马逊站点）。
 *
 * 设计目标（用户 2026-12-09 要求）：后续新增站点只维护这里，
 * 采集 / 浏览 / 类目树全部用站点定义，而不是到处硬编码 amazon.com。
 * 当前只有美国站启用，其他国家站先列出来，默认关闭，避免误采。
 */
import { fetchSites, updateSite } from '@/api/selection'

const sites = ref<any[]>([])
const loading = ref(false)
const saving = ref<string | null>(null)
const message = ref('')
const snack = ref(false)

async function load() {
  loading.value = true
  try {
    sites.value = (await fetchSites()) || []
  } catch (error) {
    console.error('[sites] 加载失败', error)
  } finally {
    loading.value = false
  }
}

async function save(site: any) {
  saving.value = site.key
  try {
    await updateSite(site.key, { enabled: !!site.enabled, pri: Number(site.pri || 0) })
    message.value = `已保存 ${site.name}`
    snack.value = true
  } catch (error: any) {
    message.value = error?.message || '保存失败'
    snack.value = true
  } finally {
    saving.value = null
  }
}

onMounted(load)
</script>

<template>
  <div>
    <VSnackbar v-model="snack" :timeout="2200" location="top">{{ message }}</VSnackbar>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">站点管理</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          采集 / 浏览 / 类目树按站点隔离；当前只启用美国站，其他国家站先关闭避免误采。
        </p>
      </div>
      <VBtn variant="text" size="small" prepend-icon="mdi-refresh" @click="load">刷新</VBtn>
    </div>

    <VProgressLinear v-if="loading" indeterminate class="mb-3" />

    <VCard variant="tonal">
      <VTable density="comfortable">
        <thead>
          <tr>
            <th>站点</th>
            <th>域名</th>
            <th>语言 / 币种</th>
            <th style="width: 120px">优先级</th>
            <th style="width: 90px">启用</th>
            <th style="width: 90px" />
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in sites" :key="s.key">
            <td>
              <div class="font-weight-medium">{{ s.name }}</div>
              <div class="text-caption text-medium-emphasis">{{ s.key }}</div>
            </td>
            <td class="text-body-2">{{ s.domain }}</td>
            <td class="text-body-2">{{ s.lang }} · {{ s.currency }}</td>
            <td>
              <VTextField v-model.number="s.pri" density="compact" variant="outlined" hide-details type="number" />
            </td>
            <td>
              <VSwitch v-model="s.enabled" density="compact" hide-details color="primary" />
            </td>
            <td>
              <VBtn size="x-small" variant="tonal" :loading="saving === s.key" @click="save(s)">保存</VBtn>
            </td>
          </tr>
        </tbody>
      </VTable>
    </VCard>
  </div>
</template>
