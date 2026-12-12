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
runtime\python\   便携 Python（python-build-standalone 3.14）
runtime\backend\  后端 + frontend\ + VERSION
web\              nginx 的前端 root（启动时按后端版本从 runtime\backend\frontend 重铺）
data\             用户配置/数据库/browser-profile（升级不覆盖）
logs\             面板日志 panel.log（>5MB 滚动为 .log.1）
```

前端由 **nginx** 托管在 **3555**（MP 架构），`/api` 反代到后端 **3556**（与 `scripts/start-local.ps1` 的约定一致）；`AMZ_SERVE_FRONTEND=1` 才回到后端单端口托管（离线兜底）。
`service-worker.js` / `sw.js` 缺失时必须返回真 404，绝不能让 `index.html` 冒充脚本体。

## 本地开发

```powershell
pwsh -File scripts\start-local.ps1 -Restart
```

- 前端：http://127.0.0.1:3555 （node `backend/public/server.js` 托管 `frontend/dist`）
- 后端：http://127.0.0.1:3556 （`python -m app.main`）
- 登录：`admin` / `AmzPilot123!`；重启后端后旧 token 失效，需重新登录


