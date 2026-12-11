using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Threading;
using System.Threading.Tasks;

namespace AmzPilot
{
    /// <summary>
    /// 运行环境与服务控制。
    ///
    /// 运行时目录结构（exe 同级）：
    ///   runtime\python\    便携版 Python（独立构建，解压即用）
    ///   runtime\backend\   后端程序包（Python + FastAPI，业务逻辑都在这）
    ///   runtime\browsers\  浏览器内核（Chromium）
    ///   data\              数据库与配置
    ///   logs\              运行日志
    /// </summary>
    internal static class Runtime
    {
        public const string RepoSlug = "lousyao/amzpilot";
        public const string BackendAsset = "AmzPilot-backend.zip";
        // 依赖包单独发一个资产：它很大（几百 MB）但很少变，
        // 只有 DEPS_VERSION 变了才重新下载，日常更新只拉后端代码包。
        public const string DepsAsset = "AmzPilot-deps.zip";
        public const string BrowserAsset = "browsers.zip";
        public const int ApiPort = 3555;
        public const int ProxyPort = 3555;

        /// <summary>
        /// 当前版本：取自程序集版本（csproj 的 Version，CI 用 tag 注入）。
        /// 🔴 不要在这里写死版本号 —— 写死后每次发版都要改代码，
        ///    而且面板显示的版本会和 Release 标签对不上。
        /// </summary>
        public static string CurrentVersion
        {
            get
            {
                // 🔴 exe 只构建一次：版本以「运行时后端包」里的 VERSION 为准，
                //    这样面板「检查更新」比较的是 amzpilot 版本，而不是 exe 自身版本。
                try
                {
                    var file = Path.Combine(BackendDir, "VERSION");
                    if (File.Exists(file))
                    {
                        var text = File.ReadAllText(file).Trim();
                        if (text.Length > 0) return text;
                    }
                }
                catch { }
                try
                {
                    var v = System.Reflection.Assembly.GetExecutingAssembly().GetName().Version;
                    if (v != null && v.Major > 0)
                    {
                        return string.Format("{0}.{1}.{2}", v.Major, v.Minor, v.Build);
                    }
                }
                catch { }
                return "0.0.0";
            }
        }

        /// <summary>本地依赖包版本标记（后端包里的 DEPS_VERSION）。</summary>
        public static string LocalDepsVersion
        {
            get
            {
                try
                {
                    var marker = Path.Combine(PythonHome(), ".amz_deps_version");
                    if (File.Exists(marker)) return File.ReadAllText(marker).Trim();
                }
                catch { }
                return null;
            }
        }

        /// <summary>后端包里声明的依赖包版本。</summary>
        public static string BackendDepsVersion
        {
            get
            {
                try
                {
                    var file = Path.Combine(BackendDir, "DEPS_VERSION");
                    if (File.Exists(file)) return File.ReadAllText(file).Trim();
                }
                catch { }
                return null;
            }
        }

        // 便携版 Python（独立构建，目标机无需安装 Python）
        private const string PythonUrl = Downloader.PythonUrl;

        private static readonly HttpClient Http = new HttpClient
        {
            Timeout = TimeSpan.FromMinutes(20),
            DefaultRequestHeaders =
            {
                { "User-Agent", "amzpilot" },
            },
        };

        // 🔴 Win10 上首次 TLS 握手可能很慢，且默认连接池在目标机被改小过，
        //    显式放大连接数，避免大文件下载（内核 200MB+）频繁重连。
        static Runtime()
        {
            ServicePointManager.DefaultConnectionLimit = 32;
            ServicePointManager.SecurityProtocol =
                SecurityProtocolType.Tls12 | SecurityProtocolType.Tls11 | SecurityProtocolType.Tls;
        }

        public static string BaseDir =>
            AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);

        public static string RuntimeDir => Path.Combine(BaseDir, "runtime");
        public static string PythonDir => Path.Combine(RuntimeDir, "python");
        public static string BackendDir => Path.Combine(RuntimeDir, "backend");
        public static string BrowserDir => Path.Combine(RuntimeDir, "browsers");
        public static string DataDir => Path.Combine(BaseDir, "data");
        public static string LogDir => Path.Combine(BaseDir, "logs");

