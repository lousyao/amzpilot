using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Text;

namespace AmzPilot
{
    /// <summary>
    /// 运行时下载器：下载便携版组件并解压部署。
    ///
    /// 实现方式【直接沿用】成熟项目已验证的方案（不自己另写一套）：
    ///   - HTTP 用 .NET 内置 HttpWebRequest（不依赖系统 curl 等外部组件）
    ///   - TLS1.2 显式启用（GitHub 已禁用 TLS1.0/1.1，老系统默认协议不含 TLS1.2）
    ///   - AllowAutoRedirect=false + 逐跳手动跟随：跨主机跳转后剥离 Authorization，
    ///     避免凭据泄露给重定向目标（GitHub 302 → objects.githubusercontent.com）
    ///   - 代理：配置了代理就用；未配置/关闭时【显式直连】（request.Proxy=null）——
    ///     否则 .NET 默认会用 IE 系统代理，与"关闭代理"的语义冲突
    ///   - 系统代理读取：静态代理（ProxyEnable=1）+ PAC 脚本，两种都支持
    ///   - tar.gz 用系统自带 bsdtar 解压（Win10 1803+ 自带 libarchive 版 tar.exe）
    /// </summary>
    internal static class Downloader
    {
        /// <summary>便携版 Python 下载地址（python-build-standalone 官方发行版）。</summary>
        /// <remarks>
        /// ⚠️ 地址含具体版本号。python-build-standalone 换版本后此地址会 404，
        ///    需要同步更新（用 GitHub API 查 releases/latest 的资产名可拿到新地址）。
        ///    注意格式是 <b>tar.gz</b>（不是 zip），解压需要 bsdtar。
        /// </remarks>
        public const string PythonUrl =
            "https://github.com/astral-sh/python-build-standalone/releases/download/" +
            "20261201/cpython-3.12.16+20261201-x86_64-pc-windows-msvc-install_only.tar.gz";

        private const int TimeoutSec = 600;
        private const string PacProbeUrl = "https://github.com/";

        /// <summary>程序根目录（exe 所在目录）。</summary>
        public static string AppRoot =>
            Path.GetDirectoryName(System.Reflection.Assembly.GetExecutingAssembly().Location)
            ?? AppContext.BaseDirectory;

        // ==================== 代理 ====================

        /// <summary>
        /// 构造代理地址。
        ///
        /// 语义与成熟项目一致：
        ///   - type=http 且填了主机端口 → http://host:port
        ///   - type=system → 读 Windows 系统代理（静态优先，其次 PAC）
        ///   - 其它（关闭/为空）→ null（显式直连）
        /// </summary>
        public static string BuildProxyUrl(string targetUrl = null)
        {
            string type = (ConfigHelper.GetString("proxy_type") ?? "system").Trim().ToLowerInvariant();
            string host = (ConfigHelper.GetString("proxy_host") ?? "").Trim();
            int port = ConfigHelper.GetInt("proxy_port");

            if (type == "http" && host.Length > 0 && port > 0)
            {
                return "http://" + host + ":" + port;
            }
            if (type == "system")
            {
                return ReadSystemProxyUrl(targetUrl);
            }
            return null;
        }

        /// <summary>读取 Windows 系统代理（HKCU\...\Internet Settings）。</summary>
        private static string ReadSystemProxyUrl(string targetUrl)
        {
            string proxyServer = null;
            bool hasPac = false;
            try
            {
                using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Internet Settings"))
                {
                    if (key == null) return null;
                    var autoUrl = key.GetValue("AutoConfigURL");
                    hasPac = autoUrl is string && ((string)autoUrl).Trim().Length > 0;

                    // 仅 ProxyEnable=1 时静态代理生效：代理软件退出时会把 ProxyEnable 置 0
                    //（ProxyServer 值残留），不检查该标志会误用已失效的代理地址导致连接全部失败
                    int proxyEnable = 0;
                    try { proxyEnable = Convert.ToInt32(key.GetValue("ProxyEnable")); } catch { }
                    var server = key.GetValue("ProxyServer");
                    if (proxyEnable != 0 && server is string)
                    {
                        proxyServer = ((string)server).Trim();
                    }
                }
            }
            catch
            {
                return null;
            }

            if (!string.IsNullOrEmpty(proxyServer))
            {
                return ParseSystemProxyServer(proxyServer, targetUrl);
            }
            if (hasPac)
            {
                // PAC 按目标 URL 解析；无目标 URL 时以 GitHub 为探测目标
                string probe = string.IsNullOrEmpty(targetUrl) ? PacProbeUrl : targetUrl;
                return ResolvePacProxyUrl(probe);
            }
            return null;
        }

