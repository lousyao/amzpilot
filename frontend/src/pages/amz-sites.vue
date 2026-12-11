<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import {
  createAmzSite,
  deleteAmzSite,
  getAmzSites,
  syncAmzBrowserCookie,
  testAmzSite,
  toggleAmzSiteCollect,
  updateAmzSite,
  type AmzSite,
  type AmzSitePayload,
} from '@/api/amz'

interface SiteForm {
  role: 'marketplace' | 'supplier'
  name: string
  marketplace: string
  domain: string
  base_url: string
  currency: string
  language: string
  zipcode: string
  cookie: string
  ua: string
  proxy: number
  timeout: number
  request_interval: number
  pri: number
  is_active: boolean
  collect_enabled: boolean
  interval_minutes: number
  max_categories_per_run: number
  tree_max_depth: number
  tree_max_nodes: number
  tree_batch_size: number
  category_root_path: string
  // 货源站点（1688）专属
  interval_seconds: number
  daily_quota: number
  image_search: boolean
  captcha_breaker: number
}

const router = useRouter()
const toast = useToast()
const sites = ref<AmzSite[]>([])
const loading = ref(false)
const saving = ref(false)
const testingId = ref<number | null>(null)
const dialog = ref(false)
const editing = ref<AmzSite | null>(null)
const deleteTarget = ref<AmzSite | null>(null)
const deleteDialog = ref(false)
const deleting = ref(false)
const cookieLoading = ref(false)

const defaultForm = (): SiteForm => ({
  role: 'marketplace',
  name: '美国',
  marketplace: 'US',
  domain: 'www.amazon.com',
  base_url: 'https://www.amazon.com',
  currency: 'USD',
  language: 'en_US',
  zipcode: '10001',
  cookie: 'i18n-prefs=USD; lc-main=en_US',
  ua: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
  proxy: 0,
  timeout: 30,
  request_interval: 2,
  pri: 0,
  is_active: true,
  collect_enabled: true,
  interval_minutes: 2,
  max_categories_per_run: 50,
  tree_max_depth: 8,
  tree_max_nodes: 3000,
  tree_batch_size: 300,
  category_root_path: '/gp/bestsellers',
  interval_seconds: 8,
  daily_quota: 200,
  image_search: true,
  captcha_breaker: 3,
})

const form = reactive<SiteForm>(defaultForm())

const marketSites = computed(() => sites.value.filter(item => (item.role || 'marketplace') === 'marketplace'))
const supplierSites = computed(() => sites.value.filter(item => item.role === 'supplier'))
const activeSites = computed(() => marketSites.value.filter(item => item.is_active).length)
const totalProducts = computed(() => marketSites.value.reduce((sum, item) => sum + (item.products || 0), 0))

function imageSearchOn(site: AmzSite) {
  return Boolean(site.settings?.image_search ?? true)
}

function settingsNumber(site: AmzSite, key: string, fallback: number) {
  const value = Number(site.settings?.[key] ?? fallback)
  return Number.isFinite(value) ? value : fallback
}

function fillForm(site: AmzSite) {
  Object.assign(form, {
    role: site.role === 'supplier' ? 'supplier' : 'marketplace',
    name: site.name,
    marketplace: site.marketplace,
    domain: site.domain,
    base_url: site.base_url,
    currency: site.currency,
    language: site.language,
    zipcode: site.zipcode || '',
    cookie: site.cookie || '',
    ua: site.ua || defaultForm().ua,
    proxy: site.proxy || 0,
    timeout: site.timeout || 30,
    request_interval: site.request_interval || 2,
    pri: site.pri || 0,
    is_active: site.is_active,
    collect_enabled: site.collect_enabled !== false,
    interval_minutes: settingsNumber(site, 'interval_minutes', 2),
    max_categories_per_run: settingsNumber(site, 'max_categories_per_run', 50),
    tree_max_depth: settingsNumber(site, 'tree_max_depth', 8),
    tree_max_nodes: settingsNumber(site, 'tree_max_nodes', 3000),
    tree_batch_size: settingsNumber(site, 'tree_batch_size', 300),
    category_root_path: String(site.settings?.category_root_path || '/gp/bestsellers'),
    interval_seconds: settingsNumber(site, 'interval_seconds', 8),
    daily_quota: settingsNumber(site, 'daily_quota', 200),
    image_search: imageSearchOn(site),
    captcha_breaker: settingsNumber(site, 'captcha_breaker', 3),
  })
}