        public static string SiteUrl => $"http://127.0.0.1:{ProxyPort}/";
        public static string ReleasePageUrl => $"https://github.com/{RepoSlug}/releases/latest";

        // ---------------- 环境定位 ----------------

        public static string FindPython()
        {
            if (!Directory.Exists(PythonDir)) return null;
            var direct = Path.Combine(PythonDir, "python.exe");
            if (File.Exists(direct)) return direct;
            return Directory.EnumerateFiles(PythonDir, "python.exe", SearchOption.AllDirectories)
                .FirstOrDefault();
        }

        /// <summary>python.exe 所在目录（依赖包要合并到这里的 Lib/site-packages）。</summary>
        public static string PythonHome()
        {
            var exe = FindPython();
            return exe == null ? PythonDir : Path.GetDirectoryName(exe);
        }

        public static string FindBackendEntry()
        {
            var entry = Path.Combine(BackendDir, "amzpilot_backend.py");
            return File.Exists(entry) ? entry : null;
        }

        public static string FindBrowser()
        {
            if (!Directory.Exists(BrowserDir)) return null;
            return Directory.EnumerateFiles(BrowserDir, "chrome.exe", SearchOption.AllDirectories)
                .FirstOrDefault();
        }

        public static bool IsReady() =>
            FindPython() != null && FindBackendEntry() != null;

        // ---------------- 环境准备 ----------------

        /// <summary>
        /// 资产下载地址。
        ///
        /// 🔴 关键：GitHub 的「最新版」别名是 ``releases/latest/download/<资产>``。
        ///    ``releases/download/latest/<资产>`` 会把 latest 当成 tag，
        ///    仓库没有这个 tag 时直接 404 —— 这正是 2026-12-09 首次运行
        ///    「下载后端程序包… 环境准备失败：HTTP 404」的原因。
        /// </summary>
        public static string AssetUrl(string asset, string version = "latest")
        {
            string tag = (version ?? "").Trim();
            if (tag.Length == 0 || string.Equals(tag, "latest", StringComparison.OrdinalIgnoreCase))
            {
                return string.Format(
                    "https://github.com/{0}/releases/latest/download/{1}", RepoSlug, asset);
            }
            return string.Format(
                "https://github.com/{0}/releases/download/{1}/{2}", RepoSlug, tag, asset);
        }

        /// <summary>下载 Release 资产；latest 解析失败时用 GitHub API 兜底定位真实资产地址。</summary>
        private static void DownloadAsset(
            string asset, string dest, string version, Action<long, long> progress)
        {
            string proxy = Downloader.BuildProxyUrl();
            try
            {
                Downloader.DownloadFile(AssetUrl(asset, version), dest, proxy, progress);
                return;
            }
            catch (Exception ex)
            {
                // 404 → 用 API 拿 releases/latest 的 browser_download_url 再试一次
                if (!IsNotFound(ex)) throw;
                string fallback = ResolveAssetUrlFromApi(asset, version);
                if (string.IsNullOrEmpty(fallback)) throw;
                Downloader.DownloadFile(fallback, dest, proxy, progress);
            }
        }

        private static bool IsNotFound(Exception ex)
        {
            return ex is IOException
                && ex.Message.IndexOf("404", StringComparison.Ordinal) >= 0;
        }

        /// <summary>用 GitHub API 查某个资产的真实下载地址（查不到返回 null）。</summary>
        private static string ResolveAssetUrlFromApi(string asset, string version)
        {
            try
            {
                string api = string.Equals(version, "latest", StringComparison.OrdinalIgnoreCase)
                    ? string.Format("https://api.github.com/repos/{0}/releases/latest", RepoSlug)
                    : string.Format("https://api.github.com/repos/{0}/releases/tags/{1}", RepoSlug, version);
                string json = Downloader.DownloadText(api, Downloader.BuildProxyUrl());
                if (string.IsNullOrEmpty(json)) return null;

                // assets 数组里 name 在 browser_download_url 之前，按名字定位后取地址
                var pattern = new Regex(
                    "\"name\"\\s*:\\s*\"" + Regex.Escape(asset) +
                    "\".{0,400}?\"browser_download_url\"\\s*:\\s*\"([^\"]+)\"",
                    RegexOptions.Singleline);
                var match = pattern.Match(json);
                return match.Success ? match.Groups[1].Value : null;
            }
            catch
            {
                return null;
            }
        }

