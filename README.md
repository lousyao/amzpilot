# AmzPilot 选品库

Amazon 美国站 **New Releases 榜单**实时采集 + **规则化选品**系统。本地运行，24 小时常驻。

---

## 核心特性

| 特性 | 说明 |
|---|---|
| **本地运行** | 无外网依赖，数据存本地 SQLite，双击即用 |
| **规则驱动** | 筛选与打分是纯确定性规则，**不调用任何 AI/LLM** |
| **防风控** | 复用真实浏览器会话 + 慢速节奏 + 验证码熔断 + 每日预算 |
| **双模式** | 真实浏览器（CDP，风控最优）/ 无头模式（可打包分发） |
| **可分发** | PyInstaller 打包成免安装 exe，拷到其他设备直接运行 |

---

## 快速开始

### 1. 安装依赖

```bash
cd amzpilot
python -m pip install -r requirements.txt
```

### 2. 准备浏览器（两种方式，任选其一）

**方式 A — 真实浏览器（推荐，风控风险最低）**

以调试端口启动 Chrome，复用它已登录的会话：

```bash
chrome.exe --remote-debugging-port=9222
```

**方式 B — 无头模式（打包分发用，不依赖外部浏览器）**

```bash
python -m playwright install chromium
```

无头模式**必须设置美国邮编**（系统参数页可配），否则亚马逊会按出口 IP 落到中国站，
价格显示为人民币，数据不可用。

### 3. 启动

```bash
python run.py                    # 默认 http://127.0.0.1:8760
python run.py --port 9000        # 指定端口
python run.py --crawl-now        # 启动后立即抓一次
```

浏览器自动打开。左侧导航切换「New Releases 榜单 / 优选清单 / 走势分析 / 采集类目 / 筛选规则 / 系统参数 / 运行记录」。

### 4. 添加采集类目

进入「采集类目」→「+ 添加类目」，粘贴 New Releases 子类页的 URL，形如：

```
https://www.amazon.com/gp/new-releases/lawn-garden/361425011/ref=zg_bsnr_nav_...
```

程序会自动解析路径与类目 ID。

---

## 界面

```
┌────────────┬──────────────────────────────────────────────┐
│  侧边栏     │  顶栏：状态指示 / 立即采集 / 刷新              │
│            ├──────────────────────────────────────────────┤
│  New Releases│  筛选条：类目 / 排序 / 价格 / 评分 / 销量 / 趋势 │
│  优选清单   ├──────────────────────────────────────────────┤
│  走势分析   │  统计条：扫描 / 通过 / 剔除 / 显示             │
│            ├──────────────────────────────────────────────┤
│  采集类目   │  卡片网格                                     │
│  筛选规则   │  ┌─────────┐                                 │
│  系统参数   │  │  主图    │  #1 排名徽章 + 趋势标签           │
│            │  ├─────────┤                                 │
│  运行记录   │  │ 标题     │                                 │
│            │  │ 销量 │ 单价│  ← 主图下：销量 + 单价         │
│            │  │ ★4.7·8k评│  ← 基础信息                     │
│            │  │ 优选分 89.7│                                │
│            │  └─────────┘                                 │
│  ┌────────┐ │                                              │
│  │今日配额 │ │                                              │
│  │14/120  │ │                                              │
│  └────────┘ │                                              │
└────────────┴──────────────────────────────────────────────┘
```

---

## 数据来源说明

### 原生字段（亚马逊榜单页自带，任何环境都有）

ASIN、榜单排名、标题、价格、评分、评论数、主图、商品链接

### 插件字段（来自「卖家精灵」浏览器扩展）

销量、销售额、FBA 费用、上架日期/天数、BSR、品牌、卖家、变体数、自然搜索词

> **未安装扩展时这些字段为空**，基础榜单功能完全不受影响。
> 装了扩展会自动检测并等待面板渲染，把这些字段一并抓下来。

前端在销量缺失时显示「未采集」而非空白，避免误解。

---

## 选品规则（纯规则，无 AI）

**两阶段**：

1. **硬过滤** —— 命中即剔除
   - 排除词（默认含 food/treat/battery/electronic 等）
   - 价格区间、评分下限、评论数下限、上架时间窗口、榜单排名上限

2. **加权打分** —— 各维度归一化后加权，总分 0–100

| 维度 | 含义 | 默认权重 |
|---|---|---|
| 榜单排名 | 越靠前越好 | 30 |
| 近30天销量 | 对数刻度（无插件时该维度缺席） | 25 |
| 商品评分 | 越高越好 | 15 |
| 评论数 | 对数刻度 | 10 |
| 上架天数 | 越新越好 | 10 |
| FBA 费用 | 越低越好（无插件时缺席） | 10 |

**打分的关键设计**（避免反直觉结果）：

