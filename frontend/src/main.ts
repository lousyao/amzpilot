// AmzPilot 前端入口
// 沿用 MoviePilot 的 Vuetify 主题与设计令牌，业务层为选品库自研。
import '@/@core/utils/compatibility'

import { createApp } from 'vue'
import vuetify from '@/plugins/vuetify'
// 🔴 MP 的 VerticalNav 等布局组件调用 useI18n()，必须装 i18n 插件，
//    否则组件渲染抛错 → 整个侧栏消失（登录后没菜单可点）。
import i18n from '@/plugins/i18n'
import router from '@/router'
import pinia from '@/stores'

import App from '@/App.vue'

import Toast from 'vue-toastification'
import ConfirmDialog from '@/composables/useConfirm'

import DialogCloseBtn from '@/@core/components/DialogCloseBtn.vue'
import ScrollToTopBtn from '@/@core/components/ScrollToTopBtn.vue'
import PageContentTitle from './@core/components/PageContentTitle.vue'

// 样式：MP 的完整主题层（令牌 + 布局 + 通用组件）
import '@/styles/main.scss'

const app = createApp(App)

app.use(pinia)
app.use(vuetify)
app.use(i18n)
app.use(router)

app.component('VDialogCloseBtn', DialogCloseBtn)
app.component('VScrollToTopBtn', ScrollToTopBtn)
app.component('VPageContentTitle', PageContentTitle)

app
  .use(Toast, {
    position: 'bottom-right',
    hideProgressBar: true,
  })
  .use(ConfirmDialog)

app.mount('#app')

// 🔴 Vue 挂载成功后立即移除启动屏。
//    不要依赖 index.html 里的内联 module script —— Vite 构建时会把它
//    转成外部 assets/*.js，内联的 dismiss 代码会丢失，导致卡在 logo。
function dismissBootScreen() {
  const boot = document.getElementById('boot-screen')
  if (!boot) return
  boot.classList.add('fade-out')
  setTimeout(() => boot.remove(), 300)
}
dismissBootScreen()

