import { createRouter, createWebHashHistory, type RouteLocationNormalized } from 'vue-router'

/**
 * AmzPilot 路由。
 *
 * 沿用 MoviePilot 的 hash 路由 + 统一布局 + requiresAuth 守卫，
 * 但路由表全部是选品库的业务页面。
 */
const router = createRouter({
  history: createWebHashHistory(import.meta.env.BASE_URL),
  scrollBehavior(to, from, savedPosition) {
    if (to.meta.keepAlive && savedPosition) return savedPosition
    return { top: 0 }
  },
  routes: [
    {
      path: '/',
      redirect: () => {
        // 同样读 localStorage 实时值，避免与 Pinia 内存缓存不同步
        return localStorage.getItem('amzpilot_token') ? '/dashboard' : '/login'
      },
    },
    {
      path: '/',
      component: () => import('../layouts/default.vue'),
      children: [
        {
          path: '/dashboard',
          component: () => import('../pages/dashboard.vue'),
          meta: { keepAlive: true, requiresAuth: true },
        },
        {
          path: '/rankings',
          component: () => import('../pages/rankings.vue'),
          meta: { keepAlive: true, requiresAuth: true },
        },
        {
          path: '/shortlist',
          component: () => import('../pages/shortlist.vue'),
          meta: { keepAlive: true, requiresAuth: true },
        },
        {
          path: '/trends',
          component: () => import('../pages/trends.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/watchlist',
          component: () => import('../pages/watchlist.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/fba',
          component: () => import('../pages/fba.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/procurement',
          component: () => import('../pages/procurement.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/browser',
          component: () => import('../pages/browser.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/categories',
          component: () => import('../pages/categories.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/sites',
          component: () => import('../pages/sites.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/rules',
          component: () => import('../pages/rules.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/settings',
          component: () => import('../pages/settings.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/system',
          redirect: '/settings?tab=system',
        },
        {
          path: '/runs',
          component: () => import('../pages/runs.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/logs',
          component: () => import('../pages/logs.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/users',
          component: () => import('../pages/users.vue'),
          meta: { requiresAuth: true },
        },
        {
          path: '/account',
          component: () => import('../pages/account.vue'),
          meta: { requiresAuth: true },
        },
      ],
    },
    {
      path: '/login',
      component: () => import('../pages/login.vue'),
      meta: { requiresAuth: false },
    },
  ],
})

// 认证守卫
router.beforeEach((to: RouteLocationNormalized, from, next) => {
  // 🔴 直接读 localStorage 实时值，不用 Pinia 内存缓存。
  //    复用标签页时若外部清了 localStorage（或 cookie 过期），
  //    authStore.token 仍是旧值 → 守卫会把已登出的用户留在 dashboard，
  //    或把已登录用户反复弹回 login —— 表现就是「点登录无反应」。
  const token = localStorage.getItem('amzpilot_token') || ''
  const isAuthenticated = !!token

  if (to.meta.requiresAuth && !isAuthenticated) {
    next('/login')
    return
  }
  if (to.path === '/login' && isAuthenticated) {
    next('/dashboard')
    return
  }
  next()
})

export default router
