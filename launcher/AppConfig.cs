using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

namespace AmzPilot
{
    /// <summary>
    /// AmzPilot 启动器常量与路径。
    ///
    /// 布局对齐 Windows-MoviePilot（原版基线，禁止另起一套）：
    ///   runtime\Python3.14.11\  便携版 Python（python-build-standalone，解压即用，不装依赖）
    ///   runtime\venv\           虚拟环境（venv\Scripts\python.exe），依赖只装这里
    ///   runtime\backend\        AmzPilot 后端代码（对应原版 server\MoviePilot-V3）
    ///   runtime\nginx\          nginx（conf 由 config\ 模板同步）
    ///   data\                   数据库、配置、CloakBrowser 内核缓存
    ///   logs\                   面板与后端日志
    /// </summary>
    public static class AppConfig
    {
        public const string APP_NAME = "AmzPilot";
        public const string RepoSlug = "lousyao/amzpilot";

        public const string BackendAsset = "AmzPilot-backend.zip";
        public const string DepsAsset = "AmzPilot-deps.zip";
        /// <summary>nginx 运行时包（nginx.exe + conf 基础文件），随 release 下发，不进 exe。</summary>
        public const string NginxAsset = "AmzPilot-nginx.zip";

        /// <summary>按版本号拼本项目 release 资产的直链（tag 原样拼，GitHub 的 tag 带 v）。</summary>
        public static string ReleaseAssetUrl(string versionOrTag, string asset)
        {
            string tag = (versionOrTag ?? "").Trim();
            if (!tag.StartsWith("v", StringComparison.OrdinalIgnoreCase)) tag = "v" + tag;
            return "https://github.com/" + RepoSlug + "/releases/download/" + tag + "/" + asset;
        }
        public const string BackendEntryName = "amzpilot_backend.py";
        public const string VersionFileName = "VERSION";
        public const string DepsVersionFileName = "DEPS_VERSION";

        /// <summary>站点端口（nginx 监听）：浏览器访问入口，前端静态文件由 nginx 托管。</summary>
        public const int DefaultSitePort = 3555;

        /// <summary>后端 API 端口（MP 规范 3001，由 nginx 反代 /api）。</summary>
        public const int DefaultBackendPort = 3001;

        /// <summary>
        /// 当前版本：exe 只构建一次，版本以运行时后端包的 VERSION 为准，
        /// 与 Release 标签保持一致；后端未下载时回退程序集版本。
        /// </summary>
        public static string APP_VERSION
        {
            get
            {
                try
                {
                    string file = Path.Combine(BACKEND_DIR, VersionFileName);
                    if (File.Exists(file))
                    {
                        string text = File.ReadAllText(file).Trim();
                        if (text.Length > 0) return text.TrimStart('v', 'V');
                    }
                }
                catch { }
                try
                {
                    return typeof(AppConfig).Assembly.GetName().Version.ToString(3);
                }
                catch { }
                return "0.0.0";
            }
        }

        public static readonly string BASE_DIR = Path.GetFullPath(Application.StartupPath);
        public static readonly string BIN_DIR = Path.Combine(BASE_DIR, "runtime");
        /// <summary>后端数据目录（数据库 / 日志 / 浏览器 profile，由 CONFIG_DIR 环境变量交给后端）。</summary>
        public static readonly string CONFIG_DIR = Path.Combine(BASE_DIR, "data");
        /// <summary>面板自己的配置目录（app.ini），与后端数据目录分开。</summary>
        public static readonly string PANEL_CONFIG_DIR = Path.Combine(BASE_DIR, "config");
        public static readonly string LOGS_DIR = Path.Combine(BASE_DIR, "logs");
        public static readonly string TMP_DIR = Path.Combine(BASE_DIR, "tmp");

        /// <summary>便携版 Python 版本（与 EnvironmentSetup 的下载源、deps 包里的 cp314 扩展对应）。</summary>
        public const string PYTHON_VERSION = "3.14.11";

        public static readonly string PYTHON_DIR = Path.Combine(BIN_DIR, "Python" + PYTHON_VERSION);
        /// <summary>虚拟环境：依赖只装这里，便携解释器本体保持干净（原版 runtime\venv）。</summary>
        public static readonly string VENV_DIR = Path.Combine(BIN_DIR, "venv");
        public static readonly string BACKEND_DIR = Path.Combine(BIN_DIR, "backend");
        /// <summary>浏览器内核缓存：由外壳注入 CLOAKBROWSER_CACHE_DIR，后端按需下载。</summary>
        public static readonly string BROWSER_DIR = Path.Combine(CONFIG_DIR, "cloakbrowser");

        public static readonly string FRONTEND_DIR = Path.Combine(BACKEND_DIR, "frontend");
        /// <summary>nginx 托管的前端静态目录（启动前从 runtime\backend\frontend 同步）。</summary>
        public static readonly string WEB_DIR = Path.Combine(BASE_DIR, "web");