- 缺失维度**不参与**打分，也**不**把权重摊给其他维度
- 按**数据覆盖度**打折 —— 字段越少得分越保守，单靠一个维度撑起来的商品不会霸榜
- 趋势加分并入归一化基数，总分严格封顶 100
- `最少有效维度` 不足时再乘 0.6

权重全部可在「筛选规则」页调整，改完立即生效，无需改代码。

---

## 防风控设计

| 机制 | 实现 |
|---|---|
| 真实会话 | 优先接管已登录的真实 Chrome，携带真实 Cookie / TLS 指纹 / JS 环境 |
| 慢速节奏 | 导航后硬等待 ≥22s（可配），类目间隔 45s + 随机抖动 |
| 不制造异常 | 单标签页串行、不并发导航、不改 UA、不新开大量标签页 |
| 验证码熔断 | 识别到 Robot Check / 字符校验 → 立即冷却 180 分钟，**绝不继续加压** |
| 每日预算 | 硬上限（默认 120 次/天），超出即停止，次日恢复 |
| 类目间隔 | 同一类目两次抓取最小间隔 90 分钟，不足则跳过而非硬等 |
| 错误可见 | 抽取脚本异常会穿透到日志，不会只显示「页面未就绪」 |

侧边栏底部实时显示今日配额与熔断状态。

---

## 打包分发

### 自动构建（GitHub Actions）

仓库已配置 `.github/workflows/build-windows.yml`：

- 推送 `v*` 标签 → 自动构建 Windows exe → 创建 GitHub Release
- 在 GitHub 上手动触发 → 仅构建，不发 Release

**发一个新版本**：

```bash
git tag -a v1.0.1 -m "v1.0.1"
git push origin v1.0.1
```

构建完成后 Release 里会有两个附件：
- `AmzPilot-Windows.zip` —— **推荐**，整个程序目录（含浏览器内核），解压即用
- `AmzPilot.exe` —— 精简版，仅主程序，首次运行会自动下载内核

### 本地打包

```bash
python build.py --shell               # 打 .NET 瘦壳（30KB，需 .NET SDK）
python build.py --backend-package     # 只打后端程序包（128KB）
python build.py --bundle-browser-only # 只打浏览器内核（207MB）
python build.py --no-browser          # 完整 exe 版（含 Python 运行时，300MB+）
```

编译 .NET 瘦壳需要 SDK（免安装版即可，不必装到系统）：

```bash
# 下载便携版 SDK（约 220MB）
curl -L -o sdk.zip https://builds.dotnet.microsoft.com/dotnet/Sdk/8.0.428/dotnet-sdk-8.0.428-win-x64.zip
# 解压后用 sdk/dotnet.exe 编译
dotnet publish dotnet_shell\AmzPilot.csproj -c Release -o dist_shell
```

产物在 `dist/`：

```
dist/
├── AmzPilot.exe        # 双击运行
├── runtime/browsers/   # Chromium 内核（--no-browser 时无）
├── data/               # 数据库 + 配置（升级 exe 不丢数据）
└── logs/               # 运行日志
```

同时生成 `AmzPilot-Windows.zip` —— 整个程序目录的分发包，用户解压一次全部就位。

**数据目录在 exe 同级**，不是临时释放目录 —— 升级 exe 时数据不丢。

### 在 Windows 上更新

**方式 A — 程序内一键更新（推荐）**

顶栏「检查更新」→ 确认下载 → 重启程序生效。
更新会做 SHA256 校验，失败自动回滚，旧 exe 备份为 `*.old.exe`。

**方式 B — 手动覆盖**

从 Release 下载新 exe 覆盖旧文件即可，`data/` 目录的数据会保留。

### 部署到其他设备（Windows）

```
D:\AmzPilot\
├── AmzPilot.exe        # 双击运行
├── runtime/browsers/   # Chromium 内核（可选；无则首启自动下载）
├── data/               # 数据库 + 配置（升级不丢数据）
├── logs/               # 运行日志
└── update/             # 待应用的更新（自动产生）
```

**浏览器内核不需要用户手工处理**：
- 完整包解压后内核已就位
- 只有精简版 exe 时，首次运行会**自动下载并部署**内核到 `runtime/browsers/`
- 目标设备已装 Chrome 时直接复用，连下载都省了

**命令行控制**：

```cmd
AmzPilot.exe -c start      :: 启动服务
AmzPilot.exe -c stop       :: 优雅停止（先收尾再退出）
AmzPilot.exe -c restart    :: 重启
AmzPilot.exe -c update     :: 检查并下载新版本
```

**建议用计划任务开机自启**：

```cmd
schtasks /create /tn "AmzPilot 选品库" /tr "D:\AmzPilot\AmzPilot.exe" /sc onlogon
```

