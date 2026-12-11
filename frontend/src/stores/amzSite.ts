/**
 * 全局「当前国家」状态。
 *
 * 右上角国家选择与各 AMZ 页面共用：切换后所有按站点隔离的接口
 * （三库、待确认、日历、仪表盘统计、详情）都跟着走，
 * 并且会把该站点三库的商品重新排入详情采集队列。
 *
 * 只影响前端看哪一国、采哪一国的商品库；后台定时采集仍按每个站点
 * 自己的「采集开关 + 周期」独立运行，切国家不会停掉美国站的采集。
 */
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { getAmzSites, refreshAmzLibraries, type AmzSite } from '@/api/amz'

const STORAGE_KEY = 'amz-current-site-id'

function readStoredId(): number | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const value = raw ? Number(raw) : NaN
    return Number.isFinite(value) && value > 0 ? value : null
  } catch {
    return null
  }
}

export const useAmzSiteStore = defineStore('amzSite', () => {
  const sites = ref<AmzSite[]>([])
  const siteId = ref<number | null>(readStoredId())
  const loading = ref(false)
  const loaded = ref(false)
  const switching = ref(false)

  /** 只有亚马逊市场站点参与国家切换，1688 货源站不在其中 */
  const marketSites = computed(() =>
    sites.value.filter(site => (site.role || 'marketplace') === 'marketplace'),
  )
  const currentSite = computed(
    () => marketSites.value.find(site => site.id === siteId.value) || marketSites.value[0] || null,
  )
  const currentSiteName = computed(() => currentSite.value?.name || '美国')
  const marketplace = computed(() => currentSite.value?.marketplace || 'US')
  const currency = computed(() => currentSite.value?.currency || 'USD')

  function persist(id: number | null) {
    try {
      if (id) localStorage.setItem(STORAGE_KEY, String(id))
      else localStorage.removeItem(STORAGE_KEY)
    } catch {
      /* 隐私模式下 localStorage 可能不可写，忽略即可 */
    }
  }

  /** 拉取站点列表；首次调用会顺带让后端补建美国/加拿大站 */
  async function loadSites(force = false) {
    if (loaded.value && !force) return sites.value
    loading.value = true
    try {
      sites.value = await getAmzSites()
      loaded.value = true
      // 上次选中的站点被删了，回落到第一个可用市场站
      if (!marketSites.value.some(site => site.id === siteId.value)) {
        siteId.value = marketSites.value[0]?.id ?? null
        persist(siteId.value)
      }
    } finally {
      loading.value = false
    }
    return sites.value
  }

  function setSite(id: number | null) {
    siteId.value = id
    persist(id)
  }

  /**
   * 切换国家：先落状态，再把该站点三库的商品排入详情队列。
   * 返回后端入队结果，供页面提示“已排入 N 个商品”。
   */
  async function switchSite(id: number, options: { refresh?: boolean; force?: boolean } = {}) {
    setSite(id)
    if (options.refresh === false) return null
    switching.value = true
    try {
      return await refreshAmzLibraries({ site_id: id, force: Boolean(options.force) })
    } finally {
      switching.value = false
    }
  }

  return {
    sites,
    marketSites,
    siteId,
    currentSite,
    currentSiteName,
    marketplace,
    currency,
    loading,
    loaded,
    switching,
    loadSites,
    setSite,
    switchSite,
  }
})