        // ---- 原面板的目录接口（AmzPilot 单版本，全部映射到实际目录）----
        public static bool IsTVersion { get { return false; } }
        public static string CurrentPythonDir { get { return PYTHON_DIR; } }
        public static string CurrentVenvDir { get { return VENV_DIR; } }
        public static string CurrentBackendDir { get { return BACKEND_DIR; } }
        public static string CurrentSiteDir { get { return BACKEND_DIR; } }
        public static string CurrentMpConfDir { get { return CONFIG_DIR; } }
        public static string CurrentMpLogDir { get { return Path.Combine(CONFIG_DIR, "logs"); } }
        public static string CurrentMpTempDir { get { return Path.Combine(CONFIG_DIR, "temp"); } }
        public static string CurrentDownloadFlagFile { get { return Path.Combine(CurrentMpLogDir, "download.flag"); } }
        public static bool DownloadFlagExists { get { return File.Exists(CurrentDownloadFlagFile); } }
        public static string CurrentCategoryYamlBackupFile { get { return Path.Combine(CONFIG_DIR, "category.yaml"); } }

        // 原面板的历史常量（AmzPilot 使用 nginx 托管前端，git / ffmpeg 仍不用，保留占位）
        public static readonly string NGINX_DIR = Path.Combine(BIN_DIR, "nginx");
        public static readonly string NGINX_CONFIG_DIR = Path.Combine(NGINX_DIR, "conf");
        public static readonly string NGINX_PID_FILE = Path.Combine(NGINX_DIR, "logs", "nginx.pid");
        public static readonly string GIT_DIR = Path.Combine(BIN_DIR, "git");
        public static readonly string GIT_CMD_DIR = Path.Combine(GIT_DIR, "cmd");
        public static readonly string GIT_BIN_DIR = Path.Combine(GIT_DIR, "bin");
        public static readonly string GIT_USR_BIN_DIR = Path.Combine(GIT_DIR, "usr", "bin");
        public static readonly string UV_DIR = Path.Combine(BIN_DIR, "uv");
        public static readonly string TAR_DIR = Path.Combine(BIN_DIR, "tar");
        public static readonly string FPCALC_DIR = Path.Combine(BIN_DIR, "fpcalc");
        public static readonly string FFMPEG_DIR = Path.Combine(BIN_DIR, "ffmpeg");

        public static readonly string APP_ICON = Path.Combine(BASE_DIR, "app.ico");
        public const string PANEL_LOG_PIPE = "AmzPilot.PanelLog";

        /// <summary>站点地址（nginx 监听端口，前端与 API 都从这里进）。</summary>
        public static string SITE_URL
        {
            get { return "http://127.0.0.1:" + AppSettings.Current.NginxPort + "/"; }
        }

        public static string ReleasePageUrl
        {
            get { return "https://github.com/" + RepoSlug + "/releases/latest"; }
        }

        public static Icon GetAppIcon()
        {
            if (File.Exists(APP_ICON))
            {
                try { return new Icon(APP_ICON, 256, 256); }
                catch { }
            }
            try
            {
                Icon icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (icon != null) return icon;
            }
            catch { }
            return null;
        }

        /// <summary>
        /// 便携版 python.exe（原版布局是单层 runtime\Python3.14.x\python.exe；
        /// 老安装目录是双层 runtime\python\python\python.exe，这里一并兼容）。
        /// </summary>
        public static string GetPythonExe()
        {
            string direct = Path.Combine(PYTHON_DIR, "python.exe");
            if (File.Exists(direct)) return direct;
            try
            {
                if (Directory.Exists(PYTHON_DIR))
                {
                    foreach (string f in Directory.EnumerateFiles(PYTHON_DIR, "python.exe", SearchOption.AllDirectories))
                    {
                        return f;
                    }
                }
            }
            catch { }
            return null;
        }

        /// <summary>虚拟环境里的 python.exe（后端只能用它启动，依赖都在这里）。</summary>
        public static string GetVenvPython()
        {
            string exe = Path.Combine(VENV_DIR, "Scripts", "python.exe");
            return File.Exists(exe) ? exe : null;
        }

        /// <summary>
        /// 后端实际使用的解释器：venv 优先；venv 还没建好时回退便携版（仅用于创建 venv 等准备动作）。
        /// </summary>
        public static string GetRuntimePython()
        {
            return GetVenvPython() ?? GetPythonExe();
        }

        /// <summary>python.exe 所在目录（便携版解释器的 home）。</summary>
        public static string GetPythonHome()
        {
            string exe = GetPythonExe();
            return exe == null ? PYTHON_DIR : Path.GetDirectoryName(exe);
        }

        public static string GetBackendEntry()
        {
            string entry = Path.Combine(BACKEND_DIR, BackendEntryName);
            return File.Exists(entry) ? entry : null;
        }

        /// <summary>
        /// 后端程序包是否完整：只有入口文件、缺少 app 包（解压被打断的典型残留）视为不完整，
        /// 需要重新下载，否则后端起不来只会报 ModuleNotFoundError。
        /// </summary>
        public static bool IsBackendComplete()
        {
            return GetBackendEntry() != null
                && File.Exists(Path.Combine(BACKEND_DIR, "app", "main.py"));
        }

        /// <summary>运行环境是否就绪：venv 解释器 + 后端入口（缺一不可）。</summary>
        public static bool IsReady()
        {
            return GetVenvPython() != null && GetPythonExe() != null && GetBackendEntry() != null;
        }

        /// <summary>服务进程需要的 PATH（venv\Scripts 优先，其次便携版 Python，最后面板目录）。</summary>
        public static string BuildEnvPath()
        {
            string pyHome = GetPythonHome();
            return Path.Combine(VENV_DIR, "Scripts") + ";" + pyHome + ";" + Path.Combine(pyHome, "Scripts") + ";" +
                   BASE_DIR + ";" + Environment.GetEnvironmentVariable("PATH");
        }
    }
}
