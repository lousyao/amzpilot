<script setup lang="ts">
import logoSvg from '@images/logo.svg?raw'

const props = withDefaults(
  defineProps<{
    /** 装饰模式不重复暴露图像语义，适用于已有外层可访问名称的复合标识。 */
    decorative?: boolean
  }>(),
  {
    decorative: false,
  },
)
</script>

<template>
  <span
    class="theme-logo-mark"
    :role="props.decorative ? undefined : 'img'"
    :aria-label="props.decorative ? undefined : 'AmzPilot'"
    :aria-hidden="props.decorative || undefined"
  >
    <span class="theme-logo-mark__svg" v-html="logoSvg" />
  </span>
</template>

<style scoped lang="scss">
.theme-logo-mark {
  display: inline-block;
  flex: none;
  block-size: 3em;
  inline-size: 3em;
}

.theme-logo-mark__svg,
.theme-logo-mark__svg :deep(svg) {
  display: block;
  block-size: 100%;
  inline-size: 100%;
}
</style>
