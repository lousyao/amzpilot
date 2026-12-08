<script setup lang="ts">
/**
 * FBA 成本计算 —— 美国站 2026 费率。
 *
 * 🔴 用户规划第 2 项：引入 FBA 成本计算（有现成 EXCEL 模板可参考）。
 *    纯前端试算 → 调后端 domain 层规则（app/domain/fba_fee.py）。
 *    FBA 按【包装尺寸】计费，不是本体尺寸。
 */
import { estimateFba } from '@/api/selection'

const form = ref({
  length_in: 12,
  width_in: 8,
  height_in: 2,
  weight_lb: 2.5,
  price: 29.99,
  purchase_cost: 8.0,
  freight: 2.0,
  is_peak: false,
})

const result = ref<Record<string, any> | null>(null)
const loading = ref(false)
const error = ref('')

async function calc() {
  loading.value = true
  error.value = ''
  try {
    result.value = await estimateFba({
      length_in: Number(form.value.length_in),
      width_in: Number(form.value.width_in),
      height_in: Number(form.value.height_in),
      weight_lb: Number(form.value.weight_lb),
      price: form.value.price ? Number(form.value.price) : null,
      purchase_cost: form.value.purchase_cost ? Number(form.value.purchase_cost) : null,
      freight: form.value.freight ? Number(form.value.freight) : null,
      is_peak: form.value.is_peak,
    })
  } catch (e: any) {
    error.value = e?.message || '计算失败'
  } finally {
    loading.value = false
  }
}

onMounted(calc)
</script>

<template>
  <div>
    <div class="mb-4">
      <h1 class="text-h5 font-weight-bold">FBA 成本计算</h1>
      <p class="text-body-2 text-medium-emphasis mb-0">
        美国站 2026 费率 · 🔴 请填【包装尺寸】而非本体尺寸
      </p>
    </div>

    <VRow>
      <VCol cols="12" md="5">
        <VCard>
          <VCardItem><VCardTitle>商品参数</VCardTitle></VCardItem>
          <VCardText>
            <VRow>
              <VCol cols="4">
                <VTextField v-model.number="form.length_in" label="包装长 (in)" type="number" density="compact" variant="outlined" />
              </VCol>
              <VCol cols="4">
                <VTextField v-model.number="form.width_in" label="包装宽 (in)" type="number" density="compact" variant="outlined" />
              </VCol>
              <VCol cols="4">
                <VTextField v-model.number="form.height_in" label="包装高 (in)" type="number" density="compact" variant="outlined" />
              </VCol>
            </VRow>
            <VTextField v-model.number="form.weight_lb" label="实重 (lb)" type="number" density="compact" variant="outlined" class="mb-2" />
            <VTextField v-model.number="form.price" label="售价 ($)" type="number" density="compact" variant="outlined" class="mb-2" />
            <VTextField v-model.number="form.purchase_cost" label="采购价 ($，1688)" type="number" density="compact" variant="outlined" class="mb-2" />
            <VTextField v-model.number="form.freight" label="头程分摊 ($)" type="number" density="compact" variant="outlined" class="mb-2" />
            <VCheckbox v-model="form.is_peak" label="旺季费率（10/1–12/31）" density="compact" hide-details class="mb-3" />
            <VAlert v-if="error" type="error" variant="tonal" density="compact" class="mb-3">{{ error }}</VAlert>
            <VBtn color="primary" block :loading="loading" prepend-icon="mdi-calculator" @click="calc">计算</VBtn>
          </VCardText>
        </VCard>
      </VCol>

      <VCol cols="12" md="7">
        <VCard v-if="result" class="mb-4">
          <VCardItem>
            <VCardTitle>FBA 配送费</VCardTitle>
            <VCardSubtitle>
              分段：{{ result.segment }} · {{ result.is_low_price ? '低价档' : '标准档' }}
              {{ result.is_peak ? '· 旺季' : '' }}
            </VCardSubtitle>
          </VCardItem>
          <VCardText>
            <VRow>
              <VCol cols="6" md="3">
                <div class="stat-tile">
                  <div class="stat-tile__label">计费重</div>
                  <div class="stat-tile__value num">{{ result.billable_weight_lb }} lb</div>
                </div>
              </VCol>
              <VCol cols="6" md="3">
                <div class="stat-tile">
                  <div class="stat-tile__label">体积重</div>
                  <div class="stat-tile__value num">{{ result.volumetric_weight_lb }} lb</div>
                </div>
              </VCol>
              <VCol cols="6" md="3">
                <div class="stat-tile">
                  <div class="stat-tile__label">基础费</div>
                  <div class="stat-tile__value num">${{ result.base_fee }}</div>
                </div>
              </VCol>
              <VCol cols="6" md="3">
                <div class="stat-tile">
                  <div class="stat-tile__label">附加费 3.5%</div>
                  <div class="stat-tile__value num">${{ result.surcharge }}</div>
                </div>
              </VCol>
            </VRow>
            <div class="text-h4 font-weight-bold text-primary mt-4 num">${{ result.total_fee }}</div>
            <div v-for="note in result.notes" :key="note" class="text-caption text-medium-emphasis mt-1">· {{ note }}</div>
          </VCardText>
        </VCard>

        <VCard v-if="result?.profit">
          <VCardItem>
            <VCardTitle>利润预估</VCardTitle>
            <VCardSubtitle>佣金按 15% 计算</VCardSubtitle>
          </VCardItem>
          <VCardText>
            <VTable density="compact">
              <tbody>
                <tr><td>售价</td><td class="text-right num">${{ result.profit.price }}</td></tr>
                <tr><td>平台佣金 (15%)</td><td class="text-right num">-${{ result.profit.referral_fee }}</td></tr>
                <tr><td>FBA 配送费</td><td class="text-right num">-${{ result.profit.fba_fee }}</td></tr>
                <tr><td>采购价</td><td class="text-right num">-${{ result.profit.purchase_cost ?? 0 }}</td></tr>
                <tr><td>头程分摊</td><td class="text-right num">-${{ result.profit.freight ?? 0 }}</td></tr>
                <tr class="font-weight-bold">
                  <td>净利润</td>
                  <td class="text-right num" :class="result.profit.net_profit >= 0 ? 'text-success' : 'text-error'">
                    ${{ result.profit.net_profit }}
                  </td>
                </tr>
                <tr><td>净利率</td><td class="text-right num">{{ result.profit.net_margin }}%</td></tr>
              </tbody>
            </VTable>
          </VCardText>
        </VCard>
      </VCol>
    </VRow>
  </div>
</template>
