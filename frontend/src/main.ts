// AmzPilot 前端入口
// 沿用 MoviePilot 的 Vuetify 主题与设计令牌，业务层为选品库自研。
import '@/@core/utils/compatibility'

import { createApp } from 'vue'
import vuetify from '@/plugins/vuetify'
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
