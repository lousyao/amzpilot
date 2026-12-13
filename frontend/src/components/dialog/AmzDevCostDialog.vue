// @ts-nocheck
<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useToast } from 'vue-toastification'
import {
  createDevCostExport,
  downloadDevCostExport,
  getDevCostExport,
  type DevCostExport,
  type DevCostExportRow,
} from '@/api/amz'

const props = defineProps<{
  modelValue: boolean
  asins: string[]
  siteId?: number
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  generated: [row: DevCostExport]
}>()

const toast = useToast()

interface EditableRow extends DevCostExportRow {
  asin: string
  purchase_price: string
  price: string
  backend_fba: string
  length: string
  width: string
  height: string
  weight: string
  coupon_type: string
  coupon_value: string
  note: string
}

const stage = ref<'form' | 'generating' | 'done' | 'failed'>('form')
const submitting = ref(false)
const rows = ref<EditableRow[]>([])
const bulkPurchase = ref('')
const bulkFba = ref('')
const bulkWeight = ref('')
const task = ref<DevCostExport | null>(null)
const errorText = ref('')
const downloading = ref(false)

let pollTimer: ReturnType<typeof setInterval> | null = null
let pollStarted = 0

const couponTypes = [
  { title: '无', value: '' },
  { title: '百分比 %', value: '百分比' },
  { title: '立减金额', value: '立减' },
]

const summary = computed(() => {
  const filled = rows.value.filter(row => row.purchase_price !== '' || row.backend_fba !== '').length
  return { total: rows.value.length, filled }
})

function blankRow(asin: string): EditableRow {
  return {
    asin,
    purchase_price: '',
    price: '',
    backend_fba: '',
    length: '',
    width: '',
    height: '',
    weight: '',
    coupon_type: '',
    coupon_value: '',
    note: '',
  }
}

watch(
  () => props.modelValue,
  open => {
    if (!open) {
      stopPolling()
      return
    }
    rows.value = (props.asins || []).map(blankRow)
    stage.value = 'form'
    task.value = null
    errorText.value = ''
    bulkPurchase.value = ''
    bulkFba.value = ''
    bulkWeight.value = ''
  },
)

function num(value: string): number | null {
  if (value === '' || value === null || value === undefined) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function applyBulk() {
  rows.value.forEach(row => {
    if (bulkPurchase.value !== '') row.purchase_price = bulkPurchase.value
    if (bulkFba.value !== '') row.backend_fba = bulkFba.value
    if (bulkWeight.value !== '') row.weight = bulkWeight.value
  })
  toast.info('已把这些值填到所有商品，个别不同可再单独改')
}

function payloadRows(): DevCostExportRow[] {
  return rows.value.map(row => ({
    asin: row.asin,
    purchase_price: num(row.purchase_price),
    price: num(row.price),
    backend_fba: num(row.backend_fba),
    length: num(row.length),
    width: num(row.width),
    height: num(row.height),
    weight: num(row.weight),
    coupon_type: row.coupon_type,
    coupon_value: num(row.coupon_value),
    note: row.note,
  }))
}

async function submit() {
  if (!rows.value.length) {
    toast.warning('没有可导出的商品')
    return
  }
  submitting.value = true
  errorText.value = ''
  try {
    const created = await createDevCostExport({
      asins: rows.value.map(row => row.asin),
      rows: payloadRows(),
      site_id: props.siteId,
    })
    task.value = created
    stage.value = 'generating'
    startPolling(created.id)
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '提交生成失败')
  } finally {
    submitting.value = false
  }
}

function startPolling(id: number) {
  stopPolling()
  pollStarted = Date.now()
  pollTimer = setInterval(async () => {
    try {
      const current = await getDevCostExport(id)
      task.value = current
      if (current.status === 'ready') {
        stage.value = 'done'
        emit('generated', current)
        stopPolling()
        void downloadNow()
      } else if (current.status === 'failed' || current.status === 'expired') {
        stage.value = 'failed'
        errorText.value = current.error || '生成失败'
        stopPolling()
      }
    } catch {
      // 生成期间偶发失败不打断，下一轮继续
    }
    if (Date.now() - pollStarted > 90000) {
      stage.value = 'failed'
      errorText.value = '生成超时，请到「成本管理」页查看下载历史'
      stopPolling()
    }
  }, 1500)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function downloadNow() {
  if (!task.value?.can_download) return
  downloading.value = true
  try {
    const blob = await downloadDevCostExport(task.value.id)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = task.value.file_name || '产品开发成本计算.xlsx'
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 4000)
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '下载失败，请到「成本管理」页重试')
  } finally {
    downloading.value = false
  }
}