        /// <summary>
        /// 解析 ProxyServer 值：
        ///   - 不含 '=' → 整体视为 host:port
        ///   - 含 '=' → 按 ';' 分段取 http/https 条目（v2rayN / Clash 写
        ///     "http=host:port;https=host:port"），目标协议匹配的优先，
        ///     未匹配到时回退任一 http/https 条目；只有 socks 条目时返回 null。
        /// </summary>
        private static string ParseSystemProxyServer(string proxyServer, string targetUrl)
        {
            if (proxyServer.IndexOf('=') < 0)
            {
                return "http://" + proxyServer;
            }
            bool preferHttps = !string.IsNullOrEmpty(targetUrl)
                && targetUrl.StartsWith("https:", StringComparison.OrdinalIgnoreCase);
            string fallback = null;
            foreach (string part in proxyServer.Split(';'))
            {
                string seg = part.Trim();
                int eq = seg.IndexOf('=');
                if (eq <= 0) continue;
                string proto = seg.Substring(0, eq).Trim().ToLowerInvariant();
                string value = seg.Substring(eq + 1).Trim();
                if ((proto != "http" && proto != "https") || value.Length == 0) continue;
                if (fallback == null) fallback = value;
                if ((preferHttps && proto == "https") || (!preferHttps && proto == "http"))
                {
                    return "http://" + value;
                }
            }
            return fallback == null ? null : "http://" + fallback;
        }

        /// <summary>
        /// PAC 场景：用 WinINet 按 PAC 脚本解析目标 URL 的代理。
        /// 目标直连或解析失败返回 null；只接受 http(s) 代理（SOCKS 不可用）。
        /// </summary>
        private static string ResolvePacProxyUrl(string targetUrl)
        {
            try
            {
                Uri uri;
                if (!Uri.TryCreate(targetUrl, UriKind.Absolute, out uri)) return null;
                Uri proxy = WebRequest.GetSystemWebProxy().GetProxy(uri);
                if (proxy == null ||
                    string.Equals(proxy.AbsoluteUri, uri.AbsoluteUri, StringComparison.OrdinalIgnoreCase))
                {
                    return null;
                }
                string proxyUrl = proxy.AbsoluteUri;
                if (!proxyUrl.StartsWith("http://", StringComparison.OrdinalIgnoreCase) &&
                    !proxyUrl.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
                {
                    return null;
                }
                return proxyUrl;
            }
            catch
            {
                return null;
            }
        }

        // ==================== 下载 ====================

        /// <summary>下载文件到目标路径。失败抛异常（消息含 HTTP 状态码）。</summary>
        public static void DownloadFile(
            string url, string destFile, string proxyUrl, Action<long, long> progress = null)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(destFile));
            using (var response = SendHttpRequest(url, proxyUrl))
            using (var input = response.GetResponseStream())
            using (var output = File.Create(destFile))
            {
                var buffer = new byte[262144];
                int read;
                long done = 0;
                long total = response.ContentLength;
                while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                {
                    output.Write(buffer, 0, read);
                    done += read;
                    if (progress != null) progress(done, total);
                }
                output.Flush();
                if (done == 0) throw new IOException("下载内容为空：" + url);
            }
        }

        /// <summary>下载文本（GitHub API 等小响应）。</summary>
        public static string DownloadText(string url, string proxyUrl)
        {
            using (var response = SendHttpRequest(url, proxyUrl))
            using (var input = response.GetResponseStream())
            using (var reader = new StreamReader(input, Encoding.UTF8))
            {
                return reader.ReadToEnd();
            }
        }

