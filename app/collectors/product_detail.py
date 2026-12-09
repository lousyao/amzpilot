"""商品详情页抽取：把浏览到的商品页转成结构化实时数据。

🔴 为什么要单独一套抽取（2026-12-08 用户明确要求）：
   「通过浏览商品采集数据到数据库，同时从数据库获取历史数据
   （展示的销量数据是数据库的），采集的实时数据如库存等入库后用于后期统计用」

   所以浏览商品不只是"看个页面"，而是【顺手把该商品的市场数据收进库】：
   - 实时项（当前价格、库存状态、评分、评论数、上架日期）→ 覆盖到商品主表；
   - 时序项（每次采集记一条快照）→ 累积成单品历史序列，
     供后续算销量趋势、价格走势、上榜频次。

🔴 与榜单抽取（``newreleases.EXTRACT_JS``）的分工：
   - 榜单抽取：从 New Releases 卡片列表拿【排名 + 概览字段】，快、批量；
   - 详情抽取：从商品详情页拿【精确价格 / 库存 / 规格 / 卖家】，慢、单个。
   两者共用同一套字段命名，入库时走同一个 upsert 逻辑。

🔴 插件字段（卖家精灵面板）没有就取 null，绝不因缺插件而失败。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# 商品详情页抽取脚本（在页面上下文执行，返回 JSON 可序列化字典）
EXTRACT_PRODUCT_JS = r"""(()=>{
  const out = {
    ok:false, reason:'', asin:null, title:'', brand:'', price:null, listPrice:null,
    rating:null, reviews:null, availability:null, stock:null, seller:null,
    merchant:null, image:null, brandStory:null, dateFirstAvailable:null,
    bsr:null, bsrRanks:[], variations:null, features:[], detailRows:{},
    sales30d:null, revenue30d:null, fbaFee:null, listedDays:null, streetDate:null
  };

  const curPath = location.pathname || '';
  const curTitle = document.title || '';
  const bodyText = document.body.innerText || '';

  // 🔴 验证码 / 机器人校验检测（与榜单抽取保持一致）
  if(/\/checkpoint\//i.test(curPath)
     || /Enter the characters you see below/i.test(bodyText)
     || /api-services-support@amazon\.com/i.test(bodyText)
     || /Robot Check/i.test(curTitle)
     || /automated access/i.test(curTitle)){
    out.reason = 'captcha';
    return out;
  }

  // ---- ASIN：从 URL 或隐藏字段 ----
  const m = curPath.match(/\/dp\/([A-Z0-9]{10})/)
         || curPath.match(/\/gp\/product\/([A-Z0-9]{10})/);
  if(m) out.asin = m[1];
  if(!out.asin){
    const hid = document.querySelector('input[name="ASIN"], input#ASIN');
    if(hid && hid.value) out.asin = hid.value.trim();
  }
  if(!out.asin){ out.reason = 'no-asin'; return out; }

  // ---- 标题 ----
  const titleEl = document.querySelector('#productTitle, #title span, h1#title');
  out.title = titleEl ? titleEl.textContent.trim().slice(0,500) : (document.title||'');

  // ---- 品牌 ----
  const brandEl = document.querySelector('#bylineInfo, #brand, a#brand, #productOverview_feature_div tr');
  if(brandEl){
    const bt = brandEl.textContent || '';
    const bm = bt.match(/Visit the\s+(.+?)\s+Store/i) || bt.match(/Brand:\s*(.+)/i);
    if(bm) out.brand = bm[1].trim().slice(0,120);
  }

  // ---- 价格：多个可能位置，按优先级 ----
  const num = (s)=>{
    if(s==null) return null;
    const t = String(s).replace(/[^0-9.,]/g,'').trim();
    if(!t) return null;
    let v = t;
    if(v.includes(',') && v.includes('.')){
      v = v.lastIndexOf(',') > v.lastIndexOf('.')
        ? v.replace(/\./g,'').replace(',', '.')
        : v.replace(/,/g,'');
    } else if(v.includes(',')){
      v = /,\d{2}$/.test(v) ? v.replace(',', '.') : v.replace(/,/g,'');
    }
    const f = parseFloat(v);
    return isNaN(f) ? null : f;
  };
  const priceSelectors = [
    '#corePriceDisplay_desktop_feature_div .a-price .a-offscreen',
    '#corePrice_feature_div .a-price .a-offscreen',
    '#apex_desktop .a-price .a-offscreen',
    '#priceblock_ourprice', '#priceblock_dealprice', '#priceblock_saleprice',
    '.priceToPay .a-offscreen', '#price_inside_buybox', '#newBuyBoxPrice',
    '.a-price .a-offscreen'
  ];
  for(const sel of priceSelectors){
    const el = document.querySelector(sel);
    if(el){
      const v = num(el.textContent || el.getAttribute('content'));
      if(v != null && v > 0){ out.price = v; break; }
    }
  }
  // 划线价（原价）
  const listEl = document.querySelector(
    '#corePriceDisplay_desktop_feature_div .basisPrice .a-offscreen, ' +
    '.basisPrice .a-offscreen, #listPrice, .priceBlockStrikePriceString'
  );
  if(listEl){
    const v = num(listEl.textContent);
    if(v != null && v > 0) out.listPrice = v;
  }

  // ---- 评分与评论数 ----
  const rateEl = document.querySelector(
    '#acrPopover, #averageCustomerReviews .a-icon-alt, i.a-icon-star .a-icon-alt'
  );
  if(rateEl){
    const rm = (rateEl.textContent||'').match(/([\d.]+)\s*out of 5/);
    if(rm) out.rating = parseFloat(rm[1]);
    else {
      const t = (rateEl.textContent||'').match(/([\d.]+)/);
      if(t) out.rating = parseFloat(t[1]);
    }
  }
  const revEl = document.querySelector('#acrCustomerReviewText, [data-hook="total-review-count"]');
  if(revEl){
    const t = (revEl.textContent||'').replace(/,/g,'').match(/(\d+)/);
    if(t) out.reviews = parseInt(t[1]);
  }

  // ---- 库存 / 可售状态 ----
  const availEl = document.querySelector('#availability, #outOfStock, #exports_desktop_qualifiedBuybox_availability');
  if(availEl){
    const t = (availEl.textContent||'').trim().replace(/\s+/g,' ');
    out.availability = t.slice(0,200);
    // 数量：Only 3 left / Only N left in stock
    const qm = t.match(/only\s+(\d+)\s+left/i);
    if(qm) out.stock = parseInt(qm[1]);
    else if(/in stock/i.test(t)) out.stock = -1;   // -1 = 有货但数量未知
    else if(/unavailable|out of stock|currently unavailable/i.test(t)) out.stock = 0;
  }

  // ---- 卖家 ----
  const sellerEl = document.querySelector(
    '#sellerProfileTriggerId, #merchant-info a, #tabular-buybox .tabular-buybox-text'
  );
  if(sellerEl) out.seller = (sellerEl.textContent||'').trim().slice(0,200);
  const merchantEl = document.querySelector('#merchantInfo, #merchant-info');
  if(merchantEl) out.merchant = (merchantEl.textContent||'').trim().slice(0,200);

  // ---- 主图 ----
  const img = document.querySelector('#landingImage, #imgTagWrapperId img, #main-image');
  if(img){
    const dyn = img.getAttribute('data-a-dynamic-image');
    if(dyn){
      try{
        const obj = JSON.parse(dyn.replace(/&quot;/g,'"'));
        const keys = Object.keys(obj).sort((a,b)=>obj[b]-obj[a]);
        out.image = keys[0] || img.src || null;
      }catch(e){ out.image = img.src || null; }
    } else out.image = img.src || null;
  }

  // ---- 上架日期 ----
  const dfa = document.querySelector('#detailBullets_feature_div, #productDetails_detailBullets_sections1');
  if(dfa){
    const t = dfa.textContent || '';
    const dm = t.match(/Date First Available\s*:?\s*([A-Za-z]+\s+\d{1,2},?\s*\d{4})/);
    if(dm) out.dateFirstAvailable = dm[1].trim();
    const lm = t.match(/(\d+)\s+days? ago/i);
    if(lm) out.listedDays = parseInt(lm[1]);
  }

  // ---- 商品详情表（规格 / BSR / 变体）----
  const rows = document.querySelectorAll(
    '#productDetails_techSpec_section_1 tr, ' +
    '#productDetails_detailBullets_sections1 tr, ' +
    '#productOverview_feature_div tr, ' +
    '.prodDetTable tr'
  );
  for(const r of rows){
    const th = r.querySelector('th, td.a-span3');
    const td = r.querySelector('td');
    if(!th || !td) continue;
    const k = (th.textContent||'').trim().replace(/[:\s]+$/,'');
    const v = (td.textContent||'').trim().replace(/\s+/g,' ').slice(0,300);
    if(!k || !v) continue;
    out.detailRows[k] = v;
    if(/Best Sellers Rank/i.test(k) || /Amazon Best Sellers Rank/i.test(k)){
      // 亚马逊 BSR 是两行：#2,809 in Sports & Outdoors / #22 in Camping Coolers
      // （括号里的 See Top 100 in ... 不是排名行，忽略）
      const ranks = [];
      const re = /#([\d,]+)\s+in\s+([^#()]+)/g;
      let m;
      while((m = re.exec(v)) !== null){
        const name = m[2].replace(/\(.*$/,'').trim();
        if(!name) continue;
        ranks.push({ rank: parseInt(m[1].replace(/,/g,'')), name });
      }
      out.bsrRanks = ranks;
      if(ranks.length) out.bsr = ranks[0].rank;
    }
    if(/Date First Available/i.test(k)) out.dateFirstAvailable = v;
    if(/Item model number/i.test(k)) out.detailRows['Item model number'] = v;
  }
  // 变体数
  const swatches = document.querySelectorAll(
    '#variation_color_name li, #variation_size_name li, #variation_style_name li'
  );
  if(swatches.length) out.variations = swatches.length;

  // ---- 详情 bullet 列表（新版详情页大量字段只在这里，不是表格）----
  //      结构：<li><span class="a-text-bold">Brand: </span><span>ENGEL</span></li>
  const bulletLis = document.querySelectorAll('#detailBullets_feature_div li');
  for(const li of bulletLis){
    const bold = li.querySelector('.a-text-bold');
    if(!bold) continue;
    const k = (bold.textContent||'').trim().replace(/[:\s\u200e\u200f]+$/g,'');
    let v = (li.textContent||'').replace(bold.textContent||'', '').trim().replace(/\s+/g,' ');
    if(!k || !v) continue;
    if(!out.detailRows[k]) out.detailRows[k] = v.slice(0,300);
  }

  // ---- 包装尺寸 / 重量（FBA 计费用「Package Dimensions」，不是本体尺寸）----
  const dfaKey = Object.keys(out.detailRows).find(k => /Date First Available/i.test(k));
  if(dfaKey){
    const dv = String(out.detailRows[dfaKey]);
    if(/[A-Za-z]{3,}\s+\d{1,2},?\s*\d{4}|\d{4}[-\/]\d{1,2}/.test(dv)) out.dateFirstAvailable = dv;
  }
  const dimKey = Object.keys(out.detailRows).find(k => /Package Dimensions/i.test(k))
              || Object.keys(out.detailRows).find(k => /Product Dimensions/i.test(k));
  let dimText = dimKey ? String(out.detailRows[dimKey]) : '';
  // 「Product Dimensions: Product Dimensions」这种只有标题没有数值的行要跳过
  if(!dimText || dimText === dimKey){
    const altKey = Object.keys(out.detailRows).find(
      k => /Dimensions/i.test(k) && !/Product Dimensions/i.test(k)
    );
    if(altKey) dimText = String(out.detailRows[altKey]);
  }
  if(dimText){
    const dm = dimText.match(
      /([\d.]+)\s*(?:"|inches|inch|in\b|cm)?\s*[A-Z]?\s*[x×]\s*([\d.]+)\s*(?:"|inches|inch|in\b|cm)?\s*[A-Z]?\s*[x×]\s*([\d.]+)\s*(inches|inch|in\b|cm|centimeters|\")?/i
    );
    if(dm){
      let l = parseFloat(dm[1]), w = parseFloat(dm[2]), h = parseFloat(dm[3]);
      if(/cm|centimeter/i.test(dm[4] || '')){ l /= 2.54; w /= 2.54; h /= 2.54; }
      out.packageLength = Math.round(l * 100) / 100;
      out.packageWidth = Math.round(w * 100) / 100;
      out.packageHeight = Math.round(h * 100) / 100;
      out.packageFrom = dimKey || 'fallback';
    }
  }
  const weightKey = Object.keys(out.detailRows).find(k => /Item Weight|Package Weight/i.test(k));
  if(weightKey){
    const wm = String(out.detailRows[weightKey]).match(/([\d.]+)\s*(pounds|pound|lbs|lb|ounces|ounce|oz|kilograms|kg|grams|g)\b/i);
    if(wm){
      let n = parseFloat(wm[1]);
      const u = wm[2].toLowerCase();
      if(u.startsWith('ounce') || u === 'oz') n /= 16;
      else if(u.startsWith('kilogram') || u === 'kg') n *= 2.20462;
      else if(u.startsWith('gram') || u === 'g') n /= 453.592;
      out.packageWeightLb = Math.round(n * 100) / 100;
    }
  }

  // ---- 卖点（bullet）----
  const bullets = document.querySelectorAll('#feature-bullets li span.a-list-item');
  for(const b of bullets){
    const t = (b.textContent||'').trim();
    if(t) out.features.push(t.slice(0,300));
    if(out.features.length >= 8) break;
  }

  // ---- 卖家精灵面板（装了插件才有）----
  const panelText = document.body.innerText || '';
  if(/FBA费用|近30天销量|销售额|上架天数|自然搜索词/.test(panelText)){
    const sm = panelText.match(/(?:近30天销量|月销量|销量)[:：]?\s*([\d,]+)/);
    if(sm) out.sales30d = parseInt(sm[1].replace(/,/g,''));
    const rm = panelText.match(/销售额[:：]?\s*\$?\s*([\d,]+(?:\.\d+)?)/);
    if(rm) out.revenue30d = parseFloat(rm[1].replace(/,/g,''));
    const fm = panelText.match(/FBA费用[:：]?\s*\$?\s*([\d,]+(?:\.\d+)?)/);
    if(fm) out.fbaFee = parseFloat(fm[1].replace(/,/g,''));
    const dm2 = panelText.match(/上架天数[:：]?\s*([\d,]+)/);
    if(dm2) out.listedDays = parseInt(dm2[1].replace(/,/g,''));
    const sd = panelText.match(/上架日期[:：]?\s*([\d\-\/]{8,10})/);
    if(sd) out.streetDate = sd[1];
  }

  out.ok = true;
  return out;
})()"""


def parse_product_payload(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把详情页抽取结果整理成入库用的扁平字段。

    Args:
        payload: ``EXTRACT_PRODUCT_JS`` 的返回值。

    Returns:
        含 asin / 价格 / 库存 / 评分等字段的字典；无效时返回空字典。
    """
    if not isinstance(payload, dict) or not payload.get("ok"):
        return {}

    asin = (payload.get("asin") or "").strip().upper()
    if not asin:
        return {}

    from app.services.sites import active_site

    site_base = active_site().base_url

    bsr_ranks = payload.get("bsrRanks") or []
    root = bsr_ranks[0] if bsr_ranks else {}
    sub = bsr_ranks[1] if len(bsr_ranks) > 1 else {}

    return {
        "asin": asin,
        "title": (payload.get("title") or "").strip(),
        "brand": (payload.get("brand") or "").strip(),
        "image_url": (payload.get("image") or "").strip(),
        "product_url": f"{site_base}/dp/{asin}",
        "price": payload.get("price"),
        "list_price": payload.get("listPrice"),
        "rating": payload.get("rating"),
        "reviews": payload.get("reviews"),
        "availability": (payload.get("availability") or "").strip(),
        "stock": payload.get("stock"),
        "seller": (payload.get("seller") or "").strip(),
        "merchant": (payload.get("merchant") or "").strip(),
        "bsr": payload.get("bsr"),
        "bsr_root": root.get("rank"),
        "bsr_root_name": root.get("name") or "",
        "bsr_sub": sub.get("rank"),
        "bsr_sub_name": sub.get("name") or "",
        "variants": payload.get("variations"),
        "listed_days": payload.get("listedDays"),
        "street_date": (payload.get("streetDate") or "").strip(),
        "date_first_available": (payload.get("dateFirstAvailable") or "").strip(),
        "sales_30d": payload.get("sales30d"),
        "revenue_30d": payload.get("revenue30d"),
        "fba_fee": payload.get("fbaFee"),
        "package_length_in": payload.get("packageLength"),
        "package_width_in": payload.get("packageWidth"),
        "package_height_in": payload.get("packageHeight"),
        "package_weight_lb": payload.get("packageWeightLb"),
        "features": payload.get("features") or [],
        "detail_rows": payload.get("detailRows") or {},
    }