        /// <summary>
        /// 准备运行环境（幂等）。返回执行步骤说明列表。
        /// </summary>
        /// <param name="progress">进度回调 stage/done/total。</param>
        /// <param name="force">强制重下【后端程序包】（升级用，不重下 Python/内核）。</param>
        /// <param name="full">强制重下全部组件（Python + 后端 + 内核）。</param>
        /// <param name="version">Release 标签；latest 表示最新版。</param>
        public static List<string> PrepareEnvironment(
            Action<string, long, long> progress = null, bool force = false, bool full = false,
            string version = "latest")
        {
            var steps = new List<string>();
            Directory.CreateDirectory(RuntimeDir);

            try
            {
                // 1) 便携版 Python
                if (full || FindPython() == null)
                {
                    steps.Add("下载便携版 Python 运行时…");
                    var pyArchive = Path.Combine(RuntimeDir, "python.tar.gz");
                    Downloader.DownloadFile(
                        PythonUrl, pyArchive, Downloader.BuildProxyUrl(),
                        progress == null ? null : (Action<long, long>)((d, t) => progress("python", d, t)));
                    steps.Add("解压便携版 Python…");
                    Downloader.ExtractTarGz(pyArchive, PythonDir, RuntimeDir);
                    SafeDelete(pyArchive);
                    if (FindPython() == null)
                    {
                        steps.Add("便携版 Python 解压失败");
                        return steps;
                    }
                }
                steps.Add("便携版 Python 就绪");

                // 2) 后端程序包
                if (force || FindBackendEntry() == null)
                {
                    steps.Add(force ? "更新后端程序包…" : "下载后端程序包…");
                    // 先清空旧目录：升级时要换成新包，留着旧文件会新旧混杂
                    if (Directory.Exists(BackendDir))
                    {
                        try { Directory.Delete(BackendDir, true); }
                        catch (Exception ex)
                        {
                            steps.Add("旧后端目录清理失败（服务可能仍在运行，请先停止服务）：" + ex.Message);
                            return steps;
                        }
                    }
                    var beZip = Path.Combine(RuntimeDir, BackendAsset);
                    DownloadAsset(
                        BackendAsset, beZip, version,
                        progress == null ? null : (Action<long, long>)((d, t) => progress("backend", d, t)));
                    Downloader.ExtractZip(beZip, BackendDir, true);
                    SafeDelete(beZip);
                    if (FindBackendEntry() == null)
                    {
                        steps.Add("后端程序包解压失败");
                        return steps;
                    }
                }
                steps.Add("后端程序包就绪");

                // 2.5) 第三方依赖（跟着后端包的 DEPS_VERSION 走，只在变化时重下）
                string wantDeps = BackendDepsVersion;
                bool depsOk = wantDeps == null || string.Equals(LocalDepsVersion, wantDeps, StringComparison.OrdinalIgnoreCase);
                if (!depsOk || force)
                {
                    steps.Add("下载运行依赖包（几百 MB，首次较慢）…");
                    var depsZip = Path.Combine(RuntimeDir, DepsAsset);
                    DownloadAsset(
                        DepsAsset, depsZip, version,
                        progress == null ? null : (Action<long, long>)((d, t) => progress("deps", d, t)));
                    steps.Add("解压运行依赖包…");
                    // 🔴 不能直接解压到 PythonDir：Downloader.ExtractZip 会先清空目标目录，
                    //    那样刚解压好的便携版 Python 会被整个删掉（首启“缺少 python.exe”的根因）。
                    //    先解到临时目录，再把 Lib 合并进 PythonDir。
                    // 依赖必须合并进「python.exe 所在目录」的 Lib/site-packages，
                    // 否则便携版 Python 找不到这些包。
                    var pyHome = PythonHome();
                    var depsTmp = Path.Combine(RuntimeDir, ".deps_tmp");
                    if (Directory.Exists(depsTmp)) Directory.Delete(depsTmp, true);
                    Downloader.ExtractZip(depsZip, depsTmp, false);
                    MergeInto(depsTmp, pyHome);
                    try { Directory.Delete(depsTmp, true); } catch { }
                    SafeDelete(depsZip);
                    if (wantDeps != null)
                    {
                        try { File.WriteAllText(Path.Combine(pyHome, ".amz_deps_version"), wantDeps); } catch { }
                    }
                    steps.Add("运行依赖包就绪");
                }

                // 3) 浏览器内核（发行版默认下载）
                //    最终运行环境可能没有装任何浏览器，采集依赖 CDP 9222，
                //    所以默认自带一份 Chromium 并以调试端口拉起；
                //    只有显式配置 download_browser=0 才跳过（改用系统 Chrome）。
                bool wantBrowser = !IsFalse(ConfigHelper.GetString("download_browser", "1"));
                if (!wantBrowser)
                {
                    steps.Add("浏览器内核：已配置跳过（使用系统 Chrome）");
                }
                else if (full || FindBrowser() == null)
                {
                    steps.Add("下载浏览器内核…");
                    var brZip = Path.Combine(RuntimeDir, BrowserAsset);
                    try
                    {
                        DownloadAsset(
                            BrowserAsset, brZip, version,
                            progress == null ? null : (Action<long, long>)((d, t) => progress("browser", d, t)));
                        // 🔴 内核【不能剥外层目录】：Playwright 靠
                        //    PLAYWRIGHT_BROWSERS_PATH/<版本目录>/chrome-win64/chrome.exe 定位。
                        Downloader.ExtractZip(brZip, BrowserDir, false);
                        SafeDelete(brZip);
                        steps.Add("浏览器内核就绪");
                    }
                    catch (Exception ex)
                    {
                        bool notFound = ex.Message != null && ex.Message.Contains("404");
                        steps.Add(notFound
                            ? "浏览器内核下载失败：发行版缺少 browsers.zip 资产（HTTP 404），采集将无法连接 CDP"
                            : $"浏览器内核下载失败（采集将无法连接 CDP）：{ex.Message}");
                    }
                }
            }
            catch (Exception ex)
            {
                steps.Add("环境准备失败：" + ex.Message);
            }
            return steps;
        }