function back() {
  stage.value = 'form'
  task.value = null
  errorText.value = ''
}

function close() {
  emit('update:modelValue', false)
}

onUnmounted(stopPolling)
</script>

<template>
  <VDialog
    :model-value="modelValue"
    max-width="1080"
    scrollable
    persistent
    @update:model-value="emit('update:modelValue', $event)"
  >
    <VCard class="amz-devcost-dialog">
      <VCardTitle class="d-flex align-center ga-2">
        <VIcon icon="mdi-file-excel-outline" color="success" />
        下载 ASIN · 产品开发成本计算
        <VChip size="x-small" variant="tonal">{{ rows.length }} 件</VChip>
        <VSpacer />
        <VBtn icon="mdi-close" variant="text" size="small" @click="close" />
      </VCardTitle>

      <VDivider />

      <VCardText v-if="stage === 'form'" class="amz-devcost-dialog__body">
        <VAlert type="info" variant="tonal" density="compact" class="mb-3">
          直接点「生成并下载」就用库里已有的采购价、售价和详情尺寸；也可以先在下面把 FBA 费、采购价、重量补齐。
          生成的是《产品开发成本计算》模板，公式和四国 FBA 费率表原样保留。
        </VAlert>

        <div class="amz-devcost-bulk">
          <span class="text-caption text-medium-emphasis">批量填写</span>
          <VTextField v-model="bulkPurchase" type="number" label="采购价 ¥" density="compact" hide-details />
          <VTextField v-model="bulkFba" type="number" label="FBA 费 $" density="compact" hide-details />
          <VTextField v-model="bulkWeight" type="number" label="重量 kg" density="compact" hide-details />
          <VBtn variant="tonal" size="small" color="primary" prepend-icon="mdi-arrow-down-bold-box-outline" @click="applyBulk">
            填到全部
          </VBtn>
          <VSpacer />
          <span class="text-caption text-medium-emphasis">已填 {{ summary.filled }} / {{ summary.total }}</span>
        </div>

        <div class="amz-devcost-scroll">
          <table class="amz-devcost-grid">
            <thead>
              <tr>
                <th class="col-asin">ASIN</th>
                <th>售价 $</th>
                <th>采购价 ¥</th>
                <th>FBA 费 $</th>
                <th>长 cm</th>
                <th>宽 cm</th>
                <th>高 cm</th>
                <th>重 kg</th>
                <th class="col-coupon">优惠类型</th>
                <th>优惠值</th>
                <th class="col-note">备注</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.asin">
                <td class="col-asin">
                  <span class="font-weight-medium">{{ row.asin }}</span>
                </td>
                <td><input v-model="row.price" type="number" step="0.01" class="cell" placeholder="库内" /></td>
                <td><input v-model="row.purchase_price" type="number" step="0.01" class="cell" placeholder="库内" /></td>
                <td><input v-model="row.backend_fba" type="number" step="0.01" class="cell" /></td>
                <td><input v-model="row.length" type="number" step="0.1" class="cell" /></td>
                <td><input v-model="row.width" type="number" step="0.1" class="cell" /></td>
                <td><input v-model="row.height" type="number" step="0.1" class="cell" /></td>
                <td><input v-model="row.weight" type="number" step="0.01" class="cell" /></td>
                <td class="col-coupon">
                  <select v-model="row.coupon_type" class="cell">
                    <option v-for="item in couponTypes" :key="item.value" :value="item.value">{{ item.title }}</option>
                  </select>
                </td>
                <td><input v-model="row.coupon_value" type="number" step="0.01" class="cell" /></td>
                <td class="col-note"><input v-model="row.note" type="text" class="cell" /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </VCardText>

      <VCardText v-else-if="stage === 'generating'" class="amz-devcost-dialog__progress">
        <VProgressCircular indeterminate color="primary" size="42" />
        <div class="text-body-1 font-weight-bold">正在生成成本表…</div>
        <div class="text-caption text-medium-emphasis">
          {{ task?.asin_count || rows.length }} 个商品，公式单元格会在 Excel 打开时重算，通常几秒完成。
        </div>
        <VProgressLinear indeterminate color="primary" class="mt-2" style="width: 320px" />
      </VCardText>

      <VCardText v-else-if="stage === 'done'" class="amz-devcost-dialog__progress">
        <VIcon icon="mdi-check-circle-outline" size="52" color="success" />
        <div class="text-body-1 font-weight-bold">已生成</div>
        <div class="text-caption text-medium-emphasis">
          {{ task?.file_name }} · {{ task?.asin_count }} 件 · 文件保留 7 天
        </div>
        <div class="d-flex ga-2 mt-2">
          <VBtn color="primary" prepend-icon="mdi-download" :loading="downloading" @click="downloadNow">下载文件</VBtn>
          <VBtn variant="text" prepend-icon="mdi-arrow-left" @click="back">再改一批</VBtn>
          <VBtn variant="text" @click="close">关闭</VBtn>
        </div>
      </VCardText>

      <VCardText v-else class="amz-devcost-dialog__progress">
        <VIcon icon="mdi-alert-circle-outline" size="48" color="error" />
        <div class="text-body-1 font-weight-bold">生成失败</div>
        <div class="text-caption text-error">{{ errorText || '未知错误' }}</div>
        <div class="d-flex ga-2 mt-2">
          <VBtn color="primary" variant="tonal" prepend-icon="mdi-arrow-left" @click="back">返回修改</VBtn>
          <VBtn variant="text" @click="close">关闭</VBtn>
        </div>
      </VCardText>

      <template v-if="stage === 'form'">
        <VDivider />
        <VCardActions>
          <span class="text-caption text-medium-emphasis">
            未填的字段用库里已采集的售价、采购价和详情尺寸
          </span>
          <VSpacer />
          <VBtn variant="text" @click="close">取消</VBtn>
          <VBtn color="primary" prepend-icon="mdi-download" :loading="submitting" @click="submit">
            生成并下载
          </VBtn>
        </VCardActions>
      </template>
    </VCard>
  </VDialog>
