/**
 * AmzPilot Helper —— 内容脚本
 *
 * 目标：在【用户自己的浏览器】里，把亚马逊商品页读成结构化数据回传本地库。
 *
 * 能拿三类数据：
 *  1. 原生字段：ASIN / 品牌 / 价格 / 评分 / 评论 / BSR / 上架日期 / 包装尺寸 / 卖家
 *  2. 第三方面板字段：装了卖家精灵/Keepa 类插件时，面板里的近 30 天销量、
 *     销售额、FBA 费用 —— 这是服务端抓取拿不到的部分（要读插件注入的 DOM/文本）
 *  3. 页面可见的卖点 / 详情表
 *
 * 🔴 不伪造：任何字段取不到就留 null，绝不猜。
 */

const PANEL_PATTERNS = {
  sales30d: /(?:近30天销量|月销量|30天销量)[:：]?\s*([\d,]+)/,
  revenue30d: /销售额[:：]?\s*[$¥]?\s*([\d,]+(?:\.\d+)?)/,
  fbaFee: /FBA费用[:：]?\s*[$¥]?\s*([\d,]+(?:\.\d+)?)/,
  listedDays: /上架天数[:：]?\s*([\d,]+)/,
  streetDate: /上架日期[:：]?\s*([\d\-\/]{8,10})/,
}

function num(text) {
  if (text == null) return null
  const t = String(text).replace(/[^0-9.,]/g, '').trim()
  if (!t) return null
  let v = t
  if (v.includes(',') && v.includes('.')) {
    v = v.lastIndexOf(',') > v.lastIndexOf('.') ? v.replace(/\./g, '').replace(',', '.') : v.replace(/,/g, '')
  } else if (v.includes(',')) {
    v = /,\d{2}$/.test(v) ? v.replace(',', '.') : v.replace(/,/g, '')
  }
  const f = parseFloat(v)
  return Number.isNaN(f) ? null : f
}

function detailRows() {
  const rows = {}
  document
    .querySelectorAll(
      '#productDetails_techSpec_section_1 tr, #productDetails_detailBullets_sections1 tr, #productOverview_feature_div tr, .prodDetTable tr',
    )
    .forEach(r => {
      const th = r.querySelector('th, td.a-span3')
      const td = r.querySelector('td')
      if (!th || !td) return
      const k = (th.textContent || '').trim().replace(/[:\s]+$/, '')
      const v = (td.textContent || '').trim().replace(/\s+/g, ' ')
      if (k && v && v !== k) rows[k] = v.slice(0, 300)
    })
  document.querySelectorAll('#detailBullets_feature_div li').forEach(li => {
    const bold = li.querySelector('.a-text-bold')
    if (!bold) return
    const k = (bold.textContent || '').trim().replace(/[:\s\u200e\u200f]+$/g, '')
    const v = (li.textContent || '').replace(bold.textContent || '', '').trim().replace(/\s+/g, ' ')
    if (k && v && !rows[k]) rows[k] = v.slice(0, 300)
  })
  return rows
}

function dimensions(rows) {
  const key = Object.keys(rows).find(k => /Package Dimensions/i.test(k)) || Object.keys(rows).find(k => /Dimensions/i.test(k))
  const text = key ? String(rows[key]) : ''
  const m = text.match(/([\d.]+)\s*(?:"|in|cm)?[A-Z]?\s*[x×]\s*([\d.]+)\s*(?:"|in|cm)?[A-Z]?\s*[x×]\s*([\d.]+)/i)
  if (!m) return {}
  return { package_length_in: Number(m[1]), package_width_in: Number(m[2]), package_height_in: Number(m[3]) }
}

