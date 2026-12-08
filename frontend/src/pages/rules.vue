<script setup lang="ts">
/**
 * 筛选规则 —— 规则引擎的权重与硬过滤条件。
 */
import { fetchRules, saveRules } from '@/api/selection'

const rules = ref<Record<string, any>>({})
const loading = ref(true)
const saving = ref(false)

async function load() {
  loading.value = true
  try {
    rules.value = (await fetchRules()) || {}
  } catch (error) {
    console.error('[rules] 加载失败', error)
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    await saveRules(rules.value)
  } catch (error) {
    console.error('[rules] 保存失败', error)
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4">
      <div>
        <h1 class="text-h5 font-weight-bold">筛选规则</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">版本 {{ rules.version ?? 1 }} · 决定优选清单的排序与剔除</p>
      </div>
      <VBtn color="primary" size="small" :loading="saving" @click="save">保存</VBtn>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VRow v-else>
      <VCol cols="12" md="6">
        <VCard>
          <VCardItem><VCardTitle>硬过滤条件</VCardTitle></VCardItem>
          <VCardText>
            <VTextField v-model="rules.exclude_keywords" label="排除关键词（逗号分隔）" density="compact" variant="outlined" class="mb-3" />
            <VRow>
              <VCol cols="6"><VTextField v-model.number="rules.min_price" label="最低价" type="number" density="compact" variant="outlined" /></VCol>
              <VCol cols="6"><VTextField v-model.number="rules.max_price" label="最高价" type="number" density="compact" variant="outlined" /></VCol>
            </VRow>
            <VRow>
              <VCol cols="6"><VTextField v-model.number="rules.min_rating" label="最低评分" type="number" step="0.1" density="compact" variant="outlined" /></VCol>
              <VCol cols="6"><VTextField v-model.number="rules.min_reviews" label="最低评论数" type="number" density="compact" variant="outlined" /></VCol>
            </VRow>
            <VTextField v-model.number="rules.max_days_since_listed" label="上架不超过（天）" type="number" density="compact" variant="outlined" class="mt-3" />
          </VCardText>
        </VCard>
      </VCol>

      <VCol cols="12" md="6">
        <VCard>
          <VCardItem><VCardTitle>打分权重</VCardTitle></VCardItem>
          <VCardText>
            <VTextField
              v-for="(value, key) in rules.weights || {}"
              :key="key"
              v-model.number="rules.weights[key]"
              :label="String(key)"
              type="number"
              step="0.1"
              density="compact"
              variant="outlined"
              class="mb-2"
            />
            <div v-if="!(rules.weights && Object.keys(rules.weights).length)" class="text-medium-emphasis text-body-2">
              暂无权重配置
            </div>
          </VCardText>
        </VCard>
      </VCol>
    </VRow>
  </div>
</template>