async function loadSites() {
  loading.value = true
  try {
    sites.value = await getAmzSites()
  } catch (error: any) {
    toast.error(error?.message || '读取 Amazon 站点失败')
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editing.value = null
  Object.assign(form, defaultForm())
  dialog.value = true
}

function openEdit(site: AmzSite) {
  editing.value = site
  fillForm(site)
  dialog.value = true
}

function buildPayload(): AmzSitePayload {
  const base = {
    name: form.name.trim(),
    marketplace: form.marketplace.trim().toUpperCase(),
    domain: form.domain.trim(),
    base_url: form.base_url.trim().replace(/\/+$/, ''),
    currency: form.currency.trim().toUpperCase(),
    language: form.language.trim(),
    zipcode: form.zipcode.trim() || null,
    cookie: form.cookie.trim() || null,
    ua: form.ua.trim() || null,
    proxy: form.proxy,
    timeout: form.timeout,
    request_interval: form.request_interval,
    pri: form.pri,
    is_active: form.is_active,
    collect_enabled: form.role === 'supplier' ? false : form.collect_enabled,
  }
  if (form.role === 'supplier') {
    // 货源站点只写自己的抓取参数，不带 Amazon 采集字段
    return {
      ...base,
      settings: {
        role: 'supplier',
        platform: '1688',
        search_path: '/selloffer/offer_search.htm',
        image_search_path: '/youyuan/index.htm',
        interval_seconds: form.interval_seconds,
        daily_quota: form.daily_quota,
        captcha_breaker: form.captcha_breaker,
        image_search: form.image_search,
        browser_headless: true,
        browser_wait_ms: 3000,
      },
    }
  }
  return {
    ...base,
    settings: {
      role: 'marketplace',
      collect_mode: 'leaves',
      interval_minutes: form.interval_minutes,
      max_categories_per_run: form.max_categories_per_run,
      tree_max_depth: form.tree_max_depth,
      tree_max_nodes: form.tree_max_nodes,
      tree_batch_size: form.tree_batch_size,
      category_root_path: form.category_root_path.trim() || '/gp/bestsellers',
      product_path_template: '/dp/{asin}',
    },
  }
}

async function saveSite() {
  if (!form.name.trim() || !form.marketplace.trim() || !form.base_url.trim()) {
    toast.warning('站点名称、市场代码和站点地址不能为空')
    return
  }
  saving.value = true
  try {
    if (editing.value) {
      await updateAmzSite(editing.value.id, buildPayload())
      toast.success('站点配置已更新')
    } else {
      await createAmzSite(buildPayload())
      toast.success('Amazon 站点已添加')
    }
    dialog.value = false
    await loadSites()
  } catch (error: any) {
    toast.error(error?.message || '站点保存失败')
  } finally {
    saving.value = false
  }
}

async function syncCookie() {
  if (!editing.value) {
    toast.warning('请先保存站点，再读取 Chrome Cookie')
    return
  }
  cookieLoading.value = true
  try {
    const result = await syncAmzBrowserCookie(editing.value.id)
    form.cookie = result.cookie
    toast.success(`已从 Chrome 读取 ${result.names} 个 Cookie，记得保存`)
  } catch (error: any) {
    toast.error(error?.message || '读取 Chrome Cookie 失败，请确认 Chrome 以 9222 调试端口启动')
  } finally {
    cookieLoading.value = false
  }
}

async function testSite(site: AmzSite) {
  testingId.value = site.id
  try {
    const result = await testAmzSite(site.id)
    if (result.success) {
      toast.success(`连接正常，${result.elapsed_ms} ms`)
    } else {
      toast.warning(result.message || '站点连接失败')
    }
    await loadSites()
  } catch (error: any) {
    toast.error(error?.message || '站点测试失败')
  } finally {
    testingId.value = null
  }
}

/** 单站点采集开关：只切换后台是否采集，不影响「启用」与商品库。 */
const togglingId = ref<number | null>(null)

async function toggleCollect(site: AmzSite, enabled: boolean) {
  togglingId.value = site.id
  try {
    const updated = await toggleAmzSiteCollect(site.id, enabled)
    site.collect_enabled = updated.collect_enabled
    toast.success(`${site.name}后台采集已${updated.collect_enabled ? '开启' : '关闭'}`)
  } catch (error: any) {
    toast.error(error?.message || '切换采集开关失败')
  } finally {
    togglingId.value = null
  }
}

function askDelete(site: AmzSite) {
  deleteTarget.value = site
  deleteDialog.value = true
}

async function confirmDelete() {
  if (!deleteTarget.value) return
  deleting.value = true
  try {
    await deleteAmzSite(deleteTarget.value.id)
    toast.success('站点已删除')
    deleteDialog.value = false
    await loadSites()
  } catch (error: any) {
    toast.error(error?.message || '删除失败')
  } finally {
    deleting.value = false
  }
}

function statusColor(site: AmzSite) {
  if (!site.last_test_ok) return site.last_test_ok === false ? 'error' : 'secondary'
  return 'success'
}

function statusText(site: AmzSite) {
  if (site.last_test_ok === true) return '连接正常'
  if (site.last_test_ok === false) return '连接异常'
  return '未测试'
}

onMounted(loadSites)
</script>

<template>
  <div class="amz-sites-page">
    <div class="amz-page-head">
      <div class="amz-page-head__title">
        <VIcon icon="mdi-storefront-outline" size="22" class="text-medium-emphasis" />
        <h1 class="text-h5 font-weight-bold ma-0">站点管理</h1>
      </div>
      <div class="amz-page-head__actions">
        <VBtn color="primary" variant="flat" prepend-icon="mdi-plus" @click="openCreate">
          添加站点
        </VBtn>
      </div>
    </div>

    <VRow class="mb-6">
      <VCol cols="12" sm="4">
        <VCard variant="tonal" color="primary" class="pa-4">
          <div class="text-caption text-medium-emphasis">已配置市场</div>
          <div class="text-h5 font-weight-bold mt-1">{{ marketSites.length }}</div>
          <div class="text-caption mt-1">启用 {{ activeSites }} 个</div>
        </VCard>
      </VCol>
      <VCol cols="12" sm="4">
        <VCard variant="tonal" color="success" class="pa-4">
          <div class="text-caption text-medium-emphasis">本地商品</div>
          <div class="text-h5 font-weight-bold mt-1">{{ totalProducts }}</div>
          <div class="text-caption mt-1">来自 MP 主库采集</div>
        </VCard>
      </VCol>
      <VCol cols="12" sm="4">
        <VCard variant="tonal" color="warning" class="pa-4">
          <div class="text-caption text-medium-emphasis">货源站点</div>
          <div class="text-h5 font-weight-bold mt-1">{{ supplierSites.length }}</div>
          <div class="text-caption mt-1">1688 成本匹配取数渠道</div>
        </VCard>
      </VCol>
    </VRow>

    <div v-if="loading" class="d-flex justify-center py-12">
      <VProgressCircular indeterminate color="primary" />
    </div>

    <template v-else>
      <div class="amz-sites-section">亚马逊站点</div>
      <VRow v-if="marketSites.length" class="mb-6">
        <VCol v-for="site in marketSites" :key="site.id" cols="12" md="6">
        <VCard class="amz-site-card">
          <div class="amz-site-card__head">
            <div class="d-flex align-center ga-3">
              <VAvatar color="warning" variant="tonal" size="44">
                <VIcon icon="mdi-shopping-outline" />
              </VAvatar>
              <div>
                <div class="d-flex align-center ga-2">
                  <span class="text-h6 font-weight-bold">{{ site.name }}</span>
                  <VChip size="x-small" color="warning" variant="flat">{{ site.marketplace }}</VChip>
                  <VChip
                    size="x-small"
                    :color="site.is_active ? 'success' : 'secondary'"
                    variant="tonal"
                  >
                    {{ site.is_active ? '启用' : '停用' }}
                  </VChip>
                  <VChip
                    size="x-small"
                    :color="site.collect_enabled ? 'primary' : 'secondary'"
                    variant="tonal"
                  >
                    采集{{ site.collect_enabled ? '开' : '关' }}
                  </VChip>
                </div>
                <div class="text-caption text-medium-emphasis mt-1">{{ site.domain }}</div>
              </div>
            </div>
            <VChip size="small" :color="statusColor(site)" variant="tonal">
              {{ statusText(site) }}
            </VChip>
          </div>

          <div class="amz-site-card__stats">
            <div>
              <span class="amz-site-card__value">{{ site.categories }}</span>
              <span class="amz-site-card__label">类目节点</span>
            </div>
            <div>
              <span class="amz-site-card__value">{{ site.leaf_categories }}</span>
              <span class="amz-site-card__label">叶子类目</span>
            </div>
            <div>
              <span class="amz-site-card__value">{{ site.products }}</span>
              <span class="amz-site-card__label">已采商品</span>
            </div>
          </div>

          <div class="amz-site-card__meta">
            <div>币种：{{ site.currency }}</div>
            <div>间隔：{{ site.request_interval }}s</div>
            <div>采集周期：{{ settingsNumber(site, 'interval_minutes', 2) }} 分钟</div>
            <div>最近采集：{{ site.last_collect_at ? site.last_collect_at.slice(0, 16).replace('T', ' ') : '未采集' }}</div>
          </div>

          <div v-if="site.last_error && !site.last_test_ok" class="amz-site-card__error">
            {{ site.last_error }}
          </div>

          <div class="amz-site-card__actions">
            <VBtn size="small" variant="tonal" color="info" prepend-icon="mdi-lan-connect" :loading="testingId === site.id" @click="testSite(site)">
              测试连接
            </VBtn>
            <VBtn size="small" variant="tonal" color="primary" prepend-icon="mdi-database-search" @click="router.push(`/amz/collection?site=${site.id}`)">
              去采集
            </VBtn>
            <VSwitch
              :model-value="site.collect_enabled"
              :loading="togglingId === site.id"
              color="primary"
              density="compact"
              hide-details
              label="后台采集"
              class="amz-site-card__switch"
              @update:model-value="value => toggleCollect(site, Boolean(value))"
            />
            <VSpacer />
            <VBtn size="small" variant="text" icon="mdi-pencil-outline" @click="openEdit(site)" />
            <VBtn size="small" variant="text" color="error" icon="mdi-trash-can-outline" @click="askDelete(site)" />
          </div>
        </VCard>
      </VCol>
    </VRow>

      <VCard v-else class="pa-12 text-center mb-6" variant="tonal">
        <VIcon icon="mdi-amazon" size="54" color="warning" />
        <div class="text-h6 mt-4">还没有 Amazon 站点</div>
        <div class="text-medium-emphasis mt-2">先添加美国站，再同步类目树并采集叶子商品。</div>
        <VBtn class="mt-5" color="primary" prepend-icon="mdi-plus" @click="openCreate">添加站点</VBtn>
      </VCard>

      <div class="amz-sites-section">货源站点</div>
      <VRow v-if="supplierSites.length" class="mb-6">
        <VCol v-for="site in supplierSites" :key="site.id" cols="12" md="6">
          <VCard class="amz-site-card">
            <div class="amz-site-card__head">
              <div class="d-flex align-center ga-3">
                <VAvatar color="warning" variant="tonal" size="44">
                  <VIcon icon="mdi-factory" />
                </VAvatar>
                <div>
                  <div class="d-flex align-center ga-2">
                    <span class="text-h6 font-weight-bold">{{ site.name }}</span>
                    <VChip size="x-small" color="warning" variant="flat">货源平台</VChip>
                    <VChip
                      size="x-small"
                      :color="site.is_active ? 'success' : 'secondary'"
                      variant="tonal"
                    >
                      {{ site.is_active ? '启用' : '停用' }}
                    </VChip>
                  </div>
                  <div class="text-caption text-medium-emphasis mt-1">{{ site.domain }}</div>
                </div>
              </div>
              <VChip size="small" :color="statusColor(site)" variant="tonal">
                {{ statusText(site) }}
              </VChip>
            </div>

            <div class="amz-site-card__stats">
              <div>
                <span class="amz-site-card__value">{{ settingsNumber(site, 'interval_seconds', 8) }}s</span>
                <span class="amz-site-card__label">抓取间隔</span>
              </div>
              <div>
                <span class="amz-site-card__value">{{ settingsNumber(site, 'daily_quota', 200) }}</span>
                <span class="amz-site-card__label">每日配额</span>
              </div>
              <div>
                <span class="amz-site-card__value">{{ imageSearchOn(site) ? '开' : '关' }}</span>
                <span class="amz-site-card__label">以图搜货</span>
              </div>
            </div>

            <div class="amz-site-card__meta">
              <div>币种：{{ site.currency }}</div>
              <div>Cookie：{{ site.cookie ? '已配置' : '未配置' }}</div>
              <div>熔断阈值：连续 {{ settingsNumber(site, 'captcha_breaker', 3) }} 次验证码</div>
              <div>用途：为 Amazon 商品匹配 1688 货源成本</div>
            </div>

            <div v-if="site.last_error && !site.last_test_ok" class="amz-site-card__error">
              {{ site.last_error }}
            </div>

            <div class="amz-site-card__actions">
              <VBtn size="small" variant="tonal" color="info" prepend-icon="mdi-lan-connect" :loading="testingId === site.id" @click="testSite(site)">
                测试连接
              </VBtn>
              <VSpacer />
              <VBtn size="small" variant="text" icon="mdi-pencil-outline" @click="openEdit(site)" />
              <VBtn size="small" variant="text" color="error" icon="mdi-trash-can-outline" @click="askDelete(site)" />
            </div>
          </VCard>
        </VCol>
      </VRow>
      <VCard v-else class="pa-10 text-center" variant="tonal">
        <VIcon icon="mdi-factory" size="48" color="warning" />
        <div class="text-subtitle-1 mt-3">还没有货源站点</div>
        <div class="text-medium-emphasis mt-1">1688 站点会在首次打开本页时自动创建，可在此配置 Cookie 与抓取节奏。</div>
      </VCard>
    </template>

    <VDialog v-model="dialog" max-width="760" scrollable>
      <VCard>
        <VCardTitle class="d-flex align-center justify-space-between">
          <span>{{ editing ? (form.role === 'supplier' ? '编辑货源站点' : '编辑 Amazon 站点') : '添加 Amazon 站点' }}</span>
          <VBtn icon="mdi-close" variant="text" @click="dialog = false" />
        </VCardTitle>
        <VDivider />
        <VCardText class="pa-6">
          <VRow>
            <VCol cols="12" sm="6">
              <VTextField v-model="form.name" label="站点名称" placeholder="美国" />
            </VCol>
            <VCol v-if="form.role === 'marketplace'" cols="12" sm="3">
              <VTextField v-model="form.marketplace" label="市场代码" placeholder="US" />
            </VCol>
            <VCol cols="12" :sm="form.role === 'supplier' ? 9 : 3">
              <VTextField v-model="form.currency" label="币种" placeholder="USD" />
            </VCol>
            <VCol cols="12" sm="6">
              <VTextField v-model="form.domain" label="主域名" placeholder="www.amazon.com" />
            </VCol>
            <VCol cols="12" sm="6">
              <VTextField v-model="form.base_url" label="站点根地址" placeholder="https://www.amazon.com" />
            </VCol>
            <VCol cols="12" sm="4">
              <VTextField v-model="form.language" label="语言" placeholder="en_US" />
            </VCol>
            <VCol v-if="form.role === 'marketplace'" cols="12" sm="4">
              <VTextField v-model="form.zipcode" label="邮编" placeholder="10001" />
            </VCol>
            <VCol cols="12" sm="4">
              <VTextField v-model.number="form.pri" type="number" label="站点优先级" />
            </VCol>
            <VCol cols="12">
              <VTextarea
                v-model="form.cookie"
                label="浏览器 Cookie"
                rows="3"
                auto-grow
                :placeholder="form.role === 'supplier' ? '从已登录 1688 的浏览器复制；图搜与搜索页都需要登录态' : '从已登录 Amazon 的浏览器复制；没有可留空'"
              />
              <div class="d-flex justify-end mt-2">
                <VBtn
                  size="small"
                  variant="tonal"
                  color="info"
                  prepend-icon="mdi-google-chrome"
                  :disabled="!editing"
                  :loading="cookieLoading"
                  @click="syncCookie"
                >
                  从 Chrome 读取 Cookie
                </VBtn>
              </div>
            </VCol>
            <VCol cols="12">
              <VTextarea v-model="form.ua" label="User-Agent" rows="2" auto-grow />
            </VCol>
            <VCol cols="12" sm="4">
              <VTextField v-model.number="form.request_interval" type="number" step="0.5" min="0.5" label="请求间隔（秒）" />
            </VCol>
            <VCol cols="12" sm="4">
              <VTextField v-model.number="form.timeout" type="number" min="5" label="超时（秒）" />
            </VCol>
            <VCol cols="12" sm="4" class="d-flex align-center">
              <VSwitch v-model="form.proxy" :true-value="1" :false-value="0" label="使用系统代理" />
            </VCol>
            <VCol cols="12">
              <VDivider class="my-2" />
              <div class="text-subtitle-2 mb-2">
                {{ form.role === 'supplier' ? '抓取参数（1688 风控）' : '采集参数' }}
              </div>
            </VCol>
            <template v-if="form.role === 'supplier'">
              <VCol cols="12" sm="4">
                <VTextField
                  v-model.number="form.interval_seconds"
                  type="number"
                  min="5"
                  label="抓取间隔（秒）"
                  hint="单账号串行，建议不低于 8 秒"
                  persistent-hint
                />
              </VCol>
              <VCol cols="12" sm="4">
                <VTextField
                  v-model.number="form.daily_quota"
                  type="number"
                  min="1"
                  label="每日抓取配额"
                  hint="超限当天停止"
                  persistent-hint
                />
              </VCol>
              <VCol cols="12" sm="4">
                <VTextField
                  v-model.number="form.captcha_breaker"
                  type="number"
                  min="1"
                  label="熔断阈值（次）"
                  hint="连续验证码达到即熔断"
                  persistent-hint
                />
              </VCol>
              <VCol cols="12">
                <VSwitch v-model="form.image_search" label="启用 1688 以图搜货" color="warning" />
              </VCol>
            </template>
            <template v-else>
              <VCol cols="12" sm="6">
                <VTextField v-model.number="form.interval_minutes" type="number" min="1" label="采集周期（分钟）" />
              </VCol>
              <VCol cols="12" sm="6">
                <VTextField v-model.number="form.max_categories_per_run" type="number" min="1" label="每次采集叶子类目数" />
              </VCol>
              <VCol cols="12" sm="6">
                <VTextField v-model.number="form.tree_max_depth" type="number" min="1" label="类目树最大深度" />
              </VCol>
              <VCol cols="12" sm="6">
                <VTextField v-model.number="form.tree_max_nodes" type="number" min="1" label="类目树节点上限" />
              </VCol>
              <VCol cols="12" sm="6">
                <VTextField
                  v-model.number="form.tree_batch_size"
                  type="number"
                  min="1"
                  label="每轮类目页数"
                  hint="每 30 分钟推进一批，避免长时间连续请求"
                  persistent-hint
                />
              </VCol>
              <VCol cols="12">
                <VTextField v-model="form.category_root_path" label="榜单根路径" placeholder="/gp/bestsellers" />
              </VCol>
            </template>
            <VCol cols="12" class="d-flex align-center ga-6">
              <VSwitch v-model="form.is_active" label="启用该站点" color="success" hide-details />
              <VSwitch
                v-if="form.role === 'marketplace'"
                v-model="form.collect_enabled"
                label="参与后台定时采集"
                color="primary"
                hide-details
                hint="关闭后仍可在右上角切到该国手动采集，但不参与定时采集"
                persistent-hint
              />
            </VCol>
          </VRow>
        </VCardText>
        <VDivider />
        <VCardActions class="pa-4">
          <VSpacer />
          <VBtn variant="text" @click="dialog = false">取消</VBtn>
          <VBtn color="primary" variant="flat" :loading="saving" @click="saveSite">保存</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>

    <VDialog v-model="deleteDialog" max-width="420">
      <VCard>
        <VCardTitle>删除站点</VCardTitle>
        <VCardText>
          确定删除「{{ deleteTarget?.name }}」的站点配置吗？历史商品和类目数据不会被删除。
        </VCardText>
        <VCardActions>
          <VSpacer />
          <VBtn variant="text" @click="deleteDialog = false">取消</VBtn>
          <VBtn color="error" variant="flat" :loading="deleting" @click="confirmDelete">删除</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>
  </div>
</template>

<style scoped lang="scss">
.amz-sites-page {
  padding-block-end: var(--mp-bottom-clearance);
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: center;
  justify-content: space-between;
  margin-block-end: 22px;
}

.amz-page-head__title {
  display: flex;
  gap: 8px;
  align-items: center;
}

.amz-page-head__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.amz-sites-section {
  margin-block: 4px 12px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.amz-site-card {
  height: 100%;
  padding: 20px;
  border: 1px solid rgba(var(--v-border-color), 0.55);
}

.amz-site-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.amz-site-card__stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
  margin: 18px 0 14px;
  padding: 14px;
  border-radius: 12px;
  background: rgba(var(--v-theme-surface-variant), 0.45);
}

.amz-site-card__stats > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.amz-site-card__value {
  font-size: 20px;
  font-weight: 800;
}

.amz-site-card__label {
  font-size: 11px;
  color: rgba(var(--v-theme-on-surface), 0.58);
}

.amz-site-card__meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 12px;
  font-size: 12px;
  color: rgba(var(--v-theme-on-surface), 0.62);
}

.amz-site-card__error {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  color: rgb(var(--v-theme-error));
  background: rgba(var(--v-theme-error), 0.08);
  font-size: 12px;
}

.amz-site-card__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 16px;
}

.amz-site-card__switch {
  flex: 0 0 auto;
  margin-inline-start: 4px;
}

.amz-site-card__switch :deep(.v-label) {
  font-size: 12px;
  opacity: 0.75;
}
</style>