function extract() {
  const path = location.pathname
  const m = path.match(/\/dp\/([A-Z0-9]{10})/) || path.match(/\/gp\/product\/([A-Z0-9]{10})/)
  if (!m) return null
  const asin = m[1]
  const body = document.body.innerText || ''
  if (/Enter the characters you see below/i.test(body)) return { asin, captcha: true }

  const rows = detailRows()
  const dims = dimensions(rows)
  const weightKey = Object.keys(rows).find(k => /Item Weight|Package Weight/i.test(k))
  let weight = null
  if (weightKey) {
    const wm = String(rows[weightKey]).match(/([\d.]+)\s*(pounds|pound|lbs|lb|ounces|ounce|oz|kilograms|kg)\b/i)
    if (wm) {
      let n = parseFloat(wm[1])
      const u = wm[2].toLowerCase()
      if (u.startsWith('ounce') || u === 'oz') n /= 16
      else if (u.startsWith('kilogram') || u === 'kg') n *= 2.20462
      weight = Math.round(n * 100) / 100
    }
  }

  const priceEl = document.querySelector(
    '#corePriceDisplay_desktop_feature_div .a-price .a-offscreen, #corePrice_feature_div .a-price .a-offscreen, #apex_desktop .a-price .a-offscreen, .priceToPay .a-offscreen',
  )
  const brandEl = document.querySelector('#bylineInfo, #brand')
  const brandText = brandEl ? brandEl.textContent || '' : ''
  const brandMatch = brandText.match(/Visit the\s+(.+?)\s+Store/i) || brandText.match(/Brand:\s*(.+)/i)
  const ratingEl = document.querySelector('#acrPopover, #averageCustomerReviews .a-icon-alt')
  const ratingText = ratingEl ? ratingEl.textContent || '' : ''
  const ratingMatch = ratingText.match(/([\d.]+)\s*out of 5/)
  const reviewsEl = document.querySelector('#acrCustomerReviewText')
  const reviewsMatch = reviewsEl ? (reviewsEl.textContent || '').replace(/,/g, '').match(/(\d+)/) : null
  const bsr = rows['Best Sellers Rank'] ? (rows['Best Sellers Rank'].match(/#([\d,]+)/) || [])[1] : null
  const dfa = rows['Date First Available'] || null

  const panel = {}
  for (const [key, re] of Object.entries(PANEL_PATTERNS)) {
    const hit = body.match(re)
    if (hit) panel[key] = key === 'streetDate' ? hit[1] : num(hit[1])
  }

  return {
    asin,
    title: (document.querySelector('#productTitle')?.textContent || document.title || '').trim().slice(0, 500),
    brand: brandMatch ? brandMatch[1].trim().slice(0, 120) : '',
    image_url: document.querySelector('#landingImage')?.src || '',
    product_url: `https://www.amazon.com/dp/${asin}`,
    price: priceEl ? num(priceEl.textContent) : null,
    rating: ratingMatch ? parseFloat(ratingMatch[1]) : null,
    reviews: reviewsMatch ? parseInt(reviewsMatch[1], 10) : null,
    bsr: bsr ? parseInt(String(bsr).replace(/,/g, ''), 10) : null,
    seller: (document.querySelector('#sellerProfileTriggerId')?.textContent || '').trim().slice(0, 200),
    date_first_available: dfa ? String(dfa).slice(0, 64) : '',
    package_weight_lb: weight,
    ...dims,
    ...panel,
    detail_rows: rows,
    features: Array.from(document.querySelectorAll('#feature-bullets li span.a-list-item'))
      .map(x => (x.textContent || '').trim())
      .filter(Boolean)
      .slice(0, 8),
    site: 'us',
    captured_from: 'extension',
  }
}

function send(payload) {
  chrome.runtime.sendMessage({ type: 'amzpilot:ingest', payload }, () => {
    // 后台无响应（服务没开）时静默：不打扰用户浏览
    void chrome.runtime.lastError
  })
}

// 自动上报：每个商品页加载后 2 秒抓一次（同一 ASIN 10 分钟内不重复）
const data = extract()
if (data?.asin && !data.captcha) {
  const key = `sent:${data.asin}`
  chrome.storage.local.get([key], res => {
    const last = Number(res[key] || 0)
    if (Date.now() - last < 10 * 60 * 1000) return
    chrome.storage.local.set({ [key]: Date.now() })
    setTimeout(() => send(data), 2000)
  })
}
