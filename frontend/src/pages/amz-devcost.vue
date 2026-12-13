// @ts-nocheck
<script setup lang="ts">
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { useToast } from 'vue-toastification'
import {
  deleteDevCostExport,
  downloadDevCostExport,
  getDevCostSettings,
  listDevCostExports,
  refreshDevCostFx,
  saveDevCostSettings,
  type DevCostExport,
  type DevCostFxItem,
} from '@/api/amz'
import { useAmzSiteStore } from '@/stores'

const toast = useToast()
const siteStore = useAmzSiteStore()

const loading = ref(false)
const saving = ref(false)
const refreshing = ref(false)
const actingId = ref<number | null>(null)
const siteInfo = ref({ id: 0, name: '', marketplace: 'US', currency: 'USD' })

const shippingRate = ref(8)
const shippingOverrides = ref<Record<string, string>>({ US: '', UK: '', DE: '', CA: '' })
const fxMode = ref<'auto' | 'manual'>('auto')
const fxManual = ref<Record<string, string>>({ USD: '', EUR: '', GBP: '', CAD: '' })

const fx = ref<DevCostFxItem[]>([])
const history = ref<DevCostExport[]>([])

let pollTimer: ReturnType<typeof setInterval> | null = null
let isActive = false

const currencyLabels: Record<string, string> = {
  USD: '美元',
  EUR: '欧元',
  GBP: '英镑',
  CAD: '加拿大元',
  JPY: '日元',
  AUD: '澳大利亚元',
  MXN: '墨西哥比索',
  SGD: '新加坡元',
}

const manualCodes = ['USD', 'EUR', 'GBP', 'CAD']
const overrideCodes = [
  { code: 'US', label: '美国' },
  { code: 'UK', label: '英国' },
  { code: 'DE', label: '德国' },
  { code: 'CA', label: '加拿大' },
]

const hasRunning = computed(() =>
  history.value.some(item => item.status === 'pending' || item.status === 'running'),
)

function rateText(value: number | null) {
  return typeof value === 'number' && value > 0 ? value.toFixed(4) : '—'
}

function sizeText(size: number) {
  if (!size) return '—'
  if (size > 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  return `${Math.round(size / 1024)} KB`
}

function statusLabel(status: DevCostExport['status']) {
  switch (status) {
    case 'ready':
      return '可下载'
    case 'running':
      return '生成中'
    case 'pending':
      return '排队中'
    case 'failed':
      return '生成失败'
    case 'expired':
      return '已过期'
    default:
      return status
  }
}

function statusColor(status: DevCostExport['status']) {
  if (status === 'ready') return 'success'
  if (status === 'failed') return 'error'
  if (status === 'expired') return 'default'
  return 'warning'
}

function timeText(value: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function fillForm(data: any) {
  const settings = data?.settings || {}
  siteInfo.value = data?.site || siteInfo.value
  shippingRate.value = Number(settings.shipping_rate ?? 8)
  const overrides: Record<string, string> = { US: '', UK: '', DE: '', CA: '' }
  Object.entries(settings.shipping_overrides || {}).forEach(([key, value]) => {
    overrides[key] = String(value)
  })
  shippingOverrides.value = overrides
  fxMode.value = settings.fx_mode === 'manual' ? 'manual' : 'auto'
  const manual: Record<string, string> = { USD: '', EUR: '', GBP: '', CAD: '' }
  Object.entries(settings.fx_manual || {}).forEach(([key, value]) => {
    manual[key] = String(value)
  })
  fxManual.value = manual
  fx.value = data?.fx || []
  if (Array.isArray(data?.recent)) history.value = data.recent
}

async function load(force = false) {
  if (!isActive && !force) return
  loading.value = true
  try {
    const data = await getDevCostSettings(siteStore.siteId || undefined)
    fillForm(data)
    const list = await listDevCostExports(siteStore.siteId || undefined)
    history.value = list.items || []
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '成本管理配置加载失败', { toastId: 'amz-devcost-load' })
  } finally {
    loading.value = false
  }
  syncPolling()
}

async function save() {
  saving.value = true
  try {
    const overrides: Record<string, number> = {}
    Object.entries(shippingOverrides.value).forEach(([key, value]) => {
      const number = Number(value)
      if (value !== '' && Number.isFinite(number) && number >= 0) overrides[key] = number
    })
    const manual: Record<string, number> = {}
    Object.entries(fxManual.value).forEach(([key, value]) => {
      const number = Number(value)
      if (value !== '' && Number.isFinite(number) && number > 0) manual[key] = number
    })
    const result = await saveDevCostSettings(
      {
        shipping_rate: Number(shippingRate.value) || 0,
        shipping_overrides: overrides,
        fx_mode: fxMode.value,
        fx_manual: manual,
      },
      siteStore.siteId || undefined,
    )
    fillForm({ settings: result.settings, site: siteInfo.value, fx: fx.value, recent: history.value })
    toast.success('已保存')
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '保存失败')
  } finally {
    saving.value = false
  }
}

