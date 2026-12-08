<script setup lang="ts">
/**
 * 系统参数。
 */
import { fetchSystem, saveSystem } from '@/api/selection'

const system = ref<Record<string, any>>({})
const loading = ref(true)
const saving = ref(false)

async function load() {
  loading.value = true
  try {
    system.value = (await fetchSystem()) || {}
  } catch (error) {
    console.error('[system] 加载失败', error)
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    await saveSystem(system.value)
  } catch (error) {
    console.error('[system] 保存失败', error)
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
        <h1 class="text-h5 font-weight-bold">系统参数</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">运行时配置，修改后需重启服务生效</p>
      </div>
      <VBtn color="primary" size="small" :loading="saving" @click="save">保存</VBtn>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <VCard v-else>
      <VCardText>
        <VRow>
          <VCol cols="12" md="6">
            <VTextField v-model="system.us_zipcode" label="美国配送邮编" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model.number="system.nav_hard_wait" label="导航硬等待（秒）" type="number" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model.number="system.poll_max" label="轮询最大次数" type="number" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model.number="system.poll_interval" label="轮询间隔（秒）" type="number" density="compact" variant="outlined" class="mb-3" />
          </VCol>
          <VCol cols="12" md="6">
            <VTextField v-model.number="system.schedule_interval_minutes" label="定时采集周期（分钟）" type="number" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model.number="system.max_categories_per_run" label="单轮最多类目数" type="number" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model.number="system.daily_request_budget" label="每日请求预算" type="number" density="compact" variant="outlined" class="mb-3" />
            <VTextField v-model.number="system.captcha_cooldown_minutes" label="验证码冷却（分钟）" type="number" density="compact" variant="outlined" class="mb-3" />
          </VCol>
        </VRow>
      </VCardText>
    </VCard>
  </div>
</template>