程序带系统托盘（关窗口不停服务），菜单含「打开 / 立即采集 / 退出」。
托盘依赖缺失时自动降级，不影响服务运行。

**代理**：系统参数页可设「跟随 Windows 系统代理 / 手动 http / 关闭」。
程序会同时注入 `HTTP_PROXY` 等环境变量并写入 git 全局配置
（git 不读系统代理，不写会导致国内环境下载失败）。
`NO_PROXY` 已排除内网，本机 API 不会被代理劫持。

### 分发到其他设备

把整个 `dist/` 目录（或 Release 里的 exe + browsers）拷过去，双击运行即可。

首次使用无头模式时需要设置美国邮编（系统参数页），否则亚马逊会按出口 IP
落到中国站、价格显示为人民币。

---

## 发布到 GitHub

仓库：<https://github.com/lousyao/amzpilot>

```bash
git add -A
git commit -m "feat: xxx"
git push origin main
git tag -a v1.0.1 -m "v1.0.1"
git push origin v1.0.1   # 触发自动构建 + Release
```

---

## 目录结构

```
amzpilot/
├── app/
│   ├── main.py              FastAPI 入口 + APScheduler 生命周期
│   ├── core/
│   │   ├── config.py        JSON 配置管理（热加载、原子写）
│   │   ├── database.py      SQLAlchemy 引擎（WAL 模式）
│   │   └── antiban.py       防风控：预算、熔断、节奏
│   ├── models/              ORM：categories / products / snapshots / runs / selections
│   ├── schemas/             Pydantic 出入参
│   ├── collectors/
│   │   ├── cdp.py           CDP 客户端（接管真实 Chrome）
│   │   ├── headless.py      Playwright 无头（反检测注入）
│   │   ├── newreleases.py   榜单抽取（原生 + 插件双通道）
│   │   └── factory.py       统一采集器（双模式切换）
│   ├── analysis/
│   │   ├── rules.py         规则引擎（硬过滤 + 加权打分）
│   │   └── trend.py         走势分析（排名/价格/销量序列）
│   ├── services/
│   │   ├── scout.py         入库与优选编排
│   │   └── scheduler.py     调度器（定时 + 手动 + 运行锁）
│   └── api/v1.py            REST API
├── web/                     前端（原生 JS，无构建步骤）
├── scripts/verify.py        端到端验收（60 项）
├── build.py                 打包脚本
└── run.py                   启动入口
```

---

## API

统一响应格式：`{"success": bool, "message": str, "data": any}`

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/auth/login` | 登录（下发 Cookie + 令牌） |
| POST | `/api/v1/auth/logout` | 登出 |
| GET | `/api/v1/auth/me` | 当前用户 |
| POST | `/api/v1/auth/password` | 修改密码 |
| GET | `/api/v1/users` | 用户列表（管理员） |
| POST | `/api/v1/users` | 创建用户（管理员） |
| PUT | `/api/v1/users/{name}` | 更新用户（管理员） |
| DELETE | `/api/v1/users/{name}` | 删除用户（管理员） |
| GET | `/api/v1/rankings` | 榜单列表（按排名） |
| GET | `/api/v1/rankings/{asin}` | 单品详情 |
| GET/POST | `/api/v1/select` | 规则优选，返回带得分明细 |
| GET | `/api/v1/categories` | 类目列表 |
| POST | `/api/v1/categories` | 新增类目 |
| DELETE | `/api/v1/categories/{id}` | 删除类目 |
| PATCH | `/api/v1/categories/{id}/toggle` | 启用/停用 |
| GET/PUT | `/api/v1/rules` | 筛选规则与权重 |
| GET/PUT | `/api/v1/system` | 系统参数 |
| POST | `/api/v1/run` | 手动触发采集 |
| GET | `/api/v1/runs` | 运行记录 |
| GET | `/api/v1/trend/{asin}` | 单品走势 |
| GET | `/api/v1/status` | 运行状态 + 风控状态 |
| GET | `/api/v1/guard` | 风控配额 |
| GET | `/api/health` | 健康检查 |

---

## 验收

```bash
python scripts/verify.py            # 全量（会真实抓取，约 2 分钟）
python scripts/verify.py --api-only # 只测 API
```

覆盖：配置、数据库、双模式采集、字段覆盖、入库、规则边界（含无插件场景）、
打分区间与排序、趋势判定、7 个 API 接口。

---

## 已知限制

- 走**浏览器自动化**抓取，不是官方 API；页面改版需要更新 `newreleases.py` 的抽取逻辑
- 无插件时没有销量数据，打分主要依据 排名/评分/评论数 三个维度
- 榜单时效性：New Releases 每日刷新，单次抓取反映的是抓取时刻的榜单状态
- 需要在运行设备上具备 Chrome（真实模式）或随包 Chromium（无头模式）
