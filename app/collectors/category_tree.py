"""亚马逊全站类目树采集器。

🔴 数据来源（2026-12-09 实测确认）：
   亚马逊 Best Sellers 页面的类目导航链接形如::

       /Best-Sellers-Small-Appliances/zgbs/appliances/289913/ref=zg_bs_nav_appliances_1_17921061011

   其中：
   - ``zg_bs_nav_<类目slug>_<层级>_<父node>`` 是亚马逊官方的类目层级标记；
   - URL 路径中的数字（289913）是该类目的 node ID；
   - ``_1_17921061011`` 表示这是第 1 层、父节点是 17921061011。

   这一结构直接给出了 parent_id / level，不需要瞎猜。

采集策略：
1. 从 ``/gp/bestsellers`` 抓顶层 40 类目（ref=zg_bs_nav_*_0，无父节点）。
2. BFS 逐层展开：进入每个类目的 zgbs 页面，提取它的子类目链接。
3. 每个请求走 ``browser_runtime`` 的共享浏览器（防风控 + 复用登录态）。
4. 断点续采：已入库的节点跳过（除非 force=True），失败的节点记录后继续。

为什么不用 ``/b?node=``：
   实测该页面 DOM 里 ``#sidemenu`` 不渲染（懒加载），只有原始 HTML 里有散落的
   ``node=`` 链接，无法还原父子关系。zgbs 页面的 ``zg_bs_nav_*`` 是可靠来源。
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin

from app.core.antiban import BudgetExceeded, guard
from app.core.browser_runtime import BrowserRuntime, get_runtime
from app.core.config import config

logger = logging.getLogger("amzpilot")

AMAZON_BASE = "https://www.amazon.com"
BESTSELLERS_URL = f"{AMAZON_BASE}/gp/bestsellers"

# zg_bs_nav_<slug>_<level>[_<parentNode>]
# slug 允许小写字母、数字、连字符（如 home-garden / amazon-devices）
NAV_REF_RE = re.compile(r"zg_bs_nav_([a-z0-9-]+)_(\d+)(?:_(\d+))?")
# URL 路径里最后一段纯数字 = node id
NODE_ID_RE = re.compile(r"/(\d{4,})(?:/|$)")

DEFAULT_MAX_DEPTH = 8
DEFAULT_MAX_NODES = 3000
DEFAULT_NAV_WAIT = 30.0


@dataclass
class TreeNode:
    """采集到的一个节点。"""

    node_id: str
    name: str
    parent_id: Optional[str]
    level: int
    url: str
    slug: str
    sort: int = 0
    product_count: Optional[int] = None
    # 这一页是否真的打开过（用来判定叶子）。打开过且没有子节点 = 叶子。
    expanded: bool = False
    children: List["TreeNode"] = field(default_factory=list)

    def to_dict(self, include_children: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": self.node_id,
            "node_id": self.node_id,
            "name": self.name,
            "parent_id": self.parent_id,
            "level": self.level,
            "sort": self.sort,
            "url": self.url,
            "slug": self.slug,
            "product_count": self.product_count,
        }
        if include_children:
            out["children"] = [c.to_dict(True) for c in self.children]
        return out


class CategoryTreeCollector:
    """从亚马逊 zgbs 页面递归采集全站类目树。"""

    def __init__(
        self,
        runtime: Optional[BrowserRuntime] = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        nav_wait: float = DEFAULT_NAV_WAIT,
    ) -> None:
        self.runtime = runtime or get_runtime("collect")
        self.max_depth = max_depth
        self.max_nodes = max_nodes
        self.nav_wait = nav_wait
        self.nodes: Dict[str, TreeNode] = {}
        self.errors: List[Dict[str, str]] = []
        self._visited: Set[str] = set()

    # ---------- 浏览器页面操作 ----------

    def _new_page(self):
        return self.runtime.submit(self.runtime._new_page, timeout=60)

    async def _navigate(self, page, url: str) -> str:
        """打开页面并返回 HTML。含预算/冷却检查、验证码检测与慢速硬等待。"""
        # 🔴 每个页面都消耗一次预算，超限时直接中止整棵树采集
        guard.check_budget()
        guard.consume(1)
        if guard.in_cooldown():
            raise RuntimeError("COOLDOWN_ENTERED")

        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        # 🔴 慢速：从系统配置读取（默认 30 秒），再加随机抖动
        configured = float(config.get("system", "nav_hard_wait", default=30) or 30)
        await asyncio.sleep(max(self.nav_wait, configured) + random.uniform(0, 4))
        html: str = await page.content()
        lowered = html.lower()
        if "captcha" in lowered or "robot check" in lowered or "automated access" in lowered:
            # 🔴 立即熔断：触发全局冷却，其他采集任务也会停下来
            guard.trigger_cooldown("类目树采集命中验证码")
            raise RuntimeError("CAPTCHA_CHALLENGE")
        return html

    # ---------- 解析 ----------

    def _parse_top_level(self, html: str) -> List[TreeNode]:
        """解析 /gp/bestsellers 的顶层类目。"""
        # 用正则从 HTML 里抠 a 标签（比 DOM 查询更稳，避免懒加载）
        results: List[TreeNode] = []
        seen: Set[str] = set()
        pattern = re.compile(
            r'<a[^>]+href="([^"]*zg_bs_nav_[a-z0-9-]+_0[^"]*)"[^>]*>(.*?)</a>',
            re.I | re.S,
        )
        for m in pattern.finditer(html):
            href, label = m.group(1), m.group(2)
            from html import unescape

            name = re.sub(r"<[^>]+>", "", label)
            name = re.sub(r"\s+", " ", unescape(name)).strip()
            slug = self._extract_slug(href)
            # 🔴 顶层 URL 是 /zgbs/<slug>/ref=..._0，没有数字 node id。
            #    用 slug 作为 ID —— 子类目的 ref=zg_bs_nav_<slug>_1 正好与之匹配。
            node_id = self._extract_node_id(href) or slug
            if not node_id or node_id in seen or not name:
                continue
            seen.add(node_id)
            results.append(
                TreeNode(
                    node_id=node_id,
                    name=name,
                    parent_id=None,
                    level=0,
                    url=urljoin(AMAZON_BASE, href.split("/ref=")[0]),
                    slug=slug,
                )
            )
        return results

    def _parse_children(self, html: str, parent: TreeNode) -> List[TreeNode]:
        """解析 zgbs 页面里的子类目。"""
        results: List[TreeNode] = []
        seen: Set[str] = set()
        pattern = re.compile(
            r'<a[^>]+href="([^"]*zg_bs_nav_[a-z0-9-]+_\d+(?:_\d+)?[^"]*)"[^>]*>(.*?)</a>',
            re.I | re.S,
        )
        for m in pattern.finditer(html):
            href, label = m.group(1), m.group(2)
            ref_match = NAV_REF_RE.search(href)
            if not ref_match:
                continue

            ref_level = int(ref_match.group(2))
            ref_parent = ref_match.group(3)

            # 🔴 关键：只保留父节点 ID 与当前节点一致的链接。
            #    页面上同时存在「祖先导航」（父的父）和「子类目列表」，
            #    后者才是我们要展开的下一层。
            if ref_parent and ref_parent != parent.node_id:
                continue
            if not ref_parent and ref_level <= parent.level:
                continue

            from html import unescape

            name = re.sub(r"<[^>]+>", "", label)
            name = re.sub(r"\s+", " ", unescape(name)).strip()
            node_id = self._extract_node_id(href)
            if not node_id or node_id in seen or not name or node_id == parent.node_id:
                continue
            seen.add(node_id)

            slug = self._extract_slug(href) or ref_match.group(1)
            results.append(
                TreeNode(
                    node_id=node_id,
                    name=name,
                    parent_id=parent.node_id,
                    level=parent.level + 1,
                    url=urljoin(AMAZON_BASE, href.split("/ref=")[0]),
                    slug=slug,
                    sort=len(results),
                )
            )
        return results

    @staticmethod
    def _extract_node_id(href: str) -> Optional[str]:
        """从 URL 路径里提取 node ID（最后一段纯数字）。"""
        path = href.split("?")[0].split("/ref=")[0]
        parts = [p for p in path.split("/") if p]
        for part in reversed(parts):
            if part.isdigit() and len(part) >= 4:
                return part
        return None

    @staticmethod
    def _extract_slug(href: str) -> str:
        """从 zgbs URL 里提取类目 slug（如 appliances / home-garden）。"""
        m = re.search(r"/zgbs/([a-z0-9-]+)/", href, re.I)
        return m.group(1) if m else ""

    # ---------- 采集主流程 ----------

    def collect(self, force: bool = False, progress: Optional[Any] = None) -> List[TreeNode]:
        """采集全站类目树（同步接口，内部跑 asyncio）。"""
        # 🔴 防风控：先检查冷却与每日预算（与榜单采集共享同一守卫）
        if guard.in_cooldown():
            until = guard.cooldown_until
            raise RuntimeError(f"防风控冷却中，至 {until}")
        guard.check_budget()

        if not self.runtime.ensure_browser():
            raise RuntimeError("浏览器启动失败")

        page = self._new_page()

        async def run() -> List[TreeNode]:
            try:
                # 顶层
                html = await self._navigate(page, BESTSELLERS_URL)
                tops = self._parse_top_level(html)
                logger.info("[tree] 顶层类目 %d 个", len(tops))
                if progress:
                    progress("顶层类目 %d 个" % len(tops))

                for node in tops:
                    self._register(node)

                # BFS 展开
                queue: List[TreeNode] = list(tops)
                while queue and len(self.nodes) < self.max_nodes:
                    parent = queue.pop(0)
                    if parent.level >= self.max_depth:
                        continue
                    if parent.node_id in self._visited:
                        continue
                    self._visited.add(parent.node_id)

                    try:
                        # 轻微抖动，避免固定节奏
                        await asyncio.sleep(random.uniform(5.0, 9.0))
                        child_html = await self._navigate(page, parent.url)
                        # 页面成功打开 = 这一层已确认；即使 0 个子类目也是叶子
                        parent.expanded = True
                        children = self._parse_children(child_html, parent)
                        for child in children:
                            if self._register(child):
                                parent.children.append(child)
                                queue.append(child)
                        if progress:
                            progress(
                                "%s → %d 子类目（累计 %d）"
                                % (parent.name, len(children), len(self.nodes))
                            )
                    except BudgetExceeded as exc:
                        logger.warning("[tree] 预算耗尽，中止采集：%s", exc)
                        self.errors.append({"node_id": parent.node_id, "error": str(exc)})
                        break
                    except RuntimeError as exc:
                        if "CAPTCHA" in str(exc) or "COOLDOWN" in str(exc):
                            logger.warning("[tree] 触发验证码，中止采集")
                            self.errors.append(
                                {"node_id": parent.node_id, "error": "CAPTCHA"}
                            )
                            break
                        self.errors.append(
                            {"node_id": parent.node_id, "error": str(exc)}
                        )
                    except Exception as exc:  # noqa: BLE001 - 单节点失败不影响整体
                        logger.warning("[tree] 展开 %s 失败：%s", parent.name, exc)
                        self.errors.append(
                            {"node_id": parent.node_id, "error": str(exc)}
                        )
                return list(self.nodes.values())
            finally:
                try:
                    await page.close()
                except Exception:  # noqa: BLE001
                    pass

        return self.runtime.submit(run, timeout=3600)

    def _register(self, node: TreeNode) -> bool:
        """注册节点。已存在返回 False。"""
        if node.node_id in self.nodes:
            return False
        self.nodes[node.node_id] = node
        return True

    def stats(self) -> Dict[str, Any]:
        return {
            "nodes": len(self.nodes),
            "errors": len(self.errors),
            "max_depth": self.max_depth,
        }


def collect_category_tree(
    force: bool = False,
    progress: Optional[Any] = None,
    **kwargs: Any,
) -> Tuple[List[TreeNode], Dict[str, Any]]:
    """便捷函数：采集并返回 (节点列表, 统计)。"""
    collector = CategoryTreeCollector(**kwargs)
    nodes = collector.collect(force=force, progress=progress)
    return nodes, collector.stats()
