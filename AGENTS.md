# AMZPilot v2 —— 开发与发布约定

## 硬性规则

1. **每次修复/更新都必须推进版本号**：`python build.py --bump`（同时改 `backend/version.py`
   的 `APP_VERSION`/`FRONTEND_VERSION` 与 `launcher/AmzPilot.csproj`）。
   版本号不变时浏览器里的旧 Service Worker 预缓存仍会命中，看起来就像“代码回滚了”。
2. **动手前先 `git pull`**：`main` 是唯一开发分支，V1 历史在 `v1-archive` / 标签 `v1-final`。
3. **不要自造启动器**：`launcher/` 直接来自 `developer-wlj/Windows-MoviePilot`（时间线项目同款面板），只做“下载运行时 + 拉起进程 + 展示状态”。旧 `dotnet_shell/` 已弃用，勿在其上改代码。
4. 发布前必须脱敏：`backend/config/user.db`、`backend/data/*.db`、`logs/`、`*.zip` 不提交。
5. **未经用户明确要求，不要发布到 GitHub**：不 `git push`、不建 release、不上传资产。改完代码只在本地提交或直接放着，等用户发话。

## 环境纪律（开发 / 测试分离）

两套环境端口相同，**同一时刻只能跑一套**，切换前必须先停另一套。

| | 目录 | 启动 | 数据 |
| --- | --- | --- | --- |
| 开发环境（默认跑这个） | `D:\doubao\AMZ\amzpilot-v2` | `pwsh -File scripts\start-local.ps1 -Restart`（node 3555 + uvicorn 3556） | `backend\config\user.db` |
| 测试环境（固定，唯一） | `D:\doubao\AMZ\_exe_test_v230` | `AmzPilot.exe` 面板点「启动服务」（nginx 3555 + 后端 3556） | `_exe_test_v230\data\user.db` |

- 测试环境目录**固定为 `_exe_test_v230`**，不要再新建 `_exe_test_v240` 之类的目录；换版本只在该目录里替换 `AmzPilot.exe` 或让面板自升级后端包。
- 默认在开发环境工作；只有在“要发版 / 要验证 exe 行为”时才切到测试环境，验证完切回开发环境。
- 两个环境的数据目录已经各自独立（不再是 junction）。做数据迁移时从开发库复制 `user.db` + `user.db-wal` + `user.db-shm` 三件套，再 `PRAGMA wal_checkpoint(TRUNCATE)` 合并成单文件，切勿只复制主库（会丢最近写入）。

## 构建 / 发布

```powershell
python build.py --bump --backend-package --browser-package   # 版本+1，出后端包与浏览器包
python build.py --shell                                       # 只在启动器代码或 <Version> 变化时才需要
```

Release 需要三个资产（外壳按 `releases/latest` 解析，三个都必须挂在最新 tag 上）：

| 资产 | 内容 | 何时重发 |
| --- | --- | --- |
| `AmzPilot.exe` | .NET Framework 4.8 WinForms 面板（约 220 KB，托盘常驻） | exe 只构建一次，后续版本靠后端包更新 |
| `AmzPilot-backend.zip` | 后端 + `frontend/dist` + `VERSION`/`DEPS_VERSION` | 每次修复 |
| `AmzPilot-deps.zip` | 第三方依赖（`Lib/site-packages/...`） | 依赖变化时 |

**浏览器不要自己造**：采集用的是 MoviePilot 自带浏览器栈 `cloakbrowser`（定制反检测 Chromium）。
内核由后端首次使用时自动下载并缓存到 `data\cloakbrowser`（外壳注入 `CLOAKBROWSER_CACHE_DIR`
与 `HTTP(S)_PROXY`），启动走 `cloakbrowser.launch_persistent_context(_async)`，
不再自建 `executable_path`、不再常驻 CDP 9222。`build.py --browser-package` 只在需要离线镜像时手动用。

## 发行版运行时布局（启动器 `launcher/Services/ServiceManager.cs`）

```
AmzPilot.exe
runtime\Python3.14.11\  便携 Python（python-build-standalone，install_only；本体保持干净）
runtime\venv\           虚拟环境（依赖只装这里，后端只从这里启动）
runtime\nginx\          nginx.exe + conf\ + logs\nginx.pid
runtime\backend\        后端 + frontend\ + VERSION / DEPS_VERSION
web\                    nginx 的前端 root（启动时按后端版本从 runtime\backend\frontend 重铺）
data\                   用户配置/数据库/browser-profile（升级不覆盖）
logs\                   面板日志 panel.log + 后端 backend.log（>5MB 滚动）
```