        /// <summary>配置里的布尔值，兼容 1/0、true/false、yes/no。</summary>
        private static bool IsTrue(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return false;
            var v = raw.Trim().ToLowerInvariant();
            return v == "1" || v == "true" || v == "yes" || v == "on";
        }

        /// <summary>显式关闭（0/false/no/off）；空值按“未配置”处理，不当作关闭。</summary>
        private static bool IsFalse(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return false;
            var v = raw.Trim().ToLowerInvariant();
            return v == "0" || v == "false" || v == "no" || v == "off";
        }

        // ---------------- 内置浏览器（CDP 9222） ----------------

        private static Process _browserProcess;

        private const int CdpPort = 9222;

        /// <summary>9222 上是否已经有可用的 CDP（用户自己的 Chrome 或上一次拉起的实例）。</summary>
        public static bool CdpAlive()
        {
            try
            {
                using (var client = new HttpClient { Timeout = TimeSpan.FromSeconds(3) })
                {
                    var resp = client.GetAsync($"http://127.0.0.1:{CdpPort}/json/version")
                        .GetAwaiter().GetResult();
                    return resp.IsSuccessStatusCode;
                }
            }
            catch
            {
                return false;
            }
        }

        /// <summary>
        /// 拉起内置 Chromium 并开放 CDP 9222，供后端采集使用。
        /// 已经能连上 9222 时直接复用，不重复开进程。
        /// </summary>
        public static bool StartBundledBrowser(out string message)
        {
            message = null;
            if (CdpAlive())
            {
                message = $"CDP {CdpPort} 已可用，复用现有浏览器";
                return true;
            }
            var chrome = FindBrowser();
            if (chrome == null)
            {
                message = @"未找到浏览器内核（runtime\browsers\**\chrome.exe），采集将无法连接 CDP";
                return false;
            }

            var profile = Path.Combine(DataDir, "browser-profile");
            Directory.CreateDirectory(profile);
            // 服务器/无桌面环境默认无头；需要人工登录 Amazon 时可配置 browser_headless=0
            bool headless = !IsFalse(ConfigHelper.GetString("browser_headless", "1"));

            var args = new StringBuilder();
            args.Append($"--remote-debugging-port={CdpPort} --remote-debugging-address=127.0.0.1 ");
            args.Append($"--user-data-dir=\"{profile}\" ");
            args.Append("--no-first-run --no-default-browser-check --disable-background-networking ");
            args.Append("--disable-sync --disable-extensions --disable-popup-blocking ");
            args.Append("--disable-features=Translate,OptimizationHints,MediaRouter ");
            args.Append("--window-size=1366,900 ");
            if (headless) args.Append("--headless=new ");
            args.Append("about:blank");

            var psi = new ProcessStartInfo
            {
                FileName = chrome,
                Arguments = args.ToString(),
                WorkingDirectory = Path.GetDirectoryName(chrome),
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
            };
            try
            {
                _browserProcess = Process.Start(psi);
            }
            catch (Exception ex)
            {
                message = "浏览器内核启动失败：" + ex.Message;
                return false;
            }

            // 等 CDP 端口就绪（冷启动一般 1-3 秒）
            for (int i = 0; i < 30; i++)
            {
                System.Threading.Thread.Sleep(500);
                if (CdpAlive())
                {
                    message = $"内置浏览器已启动（CDP {CdpPort}{(headless ? "，无头模式" : "")}）";
                    return true;
                }
            }
            message = $"浏览器已启动但 CDP {CdpPort} 未就绪，采集可能不可用";
            return false;
        }

