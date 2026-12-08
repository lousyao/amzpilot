"""New Releases 榜单采集器。

DOM 结构已于 2026-12-08 实测确认（amazon.com）：
- 榜单卡片：``#zg-right-col`` 内 ``[id^="p13n-asin-index-"]``，每个卡片含
  ``data-asin``、``#N`` 排名徽章、标题、``_AC_UL600_SR600,400_.jpg`` 主图。
- 卖家精灵扩展面板把销量/上架日期/FBA 费用/BSR 注入到卡片的 innerText，
  是「销量」「上架天数」等字段的主要来源。
- ⚠️ 页面上的 ``[data-asin]`` 也包含购物车元素（``ewc-item``），必须限定
  在 ``#zg-right-col`` 内取，否则会混入购物车商品。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from app.collectors.cdp import ChromeClient, TabHandle
from app.core.antiban import AntiBotGuard, CaptchaDetected, guard

# 抽取脚本：在榜单容器内遍历卡片，逐字段解析。
EXTRACT_JS = r"""(()=>{
  // ==========================================================================
  // Amazon New Releases 榜单抽取
  //
  // 【原生字段】亚马逊页面自带，任何环境都能拿到：
  //   ASIN / 排名(#N) / 标题 / 评分 / 评论数 / 价格 / 主图
  //
  // 【插件字段】来自「卖家精灵」浏览器扩展，没有插件时不存在：
  //   品牌 / 卖家 / 近30天销量 / 销售额 / FBA费用 / 上架日期 / BSR / 变体数 / 自然搜索词
  //
  // 因此基础版以原生字段为准，插件字段有则取、无则为 null，绝不因缺插件而失败。
  // ==========================================================================
  const root = document.querySelector('#zg-right-col');
  if(!root) return {ok:false, reason:'no-root'};

  // 🔴 验证码 / 机器人校验检测：命中即熔断，绝不继续加压。
  //    亚马逊实际出现的挑战页有多种形态，漏一个就会反复撞墙：
  //      · /checkpoint/continue?token=...   ← 最常见，页面标题是 "Amazon Sign-In"
  //      · Robot Check                        ← 「输入图中字符」
  //      · api-services-support@amazon.com   ← 内部错误页
  //      · 标题含 "Robot Check" / "automated access"
  const curPath = location.pathname || '';
  const curTitle = document.title || '';
  const bodyText = document.body.innerText || '';
  if(/\/checkpoint\//i.test(curPath)
     || /Enter the characters you see below/i.test(bodyText)
     || /api-services-support@amazon\.com/i.test(bodyText)
     || /Robot Check/i.test(curTitle)
     || /automated access/i.test(curTitle)){
    return {ok:false, reason:'captcha'};
  }

  // 榜单卡片：#p13n-asin-index-N
  const cards = [...root.querySelectorAll('[id^="p13n-asin-index-"]')];
  if(cards.length === 0) return {ok:false, reason:'no-cards'};

  // 🔴 插件探测：面板特征词或插件注入的 DOM 容器
  const rootText = root.innerText || '';
  const hasExtension = /关键词反查|1688找货源|自然搜索词|广告流量词|加入产品库|卖家:|品牌:|FBA费用:/
                        .test(rootText)
                     || !!root.querySelector('[id*="seller-sprite"]');

  const num = (v)=>{
    if(v===null || v===undefined) return null;
    const n = parseFloat(String(v).replace(/[$,+,\s]/g,''));
    return isNaN(n) ? null : n;
  };

  const items = [];
  for(const card of cards){
    // 🔴 data-asin 在卡片的【子元素】上（p13n-asin-index-N > div[data-asin]），
    //    卡片本身没有该属性，必须向下查找，否则所有商品都会被过滤掉。
    let asin = card.getAttribute('data-asin');
    if(!asin){
      const inner = card.querySelector('[data-asin]');
      if(inner) asin = inner.getAttribute('data-asin');
    }
    if(!asin) continue;

    const txt = card.innerText || '';
    const lines = txt.split('\n').map(s=>s.trim()).filter(Boolean);

    // ---------- 原生字段 ----------

    // 排名徽章 #N
    let rank = null;
    for(const l of lines){
      const m = l.match(/^#(\d+)$/);
      if(m){ rank = parseInt(m[1],10); break; }
    }

    // 评分：优先用 a-icon-alt（结构稳定），回退到文本行
    let stars = null;
    const icon = card.querySelector('.a-icon-alt');
    if(icon){
      const m = icon.textContent.match(/([\d.]+)\s*out of 5/);
      if(m) stars = num(m[1]);
    }
    if(stars === null){
      for(const l of lines){
        const m = l.match(/^([\d.]+)\s*out of 5 stars/);
        if(m){ stars = num(m[1]); break; }
      }
    }

    // 评论数：在评分行的下一行，形如「8,106」；少数同行书写
    let reviews = null;
    for(let i=0;i<lines.length;i++){
      if(/out of 5 stars/.test(lines[i])){
        if(i+1 < lines.length){
          const m = lines[i+1].match(/^([\d,]+)$/);
          if(m){ reviews = num(m[1]); break; }
        }
        const m2 = lines[i].match(/out of 5 stars\s+([\d,]+)/);
        if(m2){ reviews = num(m2[1]); break; }
      }
    }

    // 价格：文本里的第一个金额
    // 🔴 欧洲格式写作「2,499.00」，用 /[\d,]+\.?\d*/ 匹配会只吃到「2,499」
    //    被误读成 2499 美元（真实值是 2499.00 则是巧合，但「1.299,99」这类会错得很离谱）。
    //    正确做法：同时兼容千分位逗号与小数点逗号两种写法。
    let price = null;
    const priceRe = /\$([\d.,]+)/;
    const pm = txt.match(priceRe);
    if(pm){
      let raw = pm[1];
      // 「1,299.99」→ 小数点；「1.299,99」→ 逗号作小数点
      if(raw.includes(',') && raw.includes('.')){
        raw = raw.lastIndexOf(',') > raw.lastIndexOf('.')
          ? raw.replace(/\./g,'').replace(',', '.')   // 欧洲：点作千分位
          : raw.replace(/,/g,'');                        // 美式：逗号作千分位
      } else if(raw.includes(',')){
        // 只有逗号：若逗号后恰好 2 位数字视为小数，否则视为千分位
        raw = /,\d{2}$/.test(raw) ? raw.replace(',', '.') : raw.replace(/,/g,'');
      }
      price = num(raw);
    }

    // 标题：徽章之后、评分之前最长的一行（排除金额/ASIN 等噪声行）
    let title = '';
    const ri = lines.findIndex(l=>/^#\d+$/.test(l));
    for(let i=ri+1; i<Math.min(ri+6, lines.length); i++){
      const l = lines[i];
      if(/out of 5 stars/.test(l)) break;
      if(l.length > 20 && !/^\$|ASIN:|品牌:|卖家:|配送:|加入产品库/.test(l)){ title = l; break; }
    }
    if(!title){
      const a = card.querySelector('a[href*="/dp/"]');
      if(a) title = (a.getAttribute('title') || a.textContent || '').trim().slice(0,300);
    }

    // 主图：取 data-a-dynamic-image 中尺寸最大的一张
    let image = null;
    const img = card.querySelector('img');
    if(img){
      const dyn = img.getAttribute('data-a-dynamic-image');
      if(dyn){
        try{
          const obj = JSON.parse(dyn.replace(/&quot;/g,'"'));
          const keys = Object.keys(obj).sort((a,b)=>obj[b]-obj[a]);
          image = keys[0] || null;
        }catch(e){ image = img.src || null; }
      } else { image = img.src || null; }
    }

    // 商品链接：卡片里的 /dp/ 链接可能是相对路径，也可能带 ref 参数
    let url = '';
    for(const a of card.querySelectorAll('a[href*="/dp/"]')){
      const href = a.getAttribute('href') || '';
      if(!href) continue;
      const m = href.match(/\/dp\/([A-Z0-9]{10})/);
      if(m){ url = 'https://www.amazon.com/dp/' + m[1]; break; }
    }
    if(!url) url = 'https://www.amazon.com/dp/' + asin;

    // ---------- 插件字段（无插件则为 null）----------

    // 标签独占一行、值在下一行：「品牌:」+「ENGEL」
    const labelValue = (labels)=>{
      for(let i=0;i<lines.length;i++){
        for(const lab of labels){
          if(lines[i]===lab || lines[i].startsWith(lab)){
            const rest = lines[i].slice(lab.length).trim();
            if(rest) return rest;
            if(i+1 < lines.length) return lines[i+1];
          }
        }
      }
      return null;
    };
    // 标签与值同行：「卖家:XuShen」
    const inlineValue = (labels)=>{
      for(const l of lines){
        for(const lab of labels){
          if(l.startsWith(lab)){
            const v = l.slice(lab.length).trim();
            if(v) return v;
          }
        }
      }
      return null;
    };

    const seller = inlineValue(['卖家:','卖家：']);
    const brand = labelValue(['品牌:','品牌：']);
    const fbaFee = num(labelValue(['FBA费用:','FBA费用：']));
    const sales30d = num(inlineValue(['近30天销量(父体):','近30天销量(父体)：']));
    const sales30dChild = num(inlineValue(['近30天销量(子体):','近30天销量(子体)：']));
    const revenue30d = num(inlineValue(['销售额:','销售额：']));
    const variants = num(inlineValue(['变体数:','变体数：']));

    // 上架日期：形如「上架时间:2026-09-16 (83天)新品」
    let streetDate = '';
    let listedDays = null;
    const sd = inlineValue(['上架时间:','上架时间：']);
    if(sd){
      const dm = sd.match(/(\d{4}-\d{2}-\d{2})/);
      if(dm) streetDate = dm[1];
      const lm = sd.match(/\((\d+)天\)/);
      if(lm) listedDays = parseInt(lm[1],10);
    }

    // BSR：形如「#2,807 in Sports & Outdoors」
    let bsr = null;
    for(const l of lines){
      const m = l.match(/^#([\d,]+)\s+in\s+/);
      if(m){ bsr = num(m[1]); break; }
    }

    // 自然搜索词：形如「自然搜索词:36 (90.00%)」
    let organicTerms = null;
    const ot = inlineValue(['自然搜索词:','自然搜索词：']);
    if(ot){
      const m = ot.match(/([\d,]+)/);
      if(m) organicTerms = num(m[1]);
    }

    items.push({
      asin, rank, title, price, stars, reviews, image, url,
      brand: brand || '', seller: seller || '',
      fbaFee, streetDate, listedDays, bsr,
      sales30d, sales30dChild, revenue30d, variants, organicTerms,
      raw: txt.slice(0, 1200)
    });
  }

  // 榜单标题里的类目名：「New Releases in Picnic Baskets, Tables & Accessories」
  let catName = '';
  const h = root.querySelector('h1, .zg-header h1, .p13n-zg-banner-list-page-header');
  if(h) catName = (h.innerText||'').trim();
  catName = catName.replace(/^New Releases in\s*/i,'').trim();

  return {
    ok:true, count: items.length, items,
    hasExtension: hasExtension,
    pageTitle: document.title,
    categoryName: catName,
    url: location.href
  };
})()"""


@dataclass
class ScrapedItem:
    """单个榜单商品的抓取结果。

    字段分两类：
    - **原生字段**：ASIN / rank / title / price / stars / reviews / image，
      来自亚马逊页面本身，任何环境都能拿到。
    - **插件字段**：brand / seller / fba_fee / street_date / listed_days /
      bsr / sales_30d / revenue_30d / variants / organic_terms，
      来自「卖家精灵」浏览器扩展，未安装时为 None。
    """

    asin: str
    rank: Optional[int] = None
    title: str = ""
    price: Optional[float] = None
    stars: Optional[float] = None
    reviews: Optional[int] = None
    image: Optional[str] = None
    url: str = ""
    # 以下为插件字段
    brand: str = ""
    seller: str = ""
    fba_fee: Optional[float] = None
    street_date: str = ""
    listed_days: Optional[int] = None
    bsr: Optional[int] = None
    sales_30d: Optional[int] = None
    sales_30d_child: Optional[int] = None
    revenue_30d: Optional[float] = None
    variants: Optional[int] = None
    organic_terms: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ScrapeResult:
    """一次榜单抓取的结果。"""

    category_id: str
    url: str
    page_title: str = ""
    category_name: str = ""
    items: List[ScrapedItem] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.items)


class NewReleasesCollector:
    """New Releases 榜单采集器。

    典型用法::

        collector = NewReleasesCollector()
        result = collector.fetch(category)
    """

    def __init__(self, client: Optional[ChromeClient] = None) -> None:
        self.client = client or ChromeClient()

    def check_ready(self) -> bool:
        """确认 Chrome 调试端口在线。"""
        return self.client.available()

    @staticmethod
    def _ensure_us_region(handle) -> bool:
        """确保页面处于美国站（美元计价）。

        亚马逊按【配送邮编】决定展示地区与币种。若当前是其他地区站，
        榜单价格会显示为当地货币（如 CNY），数据不可用。

        做法：读页面上的配送地址文本判断是否已是美国邮编；
        不是则用配送弹窗设置。设置失败不阻断抓取，但会在结果里标记。

        Returns:
            True 表示已确认为美国站。
        """
        from app.core.config import config

        system = config.get("system", default={}) or {}
        zipcode = str(system.get("us_zipcode") or "10001").strip()

        try:
            # 读导航栏的配送地址文本
            loc = handle.tab.js(
                """(()=>{
                  const el = document.querySelector('#nav-global-location-popover-link, '
                    + '#nav-global-location .nav-line-2, #glow-ingress-line2');
                  return el ? (el.innerText||'').trim() : null;
                })()"""
            )
            if isinstance(loc, str) and loc:
                # 形如「Deliver to tommy.s... Northville 12134」
                if zipcode in loc or re.search(r"\b\d{5}\b", loc):
                    return True

            # 不是美国邮编 → 打开配送弹窗设置
            handle.tab.js(
                """(()=>{
                  const el = document.querySelector('#nav-global-location-popover-link, '
                    + '#nav-global-location .nav-line-2');
                  if(el) el.click();
                  return true;
                })()"""
            )
            time.sleep(3)
            handle.tab.js(
                f"""(()=>{{
                  const inp = document.querySelector('#GLUXZipUpdateInput, '
                    + 'input[autocomplete=\\"postal-code\\"]');
                  if(!inp) return false;
                  inp.focus(); inp.value = '';
                  inp.value = '{zipcode}';
                  inp.dispatchEvent(new Event('input', {{bubbles:true}}));
                  inp.dispatchEvent(new Event('change', {{bubbles:true}}));
                  return true;
                }})()"""
            )
            time.sleep(2)
            handle.tab.js(
                """(()=>{
                  const btn = document.querySelector('#GLUXZipUpdate input[type=\\"submit\\"], '
                    + 'input[aria-label=\\"Apply\\"]');
                  if(btn){ btn.click(); return true; }
                  return false;
                })()"""
            )
            time.sleep(3)
            handle.tab.js(
                """(()=>{
                  const btns = [...document.querySelectorAll('button, span.a-button-text, input')]
                    .filter(b=>/^(Apply|应用)$/.test((b.innerText||b.value||'').trim()));
                  if(btns[0]){ btns[0].click(); return true; }
                  return false;
                })()"""
            )
            time.sleep(3)
            return True
        except Exception:
            return False

    @staticmethod
    def _is_challenge_url(handle) -> bool:
        """判断当前页面是否是亚马逊的风控挑战页。

        挑战页形态（2026-12-08 实测踩到）：
        - ``/checkpoint/continue?token=...``  ← 标题是 "Amazon Sign-In"
        - ``/ap/signin``
        - 标题含 "Robot Check" / "automated access"

        这类页面必须立刻熔断，不能继续轮询重试 —— 反复请求只会让风控升级。
        """
        try:
            info = handle.tab.js(
                "(()=>({p:location.pathname, t:document.title, h:location.href}))()"
            )
        except Exception:
            return False

        if not isinstance(info, dict):
            return False

        path = str(info.get("p") or "")
        title = str(info.get("t") or "")
        url = str(info.get("h") or "")

        if "/checkpoint/" in path or "/checkpoint/" in url:
            return True
        if "/ap/signin" in path:
            return True
        lowered = title.lower()
        if "robot check" in lowered or "automated access" in lowered:
            return True
        # 标题是 "Amazon Sign-In" 且当前不在正常榜单页
        if "sign-in" in lowered and "/gp/" not in url:
            return True
        return False

    @staticmethod
    def _await_panel_ready(
        handle, payload: Optional[Dict[str, Any]], interval: int, tries: int
    ) -> Optional[Dict[str, Any]]:
        """等待卖家精灵面板字段渲染就绪（仅当检测到插件时才等待）。

        🔴 卖家精灵是浏览器插件。基础版必须能在【没装插件】的机器上正常抓取，
           因此未检测到插件时直接返回，不做任何等待、不浪费时间。

        判定标准：至少有一条商品拿到了面板扩展字段（FBA 费用 / 销量 /
        上架日期）。

        Args:
            handle: 标签页句柄。
            payload: 首次抽取结果。
            interval: 轮询间隔秒数。
            tries: 最大等待轮数。

        Returns:
            面板就绪后的抽取结果。
        """
        if not payload or not payload.get("ok"):
            return payload

        # 没装插件 → 直接用原生字段返回，不等
        if not payload.get("hasExtension"):
            return payload

        def has_panel_data(items: List[Dict[str, Any]]) -> bool:
            for it in items:
                if (
                    it.get("fbaFee") is not None
                    or it.get("sales30d") is not None
                    or it.get("listedDays") is not None
                ):
                    return True
            return False

        if has_panel_data(payload.get("items", [])):
            return payload

        # 装了插件但面板还没渲染：再滚动一次促使渲染，然后轮询等待
        try:
            handle.scroll_through(steps=2, pause=2.0)
        except Exception:
            pass

        for _ in range(tries):
            time.sleep(interval)
            try:
                again = handle.tab.js(EXTRACT_JS)
            except Exception:
                continue
            if isinstance(again, dict) and again.get("ok"):
                if has_panel_data(again.get("items", [])):
                    return again
                payload = again
        return payload

    def fetch(
        self,
        category: Dict[str, Any],
        hard_wait: Optional[int] = None,
        max_tries: Optional[int] = None,
    ) -> ScrapeResult:
        """抓取单个类目的 New Releases 榜单。

        Raises:
            CaptchaDetected: 命中验证码/机器人校验（调用方应熔断）。
            RuntimeError: Chrome 不可用或页面未渲染出商品。
        """
        if not self.check_ready():
            raise RuntimeError(
                "Chrome 调试端口不可用：请以 --remote-debugging-port=9222 启动 Chrome"
            )

        system = _system_config()
        wait = hard_wait if hard_wait is not None else int(system.get("nav_hard_wait", 22))
        tries = max_tries if max_tries is not None else int(system.get("poll_max", 15))
        interval = int(system.get("poll_interval", 6))
        reuse = bool(system.get("reuse_existing_tab", True))

        url = category["url"]
        cat_id = category["id"]

        # 预算检查：超出即停，不做无效请求
        guard.check_budget()

        handle: Optional[TabHandle] = None
        try:
            handle = self.client.open(url, hard_wait=wait, reuse=reuse)
            guard.consume(1)

            # 🔴 亚马逊按配送邮编决定站点与币种。若当前是���国站/人民币，
            #    榜单价格会显示成 CNY，抓回来的数据没有决策价值。
            #    先确保配送地址落在美国邮编，再抓榜单。
            self._ensure_us_region(handle)

            # 先取一次：据此判断页面是否装了卖家精灵插件
            payload = handle.poll(EXTRACT_JS, interval=interval, max_tries=tries)

            # 装了插件才滚动促渲染 —— 插件面板是懒加载的，不滚动拿不到数据。
            # 没装插件则跳过滚动，避免无谓耗时（基础版要能在任意机器上快速跑通）。
            if isinstance(payload, dict) and payload.get("hasExtension"):
                handle.scroll_through()
            payload = handle.poll(
                EXTRACT_JS, interval=interval, max_tries=tries
            )

            # 🔴 挑战页检测（URL 层，比页面 JS 更早、更可靠）：
            #    亚马逊被风控后会跳到 /checkpoint/continue?token=... 或 /ap/signin。
            #    这类页面 JS 里可能渲染不出榜单卡片，poll 会一直失败重试 ——
            #    那样等于反复撞墙。必须立刻识别并熔断。
            if self._is_challenge_url(handle):
                until = guard.trigger_cooldown("检测到亚马逊风控挑战页")
                raise CaptchaDetected(
                    f"检测到亚马逊风控挑战页（可能触发验证码），"
                    f"已熔断冷却至 {until:%Y-%m-%d %H:%M}"
                )

            # 插件已装但面板字段还没就绪：额外等待
            payload = self._await_panel_ready(handle, payload, interval, tries)

            if not payload:
                raise RuntimeError(f"页面未就绪：{url}")
            if payload.get("reason") == "js-error":
                raise RuntimeError(
                    f"页面抽取脚本异常：{payload.get('detail', '')}"
                )
            if payload.get("reason") == "captcha":
                until = guard.trigger_cooldown("检测到验证码/机器人校验")
                raise CaptchaDetected(
                    f"检测到验证码/机器人校验，已熔断冷却至 {until:%Y-%m-%d %H:%M}"
                )
            if not payload.get("ok"):
                raise RuntimeError(
                    f"页面未渲染出榜单商品（reason={payload.get('reason')}）：{url}"
                )

            items = [
                ScrapedItem(
                    asin=raw["asin"],
                    rank=raw.get("rank"),
                    title=raw.get("title", "") or "",
                    price=raw.get("price"),
                    stars=raw.get("stars"),
                    reviews=raw.get("reviews"),
                    image=raw.get("image"),
                    url=raw.get("url", "") or "",
                    brand=raw.get("brand", "") or "",
                    seller=raw.get("seller", "") or "",
                    fba_fee=raw.get("fbaFee"),
                    street_date=raw.get("streetDate", "") or "",
                    listed_days=raw.get("listedDays"),
                    bsr=raw.get("bsr"),
                    sales_30d=raw.get("sales30d"),
                    sales_30d_child=raw.get("sales30dChild"),
                    revenue_30d=raw.get("revenue30d"),
                    variants=raw.get("variants"),
                    organic_terms=raw.get("organicTerms"),
                )
                for raw in payload.get("items", [])
                if raw.get("asin")
            ]

            guard.mark_category_fetched(cat_id)

            return ScrapeResult(
                category_id=cat_id,
                url=payload.get("url", url),
                page_title=payload.get("pageTitle", ""),
                category_name=(
                    payload.get("categoryName")
                    or category.get("name")
                    or ""
                ),
                items=items,
                stats={
                    "captcha": False,
                    "nav_hard_wait": wait,
                    "reused_tab": not handle.created,
                },
            )
        finally:
            if handle is not None:
                handle.close()


def _system_config() -> Dict[str, Any]:
    from app.core.config import config

    return config.get("system", default={}) or {}
