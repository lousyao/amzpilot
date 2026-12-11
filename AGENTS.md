# AMZPilot v2 —— 开发与发布约定

## 硬性规则

1. **每次修复/更新都必须推进版本号**：`python build.py --bump`（同时改 `backend/version.py`
   的 `APP_VERSION`/`FRONTEND_VERSION` 与 `dotnet_shell/AmzPilot.csproj`）。
   版本号不变时浏览器里的旧 Service Worker 预缓存仍会命中，看起来就像“代码回滚了”。
2. **动手前先 `git pull`**：`main` 是唯一开发分支，V1 历史在 `v1-archive` / 标签 `v1-final`。
3. **不要替换成熟的启动方案**：外壳只做“下载运行时 + 拉起进程 + 展示状态”。
4. 发布前必须脱敏：`backend/config/user.db`、`backend/data/*.db`、`logs/`、`*.zip` 不提交。

## 构建 / 发布

```powershell
python build.py --bump --backend-package --browser-package   # 版本+1，出后端包与浏览器包
python build.py --shell                                       # 只在 <Version> 变化时才需要
```

Release 需要三个资产（外壳按 `releases/latest` 解析，三个都必须挂在最新 tag 上）：

| 资产 | 内容 | 何时重发 |
| --- | --- | --- |
| `AmzPilot.exe` | .NET Framework 4.8 WinForms 外壳（约 48 KB，内置自更新、托盘常驻） | 外壳代码变化时 |
| `AmzPilot-backend.zip` | 后端 + `frontend/dist` + `VERSION`/`DEPS_VERSION` | 每次修复 |
| `AmzPilot-deps.zip` | 第三方依赖（`Lib/site-packages/...`） | 依赖变化时 |

**浏览器不要自己造**：采集用的是 MoviePilot 自带浏览器栈 `cloakbrowser`（定制反检测 Chromium）。
内核由后端首次使用时自动下载并缓存到 `data\cloakbrowser`（外壳注入 `CLOAKBROWSER_CACHE_DIR`
与 `HTTP(S)_PROXY`），启动走 `cloakbrowser.launch_persistent_context(_async)`，
不再自建 `executable_path`、不再常驻 CDP 9222。`build.py --browser-package` 只在需要离线镜像时手动用。

## 发行版运行时布局（外壳 `dotnet_shell/Runtime.cs`）

```
AmzPilot.exe
runtime\python\   便携 Python（python-build-standalone 3.14）
runtime\backend\  后端 + frontend\ + VERSION
runtime\browsers\ 内置 Chromium，启动时 --remote-debugging-port=9222 拉起
data\             用户配置/数据库/browser-profile（升级不覆盖）
logs\             面板日志与 cli.log
```

前端与 API 同在 **3555**（后端 `app/amz_frontend.py` 托管 `dist` 并做 SPA 回退）。
`service-worker.js` / `sw.js` 缺失时必须返回真 404，绝不能让 `index.html` 冒充脚本体。

## 本地开发

```powershell
pwsh -File scripts\start-local.ps1 -Restart
```

- 前端：http://127.0.0.1:3555 （node `backend/public/server.js` 托管 `frontend/dist`）
- 后端：http://127.0.0.1:3556 （`python -m app.main`）
- 登录：`admin` / `AmzPilot123!`；重启后端后旧 token 失效，需重新登录
