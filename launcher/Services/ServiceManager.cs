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

        /// <summary>后端是否在运行：按命令行特征匹配本面板的后端进程。</summary>
        public static bool IsRunning(string processName)
        {
            return GetBackendPythonPids().Count > 0;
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

        /// <summary>面板"服务状态"显示项：AmzPilot 只有一个后端服务。</summary>
        public static List<StatusItem> GetStatus()
        {
            bool pythonRunning = IsRunning("python");
            List<StatusItem> list = new List<StatusItem>(1);
            list.Add(new StatusItem("后端", pythonRunning ? "运行中" : "已停止", pythonRunning));
            return list;
        }

        /// <summary>启动后端：先确保运行环境就绪（缺失的便携版 Python / 后端包自动下载）。</summary>
        public static void StartServices(Action<string> log)
        {
            log.Info("正在启动服务...");

            // exe 只构建一次：启动前对一下远端版本，有新版先换后端包（服务未启动，无文件占用）。
            try { UpgradeService.UpdateBackendToLatest(log); }
            catch (Exception ex) { log.Warn("启动前版本检查异常（继续启动）: " + ex.Message); }

            EnvironmentSetup.EnsureEnvironment(log);

            if (IsRunning("python"))
            {
                log.Info("后端已在运行");
                log.Info("所有服务启动完成");
                return;
            }

            string pythonExe = AppConfig.GetPythonExe();
            string entryFile = AppConfig.GetBackendEntry();
            if (pythonExe == null || entryFile == null)
            {
                if (pythonExe == null) log.Error(@"缺少便携版 Python：runtime\python\python.exe");
                if (entryFile == null) log.Error(@"缺少后端程序包：runtime\backend\amzpilot_backend.py");
                log.Error("运行环境未就绪，无法启动（可点「检查更新」重试）");
                return;
            }

            int pythonPid = 0;
            StartProcess(pythonExe, "\"" + entryFile + "\"", AppConfig.CurrentBackendDir,
                AppConfig.BuildEnvPath(), AppSettings.Current.BackendPort, true,
                pid => { pythonPid = pid; RecordBackendPid(pid); });

            log.Info("后端已启动: " + Path.GetFileName(entryFile) + " (PID " + pythonPid + ")，端口 " + AppSettings.Current.BackendPort);
            log.Info("浏览器内核由后端 MP 浏览器栈按需下载与拉起（缓存 " + AppConfig.BROWSER_DIR + "）");
            Thread.Sleep(1000);
            log.Info("所有服务启动完成");
        }

        /// <summary>停止后端：Ctrl+Break 优雅退出，超时后强制结束。useWmi 仅为兼容面板关机调用保留。</summary>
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
                log.Info("所有服务已停止");
                return;
            }

            try
            {
                bool graceful = false;

                // 先走后端自己的关闭接口（AmzPilot 后端提供 POST /api/v1/shutdown）：
                // CreateNoWindow 启动的进程没有控制台，Ctrl+Break 附加不上，HTTP 停止才是优雅路径。
                if (RequestShutdown())
                {
                    graceful = p.WaitForExit(GracefulExitTimeoutMs);
                    if (graceful) log.Info("停止后端: 关闭接口已响应，进程退出完成");
                }

                // 兜底：附加控制台发 Ctrl+Break（进程有控制台时生效），再给一段宽限
                if (!graceful && AttachConsole((uint)p.Id))
                {
                    log.Info("停止后端: 已附加控制台 (PID " + p.Id + ")");
                    SetConsoleCtrlHandler(ConsoleCtrlHandlerProc, true);

                    GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, 0);
                    graceful = p.WaitForExit(GracefulExitTimeoutMs);

                    if (!graceful)
                    {
                        GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, 0);
                        graceful = p.WaitForExit(GracefulExitRetryMs);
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

                if (!graceful)
                {
                    log.Warn("优雅退出超时，强制结束后端");
                    p.Kill();
                    p.WaitForExit(3000);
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
            log.Info("所有服务已停止");
        }

        /// <summary>调用后端关闭接口（POST /api/v1/shutdown）；不可达时返回 false。</summary>
        private static bool RequestShutdown()
        {
            try
            {
                using (var client = new System.Net.Http.HttpClient { Timeout = TimeSpan.FromSeconds(10) })
                {
                    var content = new System.Net.Http.StringContent("{}", Encoding.UTF8, "application/json");
                    var resp = client
                        .PostAsync("http://127.0.0.1:" + AppSettings.Current.BackendPort + "/api/v1/shutdown", content)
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
        /// 启动进程并注入 PATH；port 非空时注入 PORT；injectProxy 时注入代理环境变量；
        /// 同时注入 CLOAKBROWSER_CACHE_DIR，让后端 MP 浏览器栈把内核下载到程序数据目录。
        /// </summary>
        public static void StartProcess(string fileName, string arguments, string workingDir, string envPath,
            int? port = null, bool injectProxy = false, Action<int> onStarted = null)
        {
            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = fileName,
                Arguments = arguments ?? string.Empty,
                WorkingDirectory = workingDir,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            psi.EnvironmentVariables["PATH"] = envPath;
            if (port.HasValue)
            {
                psi.EnvironmentVariables["PORT"] = port.Value.ToString();
                psi.EnvironmentVariables["NGINX_PORT"] = port.Value.ToString();
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            }
            // 后端按 CONFIG_DIR 找配置与数据库（与旧外壳、MP 体系一致），
            // 固定放 exe 同级 data\，升级后端包不会清掉用户数据。
            Directory.CreateDirectory(AppConfig.CONFIG_DIR);
            psi.EnvironmentVariables["CONFIG_DIR"] = AppConfig.CONFIG_DIR;
            psi.EnvironmentVariables["AMZ_FRONTEND_DIST"] = AppConfig.FRONTEND_DIR;
            psi.EnvironmentVariables["PYTHONPATH"] = AppConfig.BACKEND_DIR;
            Directory.CreateDirectory(AppConfig.BROWSER_DIR);
            psi.EnvironmentVariables["CLOAKBROWSER_CACHE_DIR"] = AppConfig.BROWSER_DIR;
            if (injectProxy) InjectProxyEnvironment(psi);

            using (Process p = Process.Start(psi))
            {
                if (p != null && onStarted != null) onStarted(p.Id);
            }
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
