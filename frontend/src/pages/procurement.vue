<script setup lang="ts">
/**
 * 采购价匹配 —— 用户规划项 1+3。
 *
 * 参考 MP 过滤规则：按规格硬过滤 + 价格/评分/起订量加权打分，
 * 从候选中选出最优采购价。候选可来自 1688 / 手动录入（数据源可插拔）。
 */
import { matchProcurement } from '@/api/selection'

interface Candidate {
  source: string
  product_title: string
  price: number
  moq: number
  supplier: string
  supplier_score: number
  material: string
  size: string
}

const candidates = ref<Candidate[]>([
  { source: '1688', product_title: '柳编收纳篮 M', price: 12.5, moq: 50, supplier: 'A厂', supplier_score: 4.8, material: '柳编', size: 'M' },
  { source: '1688', product_title: '铁艺收纳篮 M', price: 8.0, moq: 100, supplier: 'B厂', supplier_score: 4.0, material: '铁', size: 'M' },
  { source: 'manual', product_title: '柳编篮 M', price: 14.0, moq: 20, supplier: 'C厂', supplier_score: 4.9, material: '柳编', size: 'M' },
])

const target = ref({ material: '柳编', size: 'M' })
const requireMaterial = ref(true)
const requireSize = ref(true)
const maxPrice = ref<number | null>(null)
const best = ref<Record<string, any> | null>(null)
const loading = ref(false)
const error = ref('')

async function calc() {
  loading.value = true
  error.value = ''
  try {
    const specs: Record<string, string> = {}
    if (target.value.material) specs.material = target.value.material
    if (target.value.size) specs.size = target.value.size
    const require: string[] = []
    if (requireMaterial.value) require.push('material')
    if (requireSize.value) require.push('size')

    best.value = await matchProcurement({
      candidates: candidates.value.map((c) => ({
        source: c.source,
        product_title: c.product_title,
        price: Number(c.price),
        moq: Number(c.moq),
        supplier: c.supplier,
        supplier_score: Number(c.supplier_score),
        specs: { material: c.material, size: c.size },
      })),
      target_specs: specs,
      require_specs: require,
      max_price: maxPrice.value,
    })
  } catch (e: any) {
    error.value = e?.message || '匹配失败'
  } finally {
    loading.value = false
  }
}

function addRow() {
  candidates.value.push({ source: 'manual', product_title: '', price: 0, moq: 1, supplier: '', supplier_score: 0, material: '', size: '' })
}
function removeRow(i: number) { candidates.value.splice(i, 1) }

onMounted(calc)
</script>

<template>
  <div>
    <div class="mb-4">
      <h1 class="text-h5 font-weight-bold">采购价匹配</h1>
      <p class="text-body-2 text-medium-emphasis mb-0">
        按规格硬过滤 + 价格/评分/起订量打分，选出最优采购价 · 候选可来自 1688 或手动录入
      </p>
    </div>

    <VRow>
      <VCol cols="12" md="5">
        <VCard class="mb-4">
          <VCardItem><VCardTitle>目标商品规格</VCardTitle></VCardItem>
          <VCardText>
            <VTextField v-model="target.material" label="材质（如 柳编）" density="compact" variant="outlined" class="mb-2" />
            <VTextField v-model="target.size" label="尺寸（如 M）" density="compact" variant="outlined" class="mb-2" />
            <VCheckbox v-model="requireMaterial" label="材质必须一致（硬条件）" density="compact" hide-details />
            <VCheckbox v-model="requireSize" label="尺寸必须一致（硬条件）" density="compact" hide-details class="mb-2" />
            <VTextField v-model.number="maxPrice" label="采购价上限（可选）" type="number" density="compact" variant="outlined" class="mb-3" />
            <VBtn color="primary" block :loading="loading" prepend-icon="mdi-magnify" @click="calc">匹配最优采购价</VBtn>
          </VCardText>
        </VCard>

        <VCard v-if="best">
          <VCardItem>
            <VCardTitle class="text-success">最优候选</VCardTitle>
            <VCardSubtitle>匹配得分 {{ best.match_score }}</VCardSubtitle>
          </VCardItem>
          <VCardText>
            <div class="text-h6 font-weight-bold">{{ best.supplier }} · ${{ best.price }}</div>
            <div class="text-body-2 mt-2">{{ best.product_title }}</div>
            <div class="text-caption text-medium-emphasis mt-1">
              来源 {{ best.source }} · 起订 {{ best.moq }} · 评分 {{ best.supplier_score }}
            </div>
            <div class="d-flex flex-wrap ga-1 mt-3">
              <VChip v-for="r in best.reasons" :key="r" size="x-small" color="success" variant="tonal">{{ r }}</VChip>
            </div>
          </VCardText>
        </VCard>
        <VAlert v-if="error" type="error" variant="tonal" class="mt-3">{{ error }}</VAlert>
      </VCol>

      <VCol cols="12" md="7">
        <VCard>
          <VCardItem>
            <VCardTitle>采购候选</VCardTitle>
            <template #append><VBtn size="small" variant="text" prepend-icon="mdi-plus" @click="addRow">新增</VBtn></template>
          </VCardItem>
          <VCardText>
            <VTable density="compact">
              <thead>
                <tr><th>来源</th><th>品名</th><th class="text-right">价格</th><th class="text-right">起订</th><th>材质</th><th>尺寸</th><th class="text-right">评分</th><th></th></tr>
              </thead>
              <tbody>
                <tr v-for="(c, i) in candidates" :key="i">
                  <td><VSelect v-model="c.source" :items="['1688','manual','other']" density="compact" hide-details variant="plain" style="min-width: 5rem" /></td>
                  <td><VTextField v-model="c.product_title" density="compact" hide-details variant="plain" style="min-width: 9rem" /></td>
                  <td><VTextField v-model.number="c.price" type="number" density="compact" hide-details variant="plain" style="width: 4rem" /></td>
                  <td><VTextField v-model.number="c.moq" type="number" density="compact" hide-details variant="plain" style="width: 4rem" /></td>
                  <td><VTextField v-model="c.material" density="compact" hide-details variant="plain" style="width: 5rem" /></td>
                  <td><VTextField v-model="c.size" density="compact" hide-details variant="plain" style="width: 3rem" /></td>
                  <td><VTextField v-model.number="c.supplier_score" type="number" density="compact" hide-details variant="plain" style="width: 4rem" /></td>
                  <td><VBtn size="x-small" variant="text" color="error" icon="mdi-delete" @click="removeRow(i)" /></td>
                </tr>
              </tbody>
            </VTable>
          </VCardText>
        </VCard>
      </VCol>
    </VRow>
  </div>
</template>