        /// <summary>停止由本程序拉起的浏览器（外部 Chrome 不动）。</summary>
        public static void StopBundledBrowser()
        {
            try
            {
                if (_browserProcess != null && !_browserProcess.HasExited)
                {
                    _browserProcess.Kill();
                    _browserProcess.WaitForExit(5000);
                }
            }
            catch { }
            _browserProcess = null;
        }

        /// <summary>只更新后端程序包（调用前必须先停止服务，否则文件被占用）。</summary>
        public static List<string> UpdateBackend(string version = "latest")
        {
            var steps = new List<string>();
            try
            {
                if (Directory.Exists(BackendDir))
                {
                    try { Directory.Delete(BackendDir, true); }
                    catch (Exception ex)
                    {
                        steps.Add("旧后端目录清理失败（请先停止服务）：" + ex.Message);
                        return steps;
                    }
                }
                steps.Add("下载后端程序包…");
                var beZip = Path.Combine(RuntimeDir, BackendAsset);
                DownloadAsset(BackendAsset, beZip, version, null);
                Downloader.ExtractZip(beZip, BackendDir, true);
                SafeDelete(beZip);
                // 后端包换了，依赖版本可能一起变（很少变，变了才重下）
                string want = BackendDepsVersion;
                if (want != null &&
                    !string.Equals(LocalDepsVersion, want, StringComparison.OrdinalIgnoreCase))
                {
                    steps.Add("依赖版本变化，下载运行依赖包…");
                    var depsZip = Path.Combine(RuntimeDir, DepsAsset);
                    DownloadAsset(DepsAsset, depsZip, version, null);
                    var depsTmp = Path.Combine(RuntimeDir, ".deps_tmp");
                    if (Directory.Exists(depsTmp)) Directory.Delete(depsTmp, true);
                    Downloader.ExtractZip(depsZip, depsTmp, false);
                    MergeInto(depsTmp, PythonHome());
                    try { Directory.Delete(depsTmp, true); } catch { }
                    SafeDelete(depsZip);
                    try { File.WriteAllText(Path.Combine(PythonHome(), ".amz_deps_version"), want); } catch { }
                }
                steps.Add(FindBackendEntry() != null ? "后端程序包就绪" : "后端程序包解压失败");
            }
            catch (Exception ex)
            {
                steps.Add("后端更新失败：" + ex.Message);
            }
            return steps;
        }

