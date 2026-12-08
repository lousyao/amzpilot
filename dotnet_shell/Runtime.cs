using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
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
        public const string BrowserAsset = "browsers.zip";
        public const int ApiPort = 3556;
        public const int ProxyPort = 3555;
        public const string CurrentVersion = "1.1.0";

        // 便携版 Python（独立构建，目标机无需安装 Python）
        private const string PythonUrl =
            "https://github.com/astral-sh/python-build-standalone/releases/download/" +
            "20260814/cpython-3.12.10+20260814-x86_64-pc-windows-msvc-install_only.zip";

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
        /// 准备运行环境（幂等）。返回执行步骤说明列表。
        /// </summary>
        public static List<string> PrepareEnvironment(
            Action<string, long, long> progress = null, bool force = false)
        {
            var steps = new List<string>();
            Directory.CreateDirectory(RuntimeDir);

            try
            {
                // 1) 便携版 Python
                if (force || FindPython() == null)
                {
                    steps.Add("下载便携版 Python 运行时…");
                    var pyZip = Path.Combine(RuntimeDir, "python.zip");
                    Download(PythonUrl, pyZip, (d, t) => progress?.Invoke("python", d, t));
                    ExtractZip(pyZip, PythonDir);
                    SafeDelete(pyZip);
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
                    steps.Add("下载后端程序包…");
                    var url = $"https://github.com/{RepoSlug}/releases/download/latest/{BackendAsset}";
                    var beZip = Path.Combine(RuntimeDir, BackendAsset);
                    Download(url, beZip, (d, t) => progress?.Invoke("backend", d, t));
                    ExtractZip(beZip, BackendDir);
                    SafeDelete(beZip);
                    if (FindBackendEntry() == null)
                    {
                        steps.Add("后端程序包解压失败");
                        return steps;
                    }
                }
                steps.Add("后端程序包就绪");

                // 3) 浏览器内核（失败不阻塞，可用系统 Chrome）
                if (force || FindBrowser() == null)
                {
                    steps.Add("下载浏览器内核…");
                    var url = $"https://github.com/{RepoSlug}/releases/download/latest/{BrowserAsset}";
                    var brZip = Path.Combine(RuntimeDir, BrowserAsset);
                    try
                    {
                        Download(url, brZip, (d, t) => progress?.Invoke("browser", d, t));
                        ExtractZip(brZip, BrowserDir);
                        SafeDelete(brZip);
                        steps.Add("浏览器内核就绪");
                    }
                    catch (Exception ex)
                    {
                        steps.Add($"浏览器内核下载失败（可改用系统 Chrome）：{ex.Message}");
                    }
                }
            }
            catch (Exception ex)
            {
                steps.Add("环境准备失败：" + ex.Message);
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
            psi.Environment["AMZ_SCOUT_ENV"] = "prod";
            // 🔴 显式告诉后端「exe 在哪」—— 数据与日志必须放 exe 同级，
            //    不能靠目录层级猜（runtime/backend/ 向上几级很容易错）。
            psi.Environment["AMZ_SCOUT_PROGRAM_DIR"] = BaseDir;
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
    }
}
