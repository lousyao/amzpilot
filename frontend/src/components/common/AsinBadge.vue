<script setup lang="ts">
/**
 * ASIN 徽标：点击直接复制到剪贴板。
 *
 * 🔴 ASIN 是这个系统的商品主键，后面查关键词、看 K 线、写采购单都要用到，
 *    所以每个商品下面都必须显示它，并且点一下就能拿到。
 */
import { ref } from 'vue'

const props = defineProps<{ asin: string }>()

const copied = ref(false)
let timer: any = null

async function copy(e: Event) {
  e.stopPropagation()
  const text = String(props.asin || '').trim()
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    // 老浏览器/非 https 兜底
    const input = document.createElement('textarea')
    input.value = text
    document.body.appendChild(input)
    input.select()
    document.execCommand('copy')
    document.body.removeChild(input)
  }
  copied.value = true
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => (copied.value = false), 1500)
}
</script>

<template>
  <button class="asin-badge" type="button" title="点击复制 ASIN" @click="copy">
    <VIcon size="13" icon="mdi-barcode" />
    <span class="text">{{ asin }}</span>
    <VIcon size="13" :icon="copied ? 'mdi-check' : 'mdi-content-copy'" />
  </button>
</template>

<style scoped>
.asin-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid rgba(var(--v-border-color), 0.45);
  background: rgba(var(--v-theme-on-surface), 0.04);
  color: rgba(var(--v-theme-on-surface), 0.72);
  font-size: 12px;
  line-height: 18px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  cursor: pointer;
  transition: all 0.15s ease;
}

.asin-badge:hover {
  border-color: rgb(var(--v-theme-primary));
  color: rgb(var(--v-theme-primary));
  background: rgba(var(--v-theme-primary), 0.08);
}

.asin-badge .text {
  letter-spacing: 0.3px;
}
</style>