async function refreshFx() {
  refreshing.value = true
  try {
    const result = await refreshDevCostFx()
    fx.value = result.fx || fx.value
    toast.success('汇率已刷新')
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '汇率刷新失败')
  } finally {
    refreshing.value = false
  }
}

async function download(row: DevCostExport) {
  if (!row.can_download) {
    toast.warning('文件还没生成好或已过期')
    return
  }
  actingId.value = row.id
  try {
    const blob = await downloadDevCostExport(row.id)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = row.file_name || `产品开发成本计算_${row.id}.xlsx`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 4000)
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '下载失败，请稍后重试')
  } finally {
    actingId.value = null
  }
}

async function remove(row: DevCostExport) {
  if (!window.confirm(`删除「${row.file_name || `#${row.id}`}」？文件会一起删掉。`)) return
  actingId.value = row.id
  try {
    await deleteDevCostExport(row.id)
    toast.success('已删除')
    history.value = history.value.filter(item => item.id !== row.id)
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '删除失败')
  } finally {
    actingId.value = null
  }
}

function syncPolling() {
  if (!isActive) {
    stopPolling()
    return
  }
  if (hasRunning.value && !pollTimer) {
    pollTimer = setInterval(async () => {
      if (!isActive) return
      try {
        const list = await listDevCostExports(siteStore.siteId || undefined)
        history.value = list.items || []
      } catch {
        // 轮询失败不打扰用户，下一轮再试
      }
      if (!hasRunning.value) stopPolling()
    }, 3000)
  } else if (!hasRunning.value) {
    stopPolling()
  }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onMounted(() => {
  void siteStore.loadSites().catch(() => null)
  isActive = true
  void load(true)
})

onActivated(() => {
  isActive = true
  void load()
})

onDeactivated(() => {
  isActive = false
  stopPolling()
})

onUnmounted(stopPolling)

watch(
  () => siteStore.siteId,
  (next, prev) => {
    if (!isActive || next === prev) return
    void load(true)
  },
)
</script>

<template>
  <div class="amz-devcost-page">
    <div class="amz-page-head">
      <div class="amz-page-head__main">
        <div class="amz-page-head__title">
          <VIcon icon="mdi-calculator-variant-outline" size="22" class="text-medium-emphasis" />
          <h1 class="text-h5 font-weight-bold ma-0">成本管理</h1>
          <VChip size="small" variant="tonal" color="success">{{ siteInfo.name || siteStore.currentSiteName }}</VChip>
          <VChip size="small" variant="tonal">{{ siteInfo.currency }}</VChip>
        </div>
        <p class="text-body-2 text-medium-emphasis mt-1 mb-0">
          全局海运费与汇率供「下载 ASIN」生成《产品开发成本计算》，生成的文件保留 7 天。
        </p>
      </div>
      <div class="amz-page-head__actions">
        <VBtn variant="text" prepend-icon="mdi-refresh" :loading="loading" @click="load(true)">刷新</VBtn>
        <VBtn color="primary" prepend-icon="mdi-content-save-outline" :loading="saving" @click="save">保存配置</VBtn>
      </div>
    </div>

    <div class="amz-devcost-top">
      <VCard class="amz-devcost-card">
        <VCardTitle class="amz-devcost-card__title">
          <VIcon icon="mdi-ship-wheel" size="20" color="success" />
          海运费（头程）
        </VCardTitle>
        <VCardText class="d-flex flex-column ga-4">
          <VTextField
            v-model="shippingRate"
            type="number"
            min="0"
            step="0.1"
            label="海运费（元/kg）"
            hint="模板第 2 行 I2-L2 的默认值为 8，按商品重量折算头程成本"
            persistent-hint
          />
          <div>
            <div class="text-caption text-medium-emphasis mb-2">分国家覆盖（留空沿用上面的全局值）</div>
            <div class="amz-devcost-grid4">
              <VTextField
                v-for="item in overrideCodes"
                :key="item.code"
                v-model="shippingOverrides[item.code]"
                type="number"
                min="0"
                step="0.1"
                :label="`${item.label} ${item.code}`"
                density="compact"
                hide-details
              />
            </div>
          </div>
          <VDivider />
          <ul class="amz-devcost-notes">
            <li>头程 = 海运费 × 单件重量，由模板 Q 列公式自动算，不用手填金额。</li>
            <li>采购价（元）按当前汇率折成美元，算进 U 列总成本；汇率取「实时汇率」页的中行折算价。</li>
            <li>售价、尺寸、重量留空时用商品库里已采集的详情，库里没有就留空由你补。</li>
            <li>生成的《产品开发成本计算》保留全部公式与四国 FBA 费率表，文件在服务器留 7 天。</li>
          </ul>
        </VCardText>
      </VCard>

      <VCard class="amz-devcost-card">
        <VCardTitle class="amz-devcost-card__title">
          <VIcon icon="mdi-currency-usd" size="20" color="info" />
          汇率
          <VSpacer />
          <VBtn variant="text" size="small" prepend-icon="mdi-refresh" :loading="refreshing" @click="refreshFx">
            刷新汇率
          </VBtn>
        </VCardTitle>
        <VCardText class="d-flex flex-column ga-4">
          <VBtnToggle v-model="fxMode" mandatory color="primary" divided density="comfortable">
            <VBtn value="auto" prepend-icon="mdi-cloud-download-outline">自动（中行牌价）</VBtn>
            <VBtn value="manual" prepend-icon="mdi-pencil-outline">手动填写</VBtn>
          </VBtnToggle>
          <div v-if="fxMode === 'manual'" class="amz-devcost-grid4">
            <VTextField
              v-for="code in manualCodes"
              :key="code"
              v-model="fxManual[code]"
              type="number"
              min="0"
              step="0.0001"
              :label="`1 ${currencyLabels[code]} = ? 元`"
              density="compact"
              hide-details
            />
          </div>
          <VTable density="compact" class="amz-devcost-table">
            <thead>
              <tr>
                <th>币种</th>
                <th class="text-end">1 外币 = 元</th>
                <th>中行发布</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in fx" :key="item.code">
                <td>
                  <span class="font-weight-medium">{{ currencyLabels[item.code] || item.name }}</span>
                  <span class="text-caption text-medium-emphasis ms-1">{{ item.code }}</span>
                </td>
                <td class="text-end font-weight-bold">{{ rateText(item.rate_to_cny) }}</td>
                <td class="text-caption text-medium-emphasis">{{ item.published_at || '—' }}</td>
              </tr>
              <tr v-if="!fx.length">
                <td colspan="3" class="text-caption text-medium-emphasis">
                  还没有汇率数据，点右上「刷新汇率」抓一次中行牌价。
                </td>
              </tr>
            </tbody>
          </VTable>
        </VCardText>
      </VCard>
    </div>

    <VCard class="amz-devcost-card amz-devcost-history">
      <VCardTitle class="amz-devcost-card__title">
        <VIcon icon="mdi-history" size="20" color="warning" />
        下载历史
        <VChip size="x-small" variant="tonal" class="ms-2">{{ history.length }} 条</VChip>
        <VSpacer />
        <span class="text-caption text-medium-emphasis">生成的文件保留 7 天，过期后需重新生成</span>
      </VCardTitle>
      <VCardText>
        <div v-if="!history.length" class="amz-devcost-empty">
          <VIcon icon="mdi-file-excel-outline" size="44" />
          <div class="text-body-2">还没有生成过成本表</div>
          <div class="text-caption text-medium-emphasis">
            到「自选库」勾选商品，点「下载 ASIN」即可生成。
          </div>
        </div>
        <VTable v-else density="compact" class="amz-devcost-table">
          <thead>
            <tr>
              <th>文件</th>
              <th class="text-end">商品数</th>
              <th class="text-end">大小</th>
              <th>状态</th>
              <th>生成时间</th>
              <th class="text-end">剩余</th>
              <th class="text-end">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in history" :key="row.id">
              <td class="amz-devcost-name">{{ row.file_name || `#${row.id}` }}</td>
              <td class="text-end">{{ row.asin_count }}</td>
              <td class="text-end">{{ sizeText(row.file_size) }}</td>
              <td>
                <VChip size="x-small" variant="tonal" :color="statusColor(row.status)">
                  {{ statusLabel(row.status) }}
                </VChip>
                <div v-if="row.error" class="text-caption text-error">{{ row.error }}</div>
              </td>
              <td class="text-caption text-medium-emphasis">{{ timeText(row.created_at) }}</td>
              <td class="text-end text-caption text-medium-emphasis">
                {{ row.status === 'ready' ? `${row.remain_days} 天` : '—' }}
              </td>
              <td class="text-end">
                <VBtn
                  size="small"
                  variant="text"
                  color="primary"
                  prepend-icon="mdi-download"
                  :disabled="!row.can_download"
                  :loading="actingId === row.id"
                  @click="download(row)"
                >
                  下载
                </VBtn>
                <VBtn
                  size="small"
                  variant="text"
                  color="error"
                  :disabled="actingId === row.id"
                  @click="remove(row)"
                >
                  删除
                </VBtn>
              </td>
            </tr>
          </tbody>
        </VTable>
      </VCardText>
    </VCard>
  </div>
</template>

<style scoped lang="scss">
.amz-devcost-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px;
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-end;
  justify-content: space-between;
}

.amz-page-head__title {
  display: flex;
  gap: 8px;
  align-items: center;
}

.amz-page-head__actions {
  display: flex;
  flex: none;
  gap: 8px;
  align-items: center;
}

.amz-devcost-top {
  display: grid;
  grid-template-columns: minmax(320px, 1fr) minmax(360px, 1.15fr);
  gap: 14px;
}

@media (width <= 1100px) {
  .amz-devcost-top {
    grid-template-columns: 1fr;
  }
}

.amz-devcost-card {
  border: var(--app-surface-border);
  border-radius: 14px;
}

.amz-devcost-card__title {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 15px;
  font-weight: 700;
}

.amz-devcost-grid4 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(108px, 1fr));
  gap: 8px;
}

.amz-devcost-notes {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding-inline-start: 18px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
  line-height: 1.6;
}

.amz-devcost-table {
  background: transparent;
}

.amz-devcost-name {
  max-inline-size: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-devcost-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 36px 12px;
  color: rgb(var(--v-theme-on-surface-variant));
  text-align: center;
}
</style>