        private static void Download(string url, string dest, Action<long, long> progress)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(dest));
            var tmp = dest + ".part";
            using (var resp = Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead)
                .GetAwaiter().GetResult())
            {
                resp.EnsureSuccessStatusCode();
                var total = resp.Content.Headers.ContentLength ?? 0;
                long done = 0;
                using (var input = resp.Content.ReadAsStreamAsync().GetAwaiter().GetResult())
                using (var output = File.Create(tmp))
                {
                    var buffer = new byte[262144];
                    int read;
                    while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        output.Write(buffer, 0, read);
                        done += read;
                        progress?.Invoke(done, total);
                    }
                }
            }
            if (File.Exists(dest)) File.Delete(dest);
            File.Move(tmp, dest);
        }

        /// <summary>解压 zip，自动剥掉最外层目录。</summary>
        private static void ExtractZip(string zipPath, string target)
        {
            if (Directory.Exists(target))
            {
                try { Directory.Delete(target, true); } catch { }
            }
            Directory.CreateDirectory(target);

            using (var archive = ZipFile.OpenRead(zipPath))
            {
                var roots = archive.Entries
                    .Where(e => e.FullName.Contains('/'))
                    .Select(e => e.FullName.Split('/')[0])
                    .Distinct()
                    .ToList();
                bool strip = roots.Count == 1;

                foreach (var entry in archive.Entries)
                {
                    if (string.IsNullOrEmpty(entry.Name)) continue;
                    var name = entry.FullName;
                    if (strip && name.Contains('/')) name = name.Substring(name.IndexOf('/') + 1);
                    if (string.IsNullOrEmpty(name)) continue;

                    var outPath = Path.Combine(target, name.Replace('/', Path.DirectorySeparatorChar));
                    if (entry.FullName.EndsWith("/")) continue;

                    Directory.CreateDirectory(Path.GetDirectoryName(outPath));
                    entry.ExtractToFile(outPath, true);
                }
            }
        }

        /// <summary>把 sourceDir 的内容合并进 targetDir（同盘优先移动，避免几百 MB 复制）。</summary>
        private static void MergeInto(string sourceDir, string targetDir)
        {
            Directory.CreateDirectory(targetDir);
            foreach (var dir in Directory.GetDirectories(sourceDir, "*", SearchOption.AllDirectories))
            {
                Directory.CreateDirectory(dir.Replace(sourceDir, targetDir));
            }
            foreach (var file in Directory.GetFiles(sourceDir, "*", SearchOption.AllDirectories))
            {
                var rel = file.Substring(sourceDir.Length).TrimStart(Path.DirectorySeparatorChar);
                var dest = Path.Combine(targetDir, rel);
                var parent = Path.GetDirectoryName(dest);
                if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);
                try
                {
                    if (File.Exists(dest)) File.Delete(dest);
                    File.Move(file, dest);
                }
                catch
                {
                    try { File.Copy(file, dest, true); } catch { }
                }
            }
        }

        private static void SafeDelete(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch { }
        }

        // ---------------- 服务启停 ----------------

        /// <summary>启动后端进程（不弹命令行窗口）。</summary>
        public static void StartBackend(string python, string entry)
        {
            var psi = new ProcessStartInfo
            {
                FileName = python,
                Arguments = $"\"{entry}\"",
                WorkingDirectory = Path.GetDirectoryName(entry),
                UseShellExecute = false,
                CreateNoWindow = true,       // 不弹黑色命令行窗口
                WindowStyle = ProcessWindowStyle.Hidden,
            };
            // MP 体系的后端按 CONFIG_DIR 找配置与数据库：固定放到 exe 同级 data/，
            // 这样升级后端包不会清掉用户的数据。
            Directory.CreateDirectory(DataDir);
            psi.Environment["CONFIG_DIR"] = DataDir;
            psi.Environment["PORT"] = ApiPort.ToString();
            psi.Environment["NGINX_PORT"] = ProxyPort.ToString();
            psi.Environment["AMZ_FRONTEND_DIST"] = Path.Combine(Path.GetDirectoryName(entry), "frontend");
            // 🔴 UTF-8：Windows 控制台/文件默认 GBK，日志里中文会变成乱码。
            psi.Environment["PYTHONUTF8"] = "1";
            psi.Environment["PYTHONIOENCODING"] = "utf-8";
            psi.Environment["PYTHONPATH"] = Path.GetDirectoryName(entry);
            Process.Start(psi);
        }


        /// <summary>优雅停止后端：走服务自己的关闭接口。</summary>
        public static bool StopBackend()
        {
            try
            {
                using (var client = new HttpClient { Timeout = TimeSpan.FromSeconds(10) })
                {
                    var content = new StringContent("{}", System.Text.Encoding.UTF8, "application/json");
                    var resp = client
                        .PostAsync($"http://127.0.0.1:{ApiPort}/api/v1/shutdown", content)
                        .GetAwaiter().GetResult();
                    return resp.IsSuccessStatusCode;
                }
            }
            catch
            {
                return false;
            }
        }

        /// <summary>异步查询服务状态（UI 线程绝不能同步等网络）。</summary>
        public static async Task<(bool running, string error, string detail)> QueryStatusAsync()
        {
            try
            {
                using (var client = new HttpClient { Timeout = TimeSpan.FromSeconds(3) })
                {
                    var resp = await client.GetAsync(
                        $"http://127.0.0.1:{ApiPort}/api/v1/status");
                    if (!resp.IsSuccessStatusCode) return (false, null, "后端未启动");

                    var json = await resp.Content.ReadAsStringAsync();
                    var root = JsonNodeHelper.ParseObject(json);
                    var data = JsonNodeHelper.GetSection(root, "data");
                    bool running = JsonNodeHelper.GetBool(data, "running");
                    string error = JsonNodeHelper.GetString(data, "last_error");
                    var guard = JsonNodeHelper.GetSection(data, "guard");
                    int used = JsonNodeHelper.GetInt(guard, "daily_used");
                    int budget = JsonNodeHelper.GetInt(guard, "daily_budget");
                    string detail = budget > 0 ? $"今日配额 {used}/{budget}" : "";
                    return (running, error, detail);
                }
            }
            catch
            {
                return (false, null, "后端未启动");
            }
        }

        /// <summary>查询服务状态（同步版本，仅供命令行模式使用）。</summary>
        public static (bool running, string error, string detail) QueryStatus()
        {
            try
            {
                using (var client = new HttpClient { Timeout = TimeSpan.FromSeconds(3) })
                {
                    var resp = client
                        .GetAsync($"http://127.0.0.1:{ApiPort}/api/v1/status")
                        .GetAwaiter().GetResult();
                    if (!resp.IsSuccessStatusCode) return (false, null, "后端未启动");

                    var json = resp.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                    var root = JsonNodeHelper.ParseObject(json);
                    var data = JsonNodeHelper.GetSection(root, "data");
                    bool running = JsonNodeHelper.GetBool(data, "running");
                    string error = JsonNodeHelper.GetString(data, "last_error");
                    var guard = JsonNodeHelper.GetSection(data, "guard");
                    int used = JsonNodeHelper.GetInt(guard, "daily_used");
                    int budget = JsonNodeHelper.GetInt(guard, "daily_budget");
                    string detail = budget > 0 ? $"今日配额 {used}/{budget}" : "";
                    return (running, error, detail);
                }
            }
            catch
            {
                return (false, null, "后端未启动");
            }
        }

        // ---------------- 版本 ----------------

        /// <summary>查询 GitHub 最新版本号。</summary>
        public static async Task<string> FetchLatestVersion()
        {
            try
            {
                var request = new HttpRequestMessage(
                    HttpMethod.Get,
                    $"https://api.github.com/repos/{RepoSlug}/releases/latest");
                request.Headers.TryAddWithoutValidation("Accept", "application/vnd.github+json");
                var resp = await Http.SendAsync(request);
                if (!resp.IsSuccessStatusCode) return null;
                var root = JsonNodeHelper.ParseObject(await resp.Content.ReadAsStringAsync());
                return JsonNodeHelper.GetString(root, "tag_name")?.TrimStart('v', 'V');
            }
            catch { }
            return null;
        }

        /// <summary>最新版本是否比当前版本新。</summary>
        public static bool IsNewer(string latest, string current)
        {
            try
            {
                return new Version(NormalizeVersion(latest)) > new Version(NormalizeVersion(current));
            }
            catch
            {
                return false;
            }
        }

        /// <summary>把 1 / 1.2 补成 1.0.0 / 1.2.0，供 Version 比较。</summary>
        private static string NormalizeVersion(string v)
        {
            string t = (v ?? "").Trim().TrimStart('v', 'V');
            int dash = t.IndexOf('-');
            if (dash > 0) t = t.Substring(0, dash);
            var parts = t.Split('.');
            if (parts.Length == 1) return t + ".0.0";
            if (parts.Length == 2) return t + ".0";
            return t;
        }
    }
}
