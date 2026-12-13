using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace AmzPilot.Services
{
    /// <summary>
    /// 服务管理：Python 后端（AmzPilot 单端口 3555）的启动、停止、重启与状态检测。
    ///
    /// 实现沿用 Windows-MoviePilot（MoviePilot 启动器）的成熟做法：
    ///   · 状态以「按命令行特征查询后端进程」为准，进程真的在才显示运行中（不靠 HTTP 探活猜）；
    ///   · 停止用 AttachConsole + GenerateConsoleCtrlEvent(CTRL_BREAK) 触发后端优雅退出，
    ///     两轮宽限超时后才强制结束，不按进程名误杀系统其它 python；
    ///   · 启动注入 PATH / PORT / PYTHONUTF8 / 代理 / CLOAKBROWSER_CACHE_DIR。
    /// 耗时操作由调用方（UI 层）放后台线程执行。
    /// </summary>
    public static class ServiceManager
    {
        private const uint CTRL_BREAK_EVENT = 1;

        private static int GracefulExitTimeoutMs
        {
            get { return Math.Max(5, AppSettings.Current.ShutdownTimeoutSec) * 1000; }
        }

        private const int GracefulExitRetryMs = 5000;

        /// <summary>
        /// 等所有候选后端进程退出。amzpilot_backend.py 可能带一个子进程（uvicorn 托管），
        /// 只等 PID 最小的那个会漏掉子进程，主进程退出后仍被判成「未退出」而强杀。
        /// </summary>
        private static bool WaitAllExited(List<int> pids, int timeoutMs)
        {
            System.Diagnostics.Stopwatch watch = System.Diagnostics.Stopwatch.StartNew();
            while (watch.ElapsedMilliseconds < timeoutMs)
            {
                bool alive = false;
                foreach (int pid in pids)
                {
                    if (IsPythonProcessAlive(pid)) { alive = true; break; }
                }
                if (!alive) return true;
                Thread.Sleep(250);
            }
            return false;
        }

        /// <summary>强制结束全部候选后端进程，避免留下孤儿进程让下次停止又变成多进程。</summary>
        private static void KillAll(List<int> pids)
        {
            foreach (int pid in pids)
            {
                try
                {
                    using (Process q = Process.GetProcessById(pid))
                    {
                        q.Kill();
                        q.WaitForExit(3000);
                    }
                }
                catch (Exception)
                {
                    // 已退出或权限不足：下一个候选继续
                }
            }
        }

        private static int launchedBackendPid;
        private static readonly object BackendPidLock = new object();

        private delegate bool ConsoleCtrlHandlerDelegate(uint dwCtrlType);

        private static readonly ConsoleCtrlHandlerDelegate ConsoleCtrlHandlerProc = OnConsoleCtrl;

        private static bool OnConsoleCtrl(uint dwCtrlType)
        {
            return true;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AttachConsole(uint dwProcessId);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool FreeConsole();

        [DllImport("kernel32.dll")]
        private static extern bool SetConsoleCtrlHandler(ConsoleCtrlHandlerDelegate handler, bool add);

        [DllImport("kernel32.dll")]
        private static extern bool GenerateConsoleCtrlEvent(uint dwCtrlEvent, uint dwProcessGroupId);

        /// <summary>服务是否在运行：nginx 读 PID 文件，python 按命令行特征匹配。</summary>
        public static bool IsRunning(string processName)
        {
            if ("nginx".Equals(processName, StringComparison.OrdinalIgnoreCase))
            {
                int pid = ReadNginxPid();
                return pid > 0;
            }
            return GetBackendPythonPids().Count > 0;
        }

        /// <summary>读 nginx PID 文件（runtime\nginx\logs\nginx.pid），并确认该进程真的是 nginx。</summary>
        private static int ReadNginxPid()
        {
            try
            {
                string pidFile = AppConfig.NGINX_PID_FILE;
                if (!File.Exists(pidFile)) return 0;
                string text = File.ReadAllText(pidFile).Trim();
                int pid;
                if (!int.TryParse(text, out pid) || pid <= 0) return 0;
                using (Process p = Process.GetProcessById(pid))
                {
                    return "nginx".Equals(p.ProcessName, StringComparison.OrdinalIgnoreCase) ? pid : 0;
                }
            }
            catch { return 0; }
        }

        /// <summary>
        /// 查询后端进程 PID：可执行文件位于本程序 runtime 目录下，且命令行入口为
        /// amzpilot_backend.py。用 PowerShell 子进程查询，结果经临时文件中转（不占管道）。
        /// </summary>
        private static List<int> GetBackendPythonPids()
        {
            List<int> pids = new List<int>();
            string tmpFile = Path.Combine(Path.GetTempPath(),
                "amz_pids_" + Process.GetCurrentProcess().Id + "_" + Guid.NewGuid().ToString("N") + ".txt");
            try
            {
                string binMatch = AppConfig.BIN_DIR.Replace("\\", "\\\\");
                string script = "$ProgressPreference = 'SilentlyContinue'" + Environment.NewLine +
                    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { ($_.CommandLine -match '" + binMatch + "') -and $_.CommandLine -match 'amzpilot_backend\\.py' } | ForEach-Object { $_.ProcessId } | Out-File -FilePath '" + tmpFile + "' -Encoding ascii";
                string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(script));
                string psExe = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),
                    "WindowsPowerShell", "v1.0", "powershell.exe");
                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = psExe,
                    Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + encoded,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                using (Process p = new Process())
                {
                    p.StartInfo = psi;
                    p.Start();
                    if (!p.WaitForExit(8000))
                    {
                        try { p.Kill(); p.WaitForExit(); } catch { }
                    }
                }
                if (File.Exists(tmpFile))
                {
                    foreach (string line in File.ReadAllText(tmpFile).Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
                    {
                        int pid;
                        if (int.TryParse(line.Trim(), out pid) && pid > 0) pids.Add(pid);
                    }
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine("查询后端进程失败: " + ex.Message);
            }
            finally
            {
                try { if (File.Exists(tmpFile)) File.Delete(tmpFile); } catch { }
            }
            return pids;
        }

        private static void RecordBackendPid(int pid)
        {
            lock (BackendPidLock) { launchedBackendPid = pid; }
        }

        private static int GetRecordedBackendPid()
        {
            lock (BackendPidLock) { return launchedBackendPid; }
        }

        private static bool IsPythonProcessAlive(int pid)
        {
            try
            {
                using (Process p = Process.GetProcessById(pid))
                {
                    return "python".Equals(p.ProcessName, StringComparison.OrdinalIgnoreCase);
                }
            }
            catch { return false; }
        }

        /// <summary>面板"服务状态"显示项：与 MP 一致，Nginx（前端）+ Python（后端）。</summary>
        public static List<StatusItem> GetStatus()
        {
            bool nginxRunning = IsRunning("nginx");
            bool pythonRunning = IsRunning("python");
            List<StatusItem> list = new List<StatusItem>(2);
            list.Add(new StatusItem("Nginx", nginxRunning ? "运行中" : "已停止", nginxRunning));
            list.Add(new StatusItem("Python", (pythonRunning ? "运行中" : "已停止") + "（" + AppSettings.Current.BackendPort + "）", pythonRunning));
            return list;
        }

        /// <summary>
        /// 启动服务（MP 架构顺序）：先 nginx 托管前端，再起 Python 后端接 /api。
        /// 启动前确保运行环境就绪（便携版 Python / Nginx / 后端包按需下载）。
        /// </summary>
        public static void StartServices(Action<string> log)
        {
            log.Info("正在启动服务...");

            // exe 只构建一次：启动前对一下远端版本，有新版先换后端包（服务未启动，无文件占用）。
            try { UpgradeService.UpdateBackendToLatest(log); }
            catch (Exception ex) { log.Warn("启动前版本检查异常（继续启动）: " + ex.Message); }

            EnvironmentSetup.EnsureEnvironment(log);

            // 1) nginx：前端静态 + /api 反代
            if (!IsRunning("nginx"))
            {
                string nginxExe = Path.Combine(AppConfig.NGINX_DIR, "nginx.exe");
                string nginxConf = Path.Combine(AppConfig.NGINX_CONFIG_DIR, "nginx.conf");
                if (!File.Exists(nginxExe))
                {
                    log.Error(@"缺少 Nginx：runtime\nginx\nginx.exe（可点「检查更新」重试下载）");
                }
                else if (!File.Exists(nginxConf))
                {
                    log.Error("缺少 nginx 配置：" + nginxConf);
                }
                else
                {
                    StartProcess(nginxExe, "-c \"" + nginxConf + "\"", AppConfig.NGINX_DIR, AppConfig.BuildEnvPath());
                    Thread.Sleep(800);
                    log.Info("Nginx 已启动（PID " + ReadNginxPid() + "），站点端口 " + AppSettings.Current.NginxPort);
                }
            }
            else
            {
                log.Info("Nginx 已在运行（PID " + ReadNginxPid() + "）");
            }

            // 2) Python 后端：只提供 API，端口与 nginx upstream 对齐
            if (IsRunning("python"))
            {
                log.Info("Python 后端已在运行");
                log.Info("所有服务启动完成");
                return;
            }

            // 后端必须从 venv 启动（依赖只装在 runtime\venv，便携解释器保持干净）
            string pythonExe = AppConfig.GetVenvPython();
            string entryFile = AppConfig.GetBackendEntry();
            if (pythonExe == null || entryFile == null)
            {
                if (pythonExe == null) log.Error(@"缺少虚拟环境解释器：runtime\venv\Scripts\python.exe（可点「检查更新」重建）");
                if (entryFile == null) log.Error(@"缺少后端程序包：runtime\backend\amzpilot_backend.py");
                log.Error("运行环境未就绪，无法启动（可点「检查更新」重试）");
                return;
            }

            int pythonPid = 0;
            StartProcess(pythonExe, "\"" + entryFile + "\"", AppConfig.CurrentBackendDir,
                AppConfig.BuildEnvPath(), AppSettings.Current.BackendPort, true,
                pid => { pythonPid = pid; RecordBackendPid(pid); }, true);

            log.Info("Python 后端已启动: " + Path.GetFileName(entryFile) + " (PID " + pythonPid + ")，端口 " + AppSettings.Current.BackendPort);
            log.Info("浏览器内核由后端 MP 浏览器栈按需下载与拉起（缓存 " + AppConfig.BROWSER_DIR + "）");
            // 启动后复查：后端缺模块 / 配置错误会秒退，这里必须报出来，
            // 不能让日志停在"所有服务启动完成"而状态区一直是"已停止"。
            bool alive = pythonPid > 0;
            for (int i = 0; i < 6 && alive; i++)
            {
                Thread.Sleep(700);
                if (!IsPythonProcessAlive(pythonPid)) alive = false;
            }
            if (pythonPid > 0 && !alive)
            {
                log.Error("Python 后端启动后立即退出（PID " + pythonPid + "）");
                // 把后端自己的报错贴出来：新机器上缺依赖 / 缺运行库都在这里现形
                string[] tail = TailBackendLog(15);
                if (tail.Length == 0)
                {
                    log.Error(@"后端没有输出日志，请检查 runtime\backend 是否完整，或点「检查更新」重新拉取");
                }
                else
                {
                    log.Error(@"后端最后的输出（完整日志：logs\backend.log）：");
                    foreach (string line in tail) log.Error("  " + line);
                }
                log.Error("站点端口 " + AppSettings.Current.NginxPort + " 会因 upstream 不可用返回 502");
                return;
            }
            log.Info("所有服务启动完成");
        }

        /// <summary>停止服务（与 MP 一致）：先停 Python 后端，再停 nginx。useWmi 仅为兼容面板关机调用保留。</summary>
        public static void StopServices(Action<string> log, bool useWmi = false)
        {
            log.Info("正在停止服务...");

            List<int> pids = GetBackendPythonPids();
            int recorded = GetRecordedBackendPid();
            if (pids.Count == 0 && recorded > 0 && IsPythonProcessAlive(recorded))
            {
                pids.Add(recorded);
            }
            if (pids.Count == 0)
            {
                log.Info("未查询到后端进程");
                StopNginx(log);
                log.Info("所有服务已停止");
                return;
            }
            log.Info("停止后端: 候选进程 " + pids.Count + " 个 (PID " + string.Join(",", pids) + ")");

            Process p;
            try
            {
                p = Process.GetProcessById(pids.Min());
            }
            catch (Exception)
            {
                StopNginx(log);
                log.Info("所有服务已停止");
                return;
            }

            try
            {
                bool graceful = false;

                // 先走后端自己的关闭接口（AmzPilot 后端提供 POST /api/v1/shutdown）：
                // CreateNoWindow 启动的进程没有控制台，Ctrl+Break 附加不上，HTTP 停止才是优雅路径。
                string shutdownError = RequestShutdownStatus();
                if (shutdownError == null)
                {
                    graceful = WaitAllExited(pids, GracefulExitTimeoutMs);
                    if (graceful) log.Info("停止后端: 关闭接口已响应，进程退出完成");
                    else log.Warn("停止后端: 关闭接口已响应，但 " + GracefulExitTimeoutMs / 1000 + " 秒内未退出，转 Ctrl+Break");
                }
                else
                {
                    log.Warn("停止后端: 关闭接口未响应（" + shutdownError + "），转 Ctrl+Break");
                }

                // 兜底：附加控制台发 Ctrl+Break（进程有控制台时生效），再给一段宽限
                if (!graceful)
                {
                    if (AttachConsole((uint)p.Id))
                    {
                        log.Info("停止后端: 已附加控制台 (PID " + p.Id + ")");
                        SetConsoleCtrlHandler(ConsoleCtrlHandlerProc, true);

                        GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, 0);
                        graceful = WaitAllExited(pids, GracefulExitTimeoutMs);

                        if (!graceful)
                        {
                            GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, 0);
                            graceful = WaitAllExited(pids, GracefulExitRetryMs);
                        }

                        FreeConsole();
                        Thread.Sleep(500);
                        SetConsoleCtrlHandler(ConsoleCtrlHandlerProc, false);
                        if (graceful) log.Info("停止后端: Ctrl+Break 后优雅退出完成");
                        else log.Warn("停止后端: 两次信号后仍未退出，转强制结束");
                    }
                    else
                    {
                        log.Warn("停止后端: 附加控制台失败 (错误码 " + Marshal.GetLastWin32Error() + ")，转强制结束");
                    }
                }

                if (!graceful)
                {
                    log.Warn("优雅退出超时，强制结束后端");
                    KillAll(pids);
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine("停止后端失败: " + ex.Message);
                try { p.Kill(); } catch { }
            }
            finally
            {
                p.Dispose();
            }

            lock (BackendPidLock) { launchedBackendPid = 0; }

            // 后端停了再停 nginx（前端静态先下线没有意义，反向顺序更稳）
            StopNginx(log);
            log.Info("所有服务已停止");
        }

        /// <summary>
        /// 停止 nginx：优先官方 -s quit 优雅退出；超时或 pid 残留时按 PID 强制结束。
        /// （nginx 无数据库与状态需落盘，Kill 无副作用；Windows 下 -s quit 有时报 0xc0000142）
        /// </summary>
        private static void StopNginx(Action<string> log)
        {
            int pid = ReadNginxPid();
            string nginxExe = Path.Combine(AppConfig.NGINX_DIR, "nginx.exe");
            string nginxConf = Path.Combine(AppConfig.NGINX_CONFIG_DIR, "nginx.conf");

            if (pid <= 0 && !File.Exists(nginxExe))
            {
                return; // 既没有运行实例，也没装 nginx
            }

            if (pid > 0 && File.Exists(nginxExe) && File.Exists(nginxConf))
            {
                try
                {
                    ProcessStartInfo psi = new ProcessStartInfo
                    {
                        FileName = nginxExe,
                        Arguments = "-c \"" + nginxConf + "\" -s quit",
                        WorkingDirectory = AppConfig.NGINX_DIR,
                        UseShellExecute = false,
                        CreateNoWindow = true
                    };
                    psi.EnvironmentVariables["PATH"] = AppConfig.BuildEnvPath();
                    using (Process q = Process.Start(psi))
                    {
                        if (q != null) q.WaitForExit(5000);
                    }
                    for (int i = 0; i < 10; i++)
                    {
                        if (ReadNginxPid() <= 0) break;
                        Thread.Sleep(300);
                    }
                    log.Info("Nginx 已退出（-s quit）");
                }
                catch (Exception ex)
                {
                    Debug.WriteLine("nginx -s quit 失败: " + ex.Message);
                }
            }

            if (pid > 0 && ReadNginxPid() > 0)
            {
                try
                {
                    using (Process p = Process.GetProcessById(pid))
                    {
                        log.Warn("Nginx 未响应 quit，强制结束 (PID " + pid + ")");
                        p.Kill();
                        p.WaitForExit(3000);
                    }
                }
                catch { }
            }

            try { if (File.Exists(AppConfig.NGINX_PID_FILE)) File.Delete(AppConfig.NGINX_PID_FILE); } catch { }
        }

        /// <summary>调用后端关闭接口（POST /api/v1/shutdown）；不可达时返回 false。</summary>
        /// <summary>
        /// 调后端自己的关闭接口（POST /api/v1/shutdown），成功返回 null，失败返回原因。
        /// 后端收到后按 MP 的 request_shutdown 发布协作停止标志，Uvicorn 正常关闭
        /// （插件、消息队列、数据库、浏览器全部有序收尾），这是首选优雅路径。
        /// </summary>
        private static string RequestShutdownStatus()
        {
            try
            {
                using (var client = new System.Net.Http.HttpClient { Timeout = TimeSpan.FromSeconds(10) })
                {
                    var content = new System.Net.Http.StringContent("{}", Encoding.UTF8, "application/json");
                    var resp = client
                        .PostAsync("http://127.0.0.1:" + AppSettings.Current.BackendPort + "/api/v1/shutdown", content)
                        .GetAwaiter().GetResult();
                    if (resp.IsSuccessStatusCode) return null;
                    return "HTTP " + (int)resp.StatusCode;
                }
            }
            catch (Exception ex)
            {
                return ex.GetBaseException().Message;
            }
        }

        /// <summary>
        /// 启动进程并注入 PATH；port 非空时注入 PORT；injectProxy 时注入代理环境变量；
        /// 同时注入 CLOAKBROWSER_CACHE_DIR，让后端 MP 浏览器栈把内核下载到程序数据目录。
        /// </summary>
        public static void StartProcess(string fileName, string arguments, string workingDir, string envPath,
            int? port = null, bool injectProxy = false, Action<int> onStarted = null, bool captureOutput = false)
        {
            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = fileName,
                Arguments = arguments ?? string.Empty,
                WorkingDirectory = workingDir,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            if (captureOutput)
            {
                // 新机器上后端常常"起来了又秒退"，没有控制台就什么都看不到。
                // 把 stdout/stderr 收下来落盘 logs\backend.log，缺模块之类一眼可见。
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;
            }
            psi.EnvironmentVariables["PATH"] = envPath;
            if (port.HasValue)
            {
                // MP 前后端分离：后端只监听 API 端口，前端由 nginx 在站点端口托管并反代 /api
                psi.EnvironmentVariables["PORT"] = port.Value.ToString();
                psi.EnvironmentVariables["NGINX_PORT"] = AppSettings.Current.NginxPort.ToString();
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                // 重定向后 Python 默认块缓冲，不关会丢掉崩溃前最后的 traceback
                psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            }
            // 后端按 CONFIG_DIR 找配置与数据库（与旧外壳、MP 体系一致），
            // 固定放 exe 同级 data\，升级后端包不会清掉用户数据。
            Directory.CreateDirectory(AppConfig.CONFIG_DIR);
            psi.EnvironmentVariables["CONFIG_DIR"] = AppConfig.CONFIG_DIR;
            // 前端交给 nginx：后端不再自己托管 dist（恢复 MP 的前后端分离形态）
            psi.EnvironmentVariables["AMZ_SERVE_FRONTEND"] = "0";
            psi.EnvironmentVariables["PYTHONPATH"] = AppConfig.BACKEND_DIR;
            Directory.CreateDirectory(AppConfig.BROWSER_DIR);
            psi.EnvironmentVariables["CLOAKBROWSER_CACHE_DIR"] = AppConfig.BROWSER_DIR;
            if (injectProxy) InjectProxyEnvironment(psi);

            Process p = Process.Start(psi);
            if (p == null) return;
            if (onStarted != null) onStarted(p.Id);
            if (captureOutput)
            {
                string file = Path.Combine(AppConfig.LOGS_DIR, "backend.log");
                PumpStream(p.StandardOutput, file);
                PumpStream(p.StandardError, file);
            }
        }

        /// <summary>后台线程逐行抽取子进程输出写入日志文件（面板常驻期间一直有效）。</summary>
        private static void PumpStream(StreamReader reader, string file)
        {
            Thread t = new Thread(() =>
            {
                try
                {
                    string line;
                    while ((line = reader.ReadLine()) != null)
                    {
                        AppendBackendLog(file, line);
                    }
                }
                catch { }
            });
            t.IsBackground = true;
            t.Start();
        }

        private static readonly object BackendLogLock = new object();

        private static void AppendBackendLog(string file, string line)
        {
            try
            {
                lock (BackendLogLock)
                {
                    Directory.CreateDirectory(AppConfig.LOGS_DIR);
                    FileInfo fi = new FileInfo(file);
                    if (fi.Exists && fi.Length > 5 * 1024 * 1024)
                    {
                        string old = file + ".1";
                        try { if (File.Exists(old)) File.Delete(old); } catch { }
                        try { File.Move(file, old); } catch { }
                    }
                    File.AppendAllText(file,
                        "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] " + line + Environment.NewLine,
                        Encoding.UTF8);
                }
            }
            catch { }
        }

        /// <summary>读取后端日志末尾若干行（启动失败时贴进面板日志）。</summary>
        private static string[] TailBackendLog(int lines)
        {
            try
            {
                string file = Path.Combine(AppConfig.LOGS_DIR, "backend.log");
                if (!File.Exists(file)) return new string[0];
                string[] all = File.ReadAllLines(file, Encoding.UTF8);
                int start = Math.Max(0, all.Length - lines);
                string[] tail = new string[all.Length - start];
                Array.Copy(all, start, tail, 0, tail.Length);
                return tail;
            }
            catch { return new string[0]; }
        }

        private static void InjectProxyEnvironment(ProcessStartInfo psi)
        {
            string proxyUrl = EnvironmentSetup.BuildProxyUrl();
            if (proxyUrl == null) return;

            const string noProxy = "localhost,127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16";
            psi.EnvironmentVariables["HTTP_PROXY"] = proxyUrl;
            psi.EnvironmentVariables["HTTPS_PROXY"] = proxyUrl;
            psi.EnvironmentVariables["http_proxy"] = proxyUrl;
            psi.EnvironmentVariables["https_proxy"] = proxyUrl;
            psi.EnvironmentVariables["ALL_PROXY"] = proxyUrl;
            psi.EnvironmentVariables["all_proxy"] = proxyUrl;
            psi.EnvironmentVariables["NO_PROXY"] = noProxy;
            psi.EnvironmentVariables["no_proxy"] = noProxy;
        }
    }
}
