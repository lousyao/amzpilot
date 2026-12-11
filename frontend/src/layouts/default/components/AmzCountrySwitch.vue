<script setup lang="ts">
/**
 * 右上角国家选择：全局切换当前国家。
 *
 * 切换只改变「前端看哪一国 + 该国的三库商品重新入队采集」，
 * 后台定时采集仍由每个站点自己的采集开关与周期决定，美国站不会被停掉。
 */
import { computed, onMounted, ref } from 'vue'
import { useToast } from 'vue-toastification'
import { useAmzSiteStore } from '@/stores'
import type { AmzSite } from '@/api/amz'

const toast = useToast()
const store = useAmzSiteStore()
const menuOpen = ref(false)

const current = computed(() => store.currentSite)
const options = computed(() => store.marketSites)

/** 站点名基本都是「美国/加拿大」这种，取首字做徽标更省空间 */
const badge = computed(() => (current.value?.marketplace || 'US').slice(0, 2))

onMounted(async () => {
  try {
    await store.loadSites()
  } catch {
    /* 站点列表拉取失败不阻塞顶栏，下一次交互再试 */
  }
})

async function choose(site: AmzSite) {
  menuOpen.value = false
  if (site.id === store.siteId) return
  try {
    const result = await store.switchSite(site.id)
    toast.success(
      result?.queued
        ? `已切到${site.name}，${result.queued} 个商品重新排入详情采集`
        : `已切到${site.name}`,
    )
    // 让当前页面重新按新站点取数
    window.dispatchEvent(new CustomEvent('amz-site-changed', { detail: { siteId: site.id } }))
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '切换国家失败')
  }
}
</script>

<template>
  <VMenu
    v-model="menuOpen"
    :close-on-content-click="true"
    location="bottom end"
    offset="8"
    min-width="220"
  >
    <template #activator="{ props: menuProps }">
      <button
        v-bind="menuProps"
        type="button"
        class="amz-country-btn"
        :title="`当前国家：${current?.name || '美国'}（点击切换）`"
        :aria-label="`当前国家：${current?.name || '美国'}，点击切换`"
      >
        <span class="amz-country-btn__badge">{{ badge }}</span>
        <span class="amz-country-btn__name">{{ current?.name || '美国' }}</span>
        <VIcon icon="mdi-chevron-down" size="16" class="amz-country-btn__caret" />
      </button>
    </template>

    <VList density="comfortable">
      <VListSubheader class="text-caption">切换国家 / 站点</VListSubheader>
      <VListItem
        v-for="site in options"
        :key="site.id"
        :active="site.id === store.siteId"
        @click="choose(site)"
      >
        <template #prepend>
          <VChip size="x-small" variant="tonal" color="warning" class="me-2">
            {{ site.marketplace }}
          </VChip>
        </template>
        <VListItemTitle>{{ site.name }}</VListItemTitle>
        <VListItemSubtitle class="text-caption">
          {{ site.currency }} · 商品 {{ site.products || 0 }} · 采集{{ site.collect_enabled ? '开' : '关' }}
        </VListItemSubtitle>
        <template #append>
          <VIcon v-if="site.id === store.siteId" icon="mdi-check" size="18" color="primary" />
        </template>
      </VListItem>
      <VDivider class="my-1" />
      <VListItem to="/site" @click="menuOpen = false">
        <template #prepend>
          <VIcon icon="mdi-storefront-outline" size="18" class="me-2" />
        </template>
        <VListItemTitle class="text-body-2">站点管理</VListItemTitle>
      </VListItem>
    </VList>
  </VMenu>
</template>

<style scoped lang="scss">
.amz-country-btn {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 4px 8px 4px 4px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 999px;
  background: rgba(var(--v-theme-surface), 0.7);
  color: rgba(var(--v-theme-on-surface), 0.86);
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
}

.amz-country-btn:hover {
  border-color: rgba(var(--v-theme-primary), 0.5);
}

.amz-country-btn__badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  block-size: 22px;
  inline-size: 22px;
  border-radius: 50%;
  background: rgb(var(--v-theme-primary));
  color: #fff;
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.02em;
}

.amz-country-btn__name {
  white-space: nowrap;
}

.amz-country-btn__caret {
  opacity: 0.6;
}

@media (width <= 960px) {
  .amz-country-btn__name {
    display: none;
  }
}
</style>