        /// <summary>发起 GET 并手动跟随重定向，返回最终 2xx 响应。</summary>
        private static HttpWebResponse SendHttpRequest(string url, string proxyUrl)
        {
            // 老系统默认协议不含 TLS1.2，GitHub 已禁用 TLS1.0/1.1 → 显式启用
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;

            var current = url;
            for (int hop = 0; hop <= 6; hop++)
            {
                var request = (HttpWebRequest)WebRequest.Create(current);
                request.Method = "GET";
                request.AllowAutoRedirect = false;   // 手动跟随，跨主机剥离凭据
                request.Timeout = TimeoutSec * 1000;
                request.ReadWriteTimeout = TimeoutSec * 1000;
                request.UserAgent = "AmzPilot/1.0";
                request.Accept = "*/*";
                request.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;

                // 代理：未配置时显式直连，避免 .NET 默认使用 IE 系统代理
                if (string.IsNullOrEmpty(proxyUrl))
                {
                    request.Proxy = null;
                }
                else
                {
                    request.Proxy = new WebProxy(proxyUrl);
                }

                HttpWebResponse response;
                try
                {
                    response = (HttpWebResponse)request.GetResponse();
                }
                catch (WebException wex)
                {
                    var err = wex.Response as HttpWebResponse;
                    if (err != null)
                    {
                        int status = (int)err.StatusCode;
                        string desc = string.Format("HTTP {0} {1}", status, err.StatusDescription);
                        err.Dispose();
                        throw new IOException(desc);
                    }
                    throw new IOException(wex.Message);
                }

                int code = (int)response.StatusCode;
                if (code >= 300 && code < 400)
                {
                    var location = response.Headers[HttpResponseHeader.Location];
                    response.Dispose();
                    if (string.IsNullOrEmpty(location))
                    {
                        throw new IOException("HTTP " + code + " 重定向缺少 Location 头");
                    }
                    current = new Uri(new Uri(current), location).AbsoluteUri;
                    continue;
                }
                if (code >= 400)
                {
                    response.Dispose();
                    throw new IOException("HTTP " + code);
                }
                return response;
            }
            throw new IOException("重定向次数过多（超过 6 跳），已中止");
        }

        // ==================== 解压 ====================

        /// <summary>
        /// 解压 zip（.NET 内置）。
        ///
        /// <paramref name="stripSingleRoot"/> = true 时，若压缩包只有一个顶层目录，
        /// 剥掉它再解压（后端包由不同打包方式产出时结构可能是 AmzPilot/…）。
        /// 🔴 浏览器内核【必须传 false】—— 版本目录层级是 Playwright 定位内核的依据。
        /// </summary>
        public static void ExtractZip(string zipPath, string targetDir, bool stripSingleRoot = false)
        {
            if (Directory.Exists(targetDir))
            {
                try { Directory.Delete(targetDir, true); } catch { }
            }
            Directory.CreateDirectory(targetDir);

            using (var archive = ZipFile.OpenRead(zipPath))
            {
                var roots = archive.Entries
                    .Where(e => e.FullName.Contains("/"))
                    .Select(e => e.FullName.Split('/')[0])
                    .Distinct()
                    .ToList();
                bool strip = stripSingleRoot && roots.Count == 1;

                foreach (var entry in archive.Entries)
                {
                    if (string.IsNullOrEmpty(entry.Name)) continue;   // 目录
                    if (entry.FullName.EndsWith("/")) continue;

                    string name = entry.FullName;
                    if (strip && name.Contains("/")) name = name.Substring(name.IndexOf('/') + 1);
                    if (string.IsNullOrEmpty(name)) continue;

                    string outPath = Path.Combine(
                        targetDir, name.Replace('/', Path.DirectorySeparatorChar));
                    Directory.CreateDirectory(Path.GetDirectoryName(outPath));
                    entry.ExtractToFile(outPath, true);
                }
            }
        }

        /// <summary>
        /// 解压 tar.gz。
        ///
        /// 用系统自带 bsdtar（Win10 1803 / Server 2019 起 System32\tar.exe 即 libarchive 编译）。
        /// 找不到时抛异常，提示用户手动处理。
        /// </summary>
        public static void ExtractTarGz(string tarPath, string targetDir, string workDir)
        {
            if (!Directory.Exists(targetDir)) Directory.CreateDirectory(targetDir);

            var tarExe = ResolveTarExe();
            if (tarExe == null)
            {
                throw new FileNotFoundException(
                    "系统未找到 tar 命令，无法解压便携版 Python。" +
                    "请确认系统为 Windows 10 1803 及以上，或手动解压后放入 runtime\\python 目录。");
            }

            var psi = new System.Diagnostics.ProcessStartInfo
            {
                FileName = tarExe,
                Arguments = string.Format("-x -f \"{0}\" -C \"{1}\"", tarPath, targetDir),
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                WorkingDirectory = workDir,
            };
            using (var proc = System.Diagnostics.Process.Start(psi))
            {
                string stdout = proc.StandardOutput.ReadToEnd();
                string stderr = proc.StandardError.ReadToEnd();
                proc.WaitForExit();
                if (proc.ExitCode != 0)
                {
                    throw new IOException("解压失败（tar 退出码 " + proc.ExitCode + "）：" + stderr);
                }
            }
        }

        /// <summary>定位可用的 tar 可执行文件（系统自带优先，其次随包部署的）。</summary>
        public static string ResolveTarExe()
        {
            var system = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.System), "tar.exe");
            if (File.Exists(system)) return system;

            var local = Path.Combine(AppRoot, "runtime", "tar", "tar.exe");
            if (File.Exists(local)) return local;

            return null;
        }
    }
}