依赖包 `AmzPilot-deps.zip` 解压到 **`runtime\venv`**（包内 `Lib/site-packages/...`），
启动命令等价于原版 `.\runtime\venv\Scripts\python.exe .\runtime\backend\amzpilot_backend.py`。
老安装目录（`runtime\python\python\python.exe` + 依赖摊在解释器里）由 `MigrateLegacyRuntime`
自动迁移成上面的布局，旧摊平依赖移到 `runtime\_legacy_site_packages`（不删，可回滚）。

前端由 **nginx** 托管在 **3555**（MP 架构），`/api` 反代到后端 **3556**（与 `scripts/start-local.ps1` 的约定一致）；`AMZ_SERVE_FRONTEND=1` 才回到后端单端口托管（离线兜底）。
`service-worker.js` / `sw.js` 缺失时必须返回真 404，绝不能让 `index.html` 冒充脚本体。

## 本地开发

```powershell
pwsh -File scripts\start-local.ps1 -Restart
```

- 前端：http://127.0.0.1:3555 （node `backend/public/server.js` 托管 `frontend/dist`）
- 后端：http://127.0.0.1:3556 （`python -m app.main`）
- 登录：`admin` / `AmzPilot123!`；重启后端后旧 token 失效，需重新登录

## 原版基线（唯一参照，禁止另起一套）

AmzPilot 是这三个成熟项目的组合改造，**运行方式、目录布局、依赖管理一律照抄原版**，
只有原版依赖满足不了的新功能才允许引入新组件，并在本文件登记理由。

| 仓库 | 在本项目里承担什么 | 必须照抄的点 |
| --- | --- | --- |
| `jxxghp/MoviePilot` | 后端（FastAPI，`app/main.py` 是入口，`CONFIG_DIR` 放配置与数据库，日志 `data/logs/moviepilot.log`，依赖声明 `pyproject.toml` + `uv.lock`） | 入口与配置/日志约定；依赖只认 `pyproject.toml` + `uv.lock`，禁止手写 requirements；MP 在容器里用 uv 装依赖，容器就是它的隔离层 |
| `jxxghp/MoviePilot-Frontend` | 前端（Vue3 + Vite，`npm run build` 产出 `dist`，PWA 图标由 `scripts/generate-pwa-icons.mjs` 从源图生成） | 构建交给原版脚本，不要手改 `public/*` 图标（会被 prebuild 覆盖，要换源图）；`service-worker.js` / `sw.js` 缺失必须真 404 |
| `developer-wlj/Windows-MoviePilot` | Windows 运行壳（.NET Framework 4.8 面板：下载运行时、拉起/停止进程、托盘、日志） | 目录布局、venv、启动命令、状态检测、代理注入、停止顺序（见下） |

### Windows 形态的固定约定（源自 Windows-MoviePilot）

```
<安装目录>\
├── MoviePilot-V3.exe / AmzPilot.exe   # 面板（.NET Framework 4.8，几百 KB，exe 不做业务）
├── config\        app.ini、nginx.conf、common.conf（模板随 exe 释放，保存即生效）
├── runtime\
│   ├── Nginx\      nginx.exe + conf\（由 config 模板同步）+ logs\nginx.pid
│   ├── Git\        便携 Git（需要时）
│   ├── Python3.14.7\  便携 Python（python-build-standalone，install_only）
│   ├── venv\       **虚拟环境：后端跑在这里**（venv\Scripts\python.exe）
│   └── tar\        便携 bsdtar（系统无 tar 时才部署）
├── server\<代码目录>  后端代码（原版是 server\MoviePilot-V3，本项目沿用 runtime\backend）
└── logs\           面板日志
```

- **启动命令**：`.\runtime\venv\Scripts\python.exe .\server\<代码>\app\main.py`，工作目录为该代码目录。
  本项目实际：`runtime\venv\Scripts\python.exe runtime\backend\amzpilot_backend.py`（`amzpilot_backend.py` 等价 `-m app.main`，只多做本地目录兜底）。
- **依赖装在 venv 里**（uv/pip），**绝不摊进解释器自带的 `Lib\site-packages`**——那是"没有隔离"的写法，
  解释器一换、依赖一升级就互相污染，原版从不这么做。
  本项目现状：**已对齐**。`runtime\Python3.14.11` 只放解释器，依赖解压进 `runtime\venv\Lib\site-packages`；
  `pyvenv.cfg` 的 `include-system-site-packages = false`，解释器自带的包不会被 venv 导入。
  依赖包由 `build.py` 从开发 `.venv` 打出（`uv.lock` 的锁版本），不走联网安装。
