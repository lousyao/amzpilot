/// <reference types="vitest/config" />

import { fileURLToPath } from 'node:url'
import vue from '@vitejs/plugin-vue'
import vueJsx from '@vitejs/plugin-vue-jsx'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { defineConfig } from 'vite'
import vuetify from 'vite-plugin-vuetify'
import { readFileSync } from 'node:fs'
import { responsiveInputCoreComponentNames } from './src/plugins/vuetify/responsiveInputNames'

// 读取 package.json 获取版本号
const packageJson = JSON.parse(readFileSync('./package.json', 'utf-8'))
const buildTime = new Date().getTime().toString()

/**
 * AmzPilot 前端构建配置。
 *
 * 移植自 MoviePilot 的 vite.config.ts（2026-12-09），
 * 保留 Vuetify 主题 + 自动导入 + 组件自动注册，
 * 去掉与影视业务耦合的部分（模块联邦 / PWA / i18n 插件 / 原生套壳）。
 */
export default defineConfig(() => ({
  base: './',
  plugins: [
    vue(),
    vueJsx(),
    vuetify({
      autoImport: {
        // 全局适配器保留原控件行为，避免模板局部导入绕过菜单生命周期及移动布局。
        ignore: ['VMenu', ...responsiveInputCoreComponentNames],
      },
      styles: {
        configFile: 'src/styles/variables/_vuetify.scss',
      },
    }),
    Components({
      dirs: ['src/@core/components'],
      dts: false,
    }),
    AutoImport({
      imports: ['vue', 'vue-router', '@vueuse/core', '@vueuse/math', 'pinia'],
      vueTemplate: true,
      dts: false,
    }),
  ],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      // 🔴 SCSS 里用的是 @core / @layouts（不带斜杠），必须同时给 vite 与 sass
      '@core': fileURLToPath(new URL('./src/@core', import.meta.url)),
      '@layouts': fileURLToPath(new URL('./src/@layouts', import.meta.url)),
      '@validators': fileURLToPath(new URL('./src/@validators', import.meta.url)),
      '@images': fileURLToPath(new URL('./src/assets/images/', import.meta.url)),
      '@styles': fileURLToPath(new URL('./src/styles/', import.meta.url)),
      // 🔴 '@configured-variables' 指向 _template.scss（forward 了 @core/scss/variables），
      //    不是 _vuetify.scss —— 后者只含 Vuetify 库变量，缺 @core/scss/variables 里的自定义变量。
      '@configured-variables': fileURLToPath(
        new URL('./src/styles/variables/_template.scss', import.meta.url),
      ),
    },
    extensions: ['.js', '.json', '.jsx', '.mjs', '.ts', '.tsx', '.vue'],
  },
  css: {
    preprocessorOptions: {
      scss: {
        // 🔴 SCSS 里的 @core / @layouts / @styles / @configured-variables 等别名
        //    vite 的 resolve.alias 不作用于 Sass —— Sass 只认 loadPaths。
        //    loadPaths 指到 src，Sass 才能把 '@core/scss/...' 解析成 src/@core/scss/...
        loadPaths: [
          fileURLToPath(new URL('./src', import.meta.url)),
          fileURLToPath(new URL('./node_modules', import.meta.url)),
        ],
        // 🔴 Sass 的 @use 只认 loadPaths，不走 vite 的 resolve.alias。
        //    loadPaths 指到 src 后，'@core/scss/xxx' 就能解析成 src/@core/scss/xxx。
        //    唯一例外是 '@configured-variables'（无斜杠）——
        //    它在 src/styles/variables/_vuetify.scss，用 additionalData 注入别名。
        additionalData: `@use "@/styles/variables/_template.scss" as configured-variables;`,
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // 开发时把 API 代理到后端
      '/api': {
        target: 'http://127.0.0.1:3556',
        changeOrigin: true,
      },
    },
  },
  build: {
    // 产物直接给 FastAPI 托管
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 2048,
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ['vue', 'vue-router', 'pinia'],
          vuetify: ['vuetify'],
        },
      },
    },
  },
}))
