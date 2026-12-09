"""配置管理：JSON 文件持久化，分区存储 + 原子写 + 损坏回退。

设计要点：
- 所有配置集中在 config/config.json，运行时可热加载。
- 用户配置（筛选条件）走 rules 分区，程序参数走 system 分区。
- 配置文件损坏时自动回退到默认值，不让服务起不来。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

# 🔴 打包环境判定：PyInstaller 运行时 sys._MEIPASS 指向资源释放目录
IS_FROZEN = getattr(sys, "frozen", False)


def _resolve_base_dir() -> Path:
    """确定程序根目录（数据与日志都放这里）。

    优先级：
    1. ``AMZ_SCOUT_PROGRAM_DIR`` —— 运行时包入口（amzpilot_backend.py）传入，
       指向 exe 所在目录。🔴 必须这样：后端包在 ``runtime/backend/`` 下，
       若用包目录当根，升级后端包会把数据库一起换掉。
    2. 打包环境（``sys.frozen``）→ exe 所在目录
    3. 源码环境 → 项目目录
    """
    env_dir = os.environ.get("AMZ_SCOUT_PROGRAM_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    if IS_FROZEN:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


# 🔴 环境隔离：dev（开发）/ test（测试）/ prod（打包分发）
#    通过环境变量 AMZ_SCOUT_ENV 切换数据与日志目录，各环境完全独立，
#    测试数据不会污染开发数据，打包后也不会带上开发期的脏数据。
ENV_NAME = (os.environ.get("AMZ_SCOUT_ENV") or "dev").strip().lower()
if ENV_NAME not in ("dev", "test", "prod"):
    ENV_NAME = "dev"

BASE_DIR = _resolve_base_dir()

if ENV_NAME == "test":
    DATA_DIR = BASE_DIR / "data_test"
    LOG_DIR = BASE_DIR / "logs_test"
elif ENV_NAME == "prod":
    # 运行时包（AMZ_SCOUT_PROGRAM_DIR 指定）→ 数据在 exe 同级；
    # 源码直接跑 prod → 用独立的 data_prod，避免污染开发数据。
    if os.environ.get("AMZ_SCOUT_PROGRAM_DIR"):
        DATA_DIR = BASE_DIR / "data"
        LOG_DIR = BASE_DIR / "logs"
    else:
        DATA_DIR = BASE_DIR / "data_prod"
        LOG_DIR = BASE_DIR / "logs_prod"
else:  # dev
    DATA_DIR = BASE_DIR / "data"
    LOG_DIR = BASE_DIR / "logs"

CONFIG_FILE = DATA_DIR / "config.json"

# 前端静态资源目录
# 🔴 2026-12-09：前端改用 Vue3 + Vuetify（移植自 MoviePilot），
#    构建产物在 frontend/dist/。旧的原生 JS 版（web/）保留作为回退。
#
# 🔴 路径解析顺序很关键：运行时包（exe 下载的 AmzPilot-backend.zip）里
#    前端在【后端包目录】下（runtime/backend/frontend/dist），
#    不在 exe 同级。只按 BASE_DIR 找会得到不存在的目录，
#    请求 / 时 FileResponse 找不到文件 → 500（表现为「打开站点白屏/报错」）。
PKG_DIR = Path(__file__).resolve().parent.parent.parent

WEB_DIR = BASE_DIR / "web"
for _candidate in (
    PKG_DIR / "frontend" / "dist",   # 运行时包 / 源码目录
    BASE_DIR / "frontend" / "dist",  # 源码直接跑
    PKG_DIR / "web",                 # 旧版前端（随包）
    BASE_DIR / "web",                # 旧版前端（exe 同级）
    Path(getattr(sys, "_MEIPASS", PKG_DIR)) / "web",  # PyInstaller
):
    if (_candidate / "index.html").exists():
        WEB_DIR = _candidate
        break

DEFAULT_CONFIG: Dict[str, Any] = {
    "system": {
        # 当前运行环境标识（dev/test/prod），只读，用于前端展示
        "env": ENV_NAME,
        # 浏览器模式：headless（默认，自带内核，不依赖外部浏览器）/ cdp（仅开发调试）
        "browser_mode": "headless",
        # CDP 调试端口，复用本机已登录的真实 Chrome
        "cdp_port": 9222,
        "cdp_host": "127.0.0.1",
        # 可选：指定系统 Chrome 路径（无头模式下用真实浏览器内核更安全）
        "chrome_path": "",
        # 无头模式开关
        "headless": True,
        # 🔴 美国配送邮编：亚马逊按邮编决定站点与币种，
        #    没设美国邮编时会按出口 IP 落到中国站（价格变 CNY），数据不可用。
        "us_zipcode": "10001",
        # 代理：system=跟随 Windows 系统代理 / http=手动 / 空=关闭
        #    git 不读系统代理，程序会自动写进 git 全局配置
        "proxy_type": "http",
        "proxy_host": "192.168.0.55",
        "proxy_port": 7897,
        # 初始管理员密码（仅首次创建用户时使用，之后在「我的账户」页修改）
        # 可用环境变量 AMZ_SCOUT_INITIAL_PASSWORD 覆盖
        "initial_password": "amzpilot",
        # 端口约定：反代端口 = 用户访问入口，API 端口 = 后端
        # 反代端口 = 用户浏览器访问入口；API 端口 = FastAPI 后端
        "listen_proxy_port": 3555,
        "listen_api_port": 3556,
        # 每次导航后的硬等待秒数（亚马逊风控主要靠行为节奏）
        "nav_hard_wait": 22,
        # 轮询间隔与最大轮询次数
        "poll_interval": 6,
        "poll_max": 15,
        # 单次任务最大抓取类目数
        "max_categories_per_run": 3,
        # 类目之间的间隔秒数（防风控核心：拉长节奏）
        "category_gap_seconds": 45,
        # 同一类目两次抓取的最小间隔（分钟），太短会触发频控
        "min_same_category_gap_minutes": 90,
        # 每日最大请求次数上限，超出即熔断
        "daily_request_budget": 120,
        # 遇到验证码/机器人校验时的熔断冷却（分钟）
        "captcha_cooldown_minutes": 180,
        # 调度周期（分钟）
        "schedule_interval_minutes": 90,
        "enabled": True,
        # 是否复用已存在的标签页（不新开标签页，减少风控特征）
        "reuse_existing_tab": True,
    },
    "rules": {
        # 规则版本号，用于缓存失效
        "version": 1,
        # ---- 硬性排除（命中即剔除）----
        "exclude_keywords": [
            "food", "treat", "supplement", "vitamin", "medicine", "drug",
            "battery", "charger", "electronic", "camera", "speaker",
            "phone case", "clothing", "shirt", "dress", "shoe",
            "book", "calendar", "toy", "stroller",
        ],
        # ---- 价格区间（美元）----
        "min_price": 8.0,
        "max_price": 80.0,
        # ---- 评分与评论门槛 ----
        "min_rating": 4.0,
        "min_reviews": 0,
        # ---- 上架时间窗口（天）----
        # 上架天数依赖卖家精灵插件，无插件时该字段为空 → 默认不强制要求
        "max_days_since_listed": 180,
        "min_days_since_listed": 0,
        "require_listed_days": False,
        "require_rating": False,
        # ---- 榜单排名门槛 ----
        "max_rank": 50,
        # 打分可信度：有效维度少于该数量时对总分打折（0=不限制）
        # 无插件时原生只有 rank/price/stars/reviews 四个字段，设 2 合理
        "min_score_dimensions": 2,
        # ---- 排序权重（规则打分，权重和无需为 1，内部归一化）----
        "weights": {
            "rank": 30.0,        # 排名越靠前越好
            "sales": 25.0,       # 销量越高越好
            "rating": 15.0,      # 评分越高越好
            "reviews": 10.0,     # 评论数越多越好（验证过）
            "listed_days": 10.0, # 越新越好
            "fba_fee": 10.0,     # FBA 费用越低越好（利润空间）
        },
        # ---- 趋势判定 ----
        # 排名上升多少位算「上升」
        "rank_rise_threshold": 3,
        # 最低出现在榜次数（出现次数越多说明越稳）
        "min_appearances": 1,
        # 趋势加分：连续多期排名上升
        "trend_bonus_max": 20.0,
    },
    "categories": [
        {
            "id": "lawn-garden-361425011",
            "name": "Picnic Baskets, Tables & Accessories",
            "path": "lawn-garden/361425011",
            "url": "https://www.amazon.com/gp/new-releases/lawn-garden/361425011/ref=zg_bsnr_nav_lawn-garden_2_553824",
            "enabled": True,
        }
    ],
}


class ConfigManager:
    """线程安全的 JSON 配置管理器。

    读操作走内存缓存，写操作落盘并原子替换，避免进程崩溃时写坏文件。
    """

    def __init__(self, path: Path = CONFIG_FILE) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = {}
        self.load()

    # ---------- 持久化 ----------

    def load(self) -> Dict[str, Any]:
        """从磁盘加载配置；文件缺失或损坏时回退默认配置。"""
        with self._lock:
            data: Dict[str, Any] = {}
            if self._path.exists():
                try:
                    data = json.loads(self._path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError) as exc:
                    backup = self._path.with_suffix(f".broken.{datetime.now():%Y%m%d%H%M%S}.json")
                    try:
                        shutil.copy2(self._path, backup)
                    except OSError:
                        pass
                    print(f"[config] 配置文件损坏已备份到 {backup.name}: {exc}")
                    data = {}
            # 深合并：默认值兜底，保证新增配置项在旧配置文件上也能取到
            self._data = _deep_merge(DEFAULT_CONFIG, data)
            return self._data

    def save(self) -> None:
        """原子写入配置文件。

        🔴 写入前自动脱敏：配置里可能出现 GitHub Token、API Key 等凭据
           （用户通过界面填的）。这些值一旦被误提交到 Git 仓库就等于泄露，
           公开仓库尤其危险。含凭据的键在此统一替换为掩码。
        """
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    _redact_sensitive(self._data), ensure_ascii=False, indent=2
                ),
                encoding="utf-8",
            )
            tmp.replace(self._path)

    # ---------- 访问 ----------

    @property
    def data(self) -> Dict[str, Any]:
        with self._lock:
            return self._data

    def get(self, *keys: str, default: Any = None) -> Any:
        """按路径读取，如 get('system', 'cdp_port')。"""
        with self._lock:
            node: Any = self._data
            for k in keys:
                if not isinstance(node, dict) or k not in node:
                    return default
                node = node[k]
            return node

    def update(self, patch: Dict[str, Any], section: str = "rules") -> Dict[str, Any]:
        """更新某个分区的配置并落盘。"""
        with self._lock:
            current = self._data.get(section, {})
            merged = _deep_merge(current, patch)
            self._data[section] = merged
            self.save()
            return merged

    def replace_section(self, section: str, value: Any) -> None:
        """整体替换某个分区。"""
        with self._lock:
            self._data[section] = value
            self.save()

    def enabled_categories(self) -> list[Dict[str, Any]]:
        """返回启用的类目列表。"""
        with self._lock:
            return [c for c in self._data.get("categories", []) if c.get("enabled", True)]


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """递归合并两个字典，override 优先。"""
    result = dict(base)
    for key, value in (override or {}).items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


# 🔴 敏感键名（子串匹配，忽略大小写）：这些键的值在写盘前一律替换为掩码
SENSITIVE_KEY_PATTERNS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "credential",
    "session_id",
)

# 已知凭据前缀：即便键名不含上述关键词，值本身像凭据也要脱敏
CREDENTIAL_PREFIXES = (
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "sk-",
    "AKIA",
)


def _looks_like_credential(value: str) -> bool:
    """判断字符串是否像凭据（GitHub PAT / AWS AK / OpenAI key 等）。"""
    if not isinstance(value, str) or len(value) < 12:
        return False
    return any(value.startswith(prefix) for prefix in CREDENTIAL_PREFIXES)


def _redact_sensitive(data: Any) -> Any:
    """递归脱敏配置中的凭据。

    Args:
        data: 配置数据（任意嵌套结构）。

    Returns:
        脱敏后的副本；原对象不被修改。
    """
    if isinstance(data, dict):
        result: Dict[str, Any] = {}
        for key, value in data.items():
            key_lower = str(key).lower()
            is_sensitive_key = any(p in key_lower for p in SENSITIVE_KEY_PATTERNS)
            if is_sensitive_key and isinstance(value, str) and value.strip():
                result[key] = "***REDACTED***"
            elif isinstance(value, str) and _looks_like_credential(value):
                result[key] = "***REDACTED***"
            else:
                result[key] = _redact_sensitive(value)
        return result
    if isinstance(data, list):
        return [_redact_sensitive(v) for v in data]
    return data


# 全局单例
config = ConfigManager()