</template>

<style scoped lang="scss">
.amz-devcost-dialog__body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.amz-devcost-bulk {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;

  > .v-input {
    max-inline-size: 140px;
  }
}

.amz-devcost-scroll {
  overflow-x: auto;
  border: var(--app-surface-border);
  border-radius: 10px;
}

.amz-devcost-grid {
  width: 100%;
  min-inline-size: 900px;
  border-collapse: collapse;
  font-size: 12px;

  th,
  td {
    padding: 4px 6px;
    text-align: start;
    white-space: nowrap;
  }

  th {
    position: sticky;
    inset-block-start: 0;
    font-weight: 600;
    color: rgb(var(--v-theme-on-surface-variant));
    background: rgb(var(--v-theme-surface));
    border-block-end: var(--app-surface-border);
  }

  tbody tr:nth-child(even) {
    background: rgb(var(--v-theme-on-surface) / 2%);
  }

  .col-asin {
    min-inline-size: 110px;
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  }

  .col-coupon {
    min-inline-size: 96px;
  }

  .col-note {
    min-inline-size: 140px;
  }
}

.cell {
  box-sizing: border-box;
  inline-size: 100%;
  min-inline-size: 62px;
  padding: 4px 6px;
  font: inherit;
  color: inherit;
  background: transparent;
  border: 1px solid rgb(var(--v-border-color), var(--v-border-opacity));
  border-radius: 6px;
  outline: none;

  &:focus {
    border-color: rgb(var(--v-theme-primary));
  }
}

.amz-devcost-dialog__progress {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 40px 20px;
  text-align: center;
}
</style>
