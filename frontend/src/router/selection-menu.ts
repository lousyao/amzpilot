/**
 * 选品库导航菜单。
 *
 * 结构沿用 MoviePilot 的 NavMenu 契约（header 分组 / to 路由 / icon 图标），
 * 让 MP 的 VerticalNav 组件原样渲染我们的菜单。
 */
import type { NavMenu } from '@/@layouts/types'

/** 主导航菜单（MP 的 getNavMenus 契约）。 */
export function getNavMenus(): NavMenu[] {
  return [
    {
      title: '仪表盘',
      icon: 'mdi-view-dashboard-outline',
      iconColor: 'primary',
      to: '/dashboard',
      header: '开始',
      admin: false,
      footer: true,
    },
    {
      title: 'New Releases 榜单',
      icon: 'mdi-format-list-bulleted',
      iconColor: 'info',
      to: '/rankings',
      header: '开始',
      admin: false,
    },
    {
      title: '优选清单',
      icon: 'mdi-star-outline',
      iconColor: 'warning',
      to: '/shortlist',
      header: '发现',
      admin: false,
    },
    {
      title: '走势分析',
      icon: 'mdi-chart-line',
      iconColor: 'success',
      to: '/trends',
      header: '发现',
      admin: false,
    },
    {
      title: '选品库',
      icon: 'mdi-bookmark-multiple-outline',
      iconColor: 'primary',
      to: '/watchlist',
      header: '组织',
      admin: false,
      footer: true,
    },
    {
      title: '浏览商品',
      icon: 'mdi-web',
      iconColor: 'info',
      to: '/browser',
      header: '组织',
      admin: false,
    },
    {
      title: 'FBA 成本计算',
      icon: 'mdi-calculator',
      iconColor: 'warning',
      to: '/fba',
      header: '组织',
      admin: false,
    },
    {
      title: '采购价匹配',
      icon: 'mdi-truck-delivery',
      iconColor: 'success',
      to: '/procurement',
      header: '组织',
      admin: false,
    },
    {
      title: '采集类目',
      icon: 'mdi-format-list-checks',
      iconColor: 'secondary',
      to: '/categories',
      header: '系统',
      admin: true,
    },
    {
      title: '站点管理',
      icon: 'mdi-earth',
      iconColor: 'secondary',
      to: '/sites',
      header: '系统',
      admin: true,
    },
    {
      title: '筛选规则',
      icon: 'mdi-tune-variant',
      iconColor: 'secondary',
      to: '/rules',
      header: '系统',
      admin: true,
    },
    {
      title: '设置',
      icon: 'mdi-cog-outline',
      iconColor: 'secondary',
      to: '/settings',
      header: '系统',
      admin: true,
    },
    {
      title: '运行记录',
      icon: 'mdi-history',
      iconColor: 'secondary',
      to: '/runs',
      header: '系统',
      admin: true,
    },
    {
      title: '运行日志',
      icon: 'mdi-text-box-outline',
      iconColor: 'secondary',
      to: '/logs',
      header: '系统',
      admin: true,
    },
    {
      title: '用户管理',
      icon: 'mdi-account-group-outline',
      iconColor: 'secondary',
      to: '/users',
      header: '账户',
      admin: true,
    },
    {
      title: '我的账户',
      icon: 'mdi-account-outline',
      iconColor: 'secondary',
      to: '/account',
      header: '账户',
      admin: false,
    },
  ]
}
