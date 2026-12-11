using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace AmzPilot
{
    /// <summary>
    /// 单端口前端服务：托管前端静态文件，并把 /api 反代给后端。
    ///
    /// 为什么放在 exe 里而不是后端：v2 后端是 MoviePilot 体系，只跑 API；
    /// 开发时用 node 的 server.js 托管 dist，发行版不能再要求用户装 Node，
    /// 所以由 .NET 这边用 HttpListener 做同样的事（纯静态 + 反代）。
    /// </summary>
    internal static class FrontendServer
    {
        private static HttpListener _listener;
        private static CancellationTokenSource _cts;
        private static string _distDir;
        private static int _backendPort = 3556;
        private static readonly HttpClient Upstream = new HttpClient(new HttpClientHandler
        {
            AllowAutoRedirect = false,
            UseProxy = false,
        })
        {
            Timeout = TimeSpan.FromMinutes(10),
        };

        private static readonly Dictionary<string, string> Mime = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            { ".html", "text/html; charset=utf-8" },
            { ".js", "text/javascript; charset=utf-8" },
            { ".mjs", "text/javascript; charset=utf-8" },
            { ".css", "text/css; charset=utf-8" },
            { ".json", "application/json; charset=utf-8" },
            { ".webmanifest", "application/manifest+json; charset=utf-8" },
            { ".svg", "image/svg+xml" },
            { ".png", "image/png" },
            { ".jpg", "image/jpeg" },
            { ".jpeg", "image/jpeg" },
            { ".gif", "image/gif" },
            { ".webp", "image/webp" },
            { ".ico", "image/x-icon" },
            { ".woff", "font/woff" },
            { ".woff2", "font/woff2" },
            { ".ttf", "font/ttf" },
            { ".map", "application/json; charset=utf-8" },
            { ".txt", "text/plain; charset=utf-8" },
        };

        public static bool IsRunning => _listener != null && _listener.IsListening;

        public static void Start(string distDir, int frontendPort = 3555, int backendPort = 3556)
        {
            if (IsRunning) return;
            _distDir = distDir;
            _backendPort = backendPort;
            _cts = new CancellationTokenSource();
            _listener = new HttpListener();
            // 0.0.0.0：127.0.0.1 与局域网 IP 都能访问，和开发时的 node 服务一致
            _listener.Prefixes.Add($"http://+:{frontendPort}/");
            try
            {
                _listener.Start();
            }
            catch (HttpListenerException)
            {
                // 非管理员身份不能绑 +，退回只监听本机
                _listener = new HttpListener();
                _listener.Prefixes.Add($"http://127.0.0.1:{frontendPort}/");
                _listener.Start();
            }
            Task.Run(() => LoopAsync(_cts.Token));
        }

        public static void Stop()
        {
            try
            {
                _cts?.Cancel();
                _listener?.Stop();
                _listener?.Close();
            }
            catch { }
            _listener = null;
            _cts = null;
        }

        private static async Task LoopAsync(CancellationToken token)
        {
            var listener = _listener;
            while (!token.IsCancellationRequested && listener != null && listener.IsListening)
            {
                HttpListenerContext ctx;
                try
                {
                    ctx = await listener.GetContextAsync().ConfigureAwait(false);
                }
                catch
                {
                    break;
                }
                _ = Task.Run(() => HandleAsync(ctx), token);
            }
        }

        private static async Task HandleAsync(HttpListenerContext ctx)
        {
            try
            {
                var path = ctx.Request.Url?.AbsolutePath ?? "/";
                if (path.StartsWith("/api/", StringComparison.OrdinalIgnoreCase) ||
                    path == "/health" || path.StartsWith("/health/", StringComparison.OrdinalIgnoreCase))
                {
                    await ProxyAsync(ctx).ConfigureAwait(false);
                    return;
                }
                await ServeStaticAsync(ctx, path).ConfigureAwait(false);
            }
            catch
            {
                try { ctx.Response.Abort(); } catch { }
            }
        }

        private static async Task ProxyAsync(HttpListenerContext ctx)
        {
            var req = ctx.Request;
            var target = $"http://127.0.0.1:{_backendPort}{req.RawUrl}";
            using (var msg = new HttpRequestMessage(new HttpMethod(req.HttpMethod), target))
            {
                if (req.HasEntityBody)
                {
                    using (var ms = new MemoryStream())
                    {
                        await req.InputStream.CopyToAsync(ms).ConfigureAwait(false);
                        msg.Content = new ByteArrayContent(ms.ToArray());
                    }
                }
                foreach (string key in req.Headers.AllKeys)
                {
                    if (string.IsNullOrEmpty(key)) continue;
                    if (key.Equals("Host", StringComparison.OrdinalIgnoreCase)) continue;
                    if (key.Equals("Content-Length", StringComparison.OrdinalIgnoreCase)) continue;
                    var value = req.Headers[key];
                    if (msg.Content != null && key.StartsWith("Content-", StringComparison.OrdinalIgnoreCase))
                    {
                        msg.Content.Headers.TryAddWithoutValidation(key, value);
                        continue;
                    }
                    msg.Headers.TryAddWithoutValidation(key, value);
                }

                using (var resp = await Upstream.SendAsync(msg, HttpCompletionOption.ResponseHeadersRead).ConfigureAwait(false))
                {
                    ctx.Response.StatusCode = (int)resp.StatusCode;
                    foreach (var header in resp.Headers)
                    {
                        if (IsHopHeader(header.Key)) continue;
                        try { ctx.Response.Headers[header.Key] = string.Join(",", header.Value); } catch { }
                    }
                    foreach (var header in resp.Content.Headers)
                    {
                        if (IsHopHeader(header.Key)) continue;
                        try { ctx.Response.Headers[header.Key] = string.Join(",", header.Value); } catch { }
                    }
                    // 🔴 Content-Length / chunked 必须二选一显式设置：
                    //    直接把上游的 Content-Length 头塞进 Headers 再写流，
                    //    HttpListener 会抛 87「参数错误」并断开连接。
                    var length = resp.Content.Headers.ContentLength;
                    if (length.HasValue && length.Value >= 0)
                    {
                        ctx.Response.ContentLength64 = length.Value;
                    }
                    else
                    {
                        ctx.Response.SendChunked = true;
                    }
                    using (var body = await resp.Content.ReadAsStreamAsync().ConfigureAwait(false))
                    {
                        await body.CopyToAsync(ctx.Response.OutputStream).ConfigureAwait(false);
                    }
                }
            }
            ctx.Response.Close();
        }

        private static bool IsHopHeader(string name)
        {
            return name.Equals("Transfer-Encoding", StringComparison.OrdinalIgnoreCase)
                || name.Equals("Content-Length", StringComparison.OrdinalIgnoreCase)
                || name.Equals("Connection", StringComparison.OrdinalIgnoreCase)
                || name.Equals("Keep-Alive", StringComparison.OrdinalIgnoreCase);
        }

        private static async Task ServeStaticAsync(HttpListenerContext ctx, string path)
        {
            if (string.IsNullOrEmpty(_distDir) || !Directory.Exists(_distDir))
            {
                await WriteTextAsync(ctx, 503, "前端资源缺失：请先下载后端程序包").ConfigureAwait(false);
                return;
            }
            var relative = Uri.UnescapeDataString(path).TrimStart('/').Replace('/', Path.DirectorySeparatorChar);
            var candidate = Path.GetFullPath(Path.Combine(_distDir, relative));
            if (!candidate.StartsWith(Path.GetFullPath(_distDir), StringComparison.OrdinalIgnoreCase))
            {
                await WriteTextAsync(ctx, 403, "Forbidden").ConfigureAwait(false);
                return;
            }
            if (!File.Exists(candidate) || Directory.Exists(candidate))
            {
                // SPA 回退
                candidate = Path.Combine(_distDir, "index.html");
            }
            if (!File.Exists(candidate))
            {
                await WriteTextAsync(ctx, 404, "Not Found").ConfigureAwait(false);
                return;
            }
            var ext = Path.GetExtension(candidate);
            ctx.Response.StatusCode = 200;
            ctx.Response.ContentType = Mime.TryGetValue(ext, out var mime) ? mime : "application/octet-stream";
            var isHashed = candidate.Replace('\\', '/').Contains("/assets/") || candidate.Contains("-");
            ctx.Response.Headers["Cache-Control"] = isHashed && ext != ".html"
                ? "public, max-age=31536000, immutable"
                : "no-cache";
            var bytes = File.ReadAllBytes(candidate);
            ctx.Response.ContentLength64 = bytes.Length;
            await ctx.Response.OutputStream.WriteAsync(bytes, 0, bytes.Length).ConfigureAwait(false);
            ctx.Response.Close();
        }

        private static async Task WriteTextAsync(HttpListenerContext ctx, int status, string text)
        {
            var bytes = Encoding.UTF8.GetBytes(text);
            ctx.Response.StatusCode = status;
            ctx.Response.ContentType = "text/plain; charset=utf-8";
            ctx.Response.ContentLength64 = bytes.Length;
            await ctx.Response.OutputStream.WriteAsync(bytes, 0, bytes.Length).ConfigureAwait(false);
            ctx.Response.Close();
        }
    }
}