- **状态检测不靠 HTTP 猜**：nginx 读 `runtime\Nginx\logs\nginx.pid` 并校验进程名；Python 用系统
  PowerShell 查进程命令行特征（可执行文件在 `runtime\` 且命令行含 `app\main.py`）。
  面板日志的状态行以**两个服务都正常**为"运行中"，不能只看第一个（Nginx）——后端晚几秒起来，
  只看 Nginx 会把日志钉在"Python 已停止"，用户看到的就是"界面在跑、控制器说没启动"。
- **代理注入**：启动后端时注入 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`（大小写各一份），
  并用 `NO_PROXY` 排除 `localhost` `127.0.0.1` `::1` 与 `10/8` `172.16/12` `192.168/16` `169.254/16`。
- **停止顺序**：先停 Python（优雅信号 → 超时强杀），再 `nginx -s quit` → 校验 PID → 兜底 Kill。
- **卸载/升级不碰 `data\`**：用户数据与运行时代码分离。

### 上游代码源与同步（上游修了 BUG 要能跟）

三个原版仓库都在本地有一份克隆，**改任何模块前先看上游怎么写的**：

| 角色 | 本地克隆 | 分支 | 远端名 |
| --- | --- | --- | --- |
| 后端 | `D:\doubao\AMZ\reference\MoviePilot` | `v3` | `upstream-mp` |
| 前端 | `D:\doubao\AMZ\reference\MoviePilot-Frontend` | `v3` | `upstream-fe` |
| Windows 壳 | `D:\doubao\AMZ\_ref\Windows-MoviePilot` | `v3` | `upstream-win` |

- 查上游有什么新提交：`pwsh -File scripts\sync_upstream.ps1`（只 fetch，不动工作区）。
- 真要跟上：`... -Pull`，再按提交逐条移植到 `backend\` / `frontend\` / `launcher\`，
  移植完跑验证闭环，碰约定就同步本文件。
- 操作手册见技能 `.user_skills\amzpilot\SKILL.md`（含同步流程、硬约束、验证命令）。

### 本项目相对原版的**有意差异**（改之前必须同步这里）

- 端口：站点 **3555**、API **3556**（原版 MP 默认 3001；本项目沿用 `scripts/start-local.ps1` 的约定）。
- 后端代码目录：`runtime\backend`（原版 `server\MoviePilot-V3`）。
- 浏览器：用 MP 自带的 `cloakbrowser`（反检测 Chromium），**不自己造浏览器、不常驻 CDP 9222**。
- 资产分发：后端包 `AmzPilot-backend.zip`、依赖 `AmzPilot-deps.zip`、nginx `AmzPilot-nginx.zip`
  全部走 GitHub Release，**每个 release 都带全套资产**，下载一律走 tag 直链（`releases/latest`
  有 CDN 缓存，会给回旧包），发版后必须下载回来比对条目数。
- **优雅停止只走 `POST /api/v1/shutdown`**（`backend/app/api/endpoints/shutdown.py`）：
  面板 `CreateNoWindow` 启动的后端没有控制台，`AttachConsole` 必然失败（错误码 6/183），
  只能强杀。该端点延迟 0.6 秒再调 MP 的 `app.main.request_shutdown()`，让 Uvicorn 正常关停；
  仅接受本机回环直连，带 `X-Nginx-Proxy` / `X-Real-IP` / `X-Forwarded-For` 的请求一律 403。
  老 exe 调的就是这个地址，所以补端点不需要换 exe。
- **`amz_sites.marketplace` 有唯一索引**（原版 `site` 表没有）：站点种子必须幂等落库，
  即 `app/application/amz/site.py` 的 `_ensure_site`（`asyncio.Lock` 串行 + `IntegrityError`
  回滚后复读）。开屏时「站点列表 / 三库 / 搜索 / 成本 / 采集」并发 ensure 同一 marketplace，
  先查后插的窗口会让后插入者撞 UNIQUE，把请求打成 500，前端就显示「站点不存在」「未知错误」。

### 踩过的坑（写死，不许再犯）

1. 启动器不要自己写：用 Windows-MoviePilot 那套面板。
2. 运行时资源（nginx / python / 依赖）不要塞进 exe：exe 只做启动器，保持几百 KB。
3. 后端包必须含 mypyc 的 `*.pyd`（`app/application/site/sites.cp314-win_amd64.pyd`），
   出包自检为 0 个 `.pyd` 直接拒绝发布。
4. 安装/升级都要校验包内 `VERSION` + `*.pyd`，不合格整包丢弃，不要"先装上去再说"。
5. 后端起不来时先看 `logs\backend.log`（面板已把后端 stdout/stderr 落盘）。



