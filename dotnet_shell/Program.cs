using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace AmzPilot
{
    /// <summary>
    /// AmzPilot 选品库 —— 服务管理控制台。
    ///
    /// 职责边界：面板【不持有】业务逻辑，只做四件事：
    ///   1. 准备运行环境（首次运行下载便携版 Python + 后端包 + 浏览器内核）
    ///   2. 启停后端服务（独立进程，无命令行窗口）
    ///   3. 展示服务状态与实时日志
    ///   4. 配置代理 / 检查版本
    ///
    /// 业务逻辑全部在运行时下载的后端程序包里（Python + FastAPI），
    /// 因此本 exe 只有几百 KB，升级也只需替换后端包。
    /// </summary>
    internal static class Program
    {
        /// <summary>面板单实例互斥锁（避免重复启动多个面板）。</summary>
        private static Mutex instanceMutex;

        [STAThread]
        static void Main(string[] args)
        {
            // 命令行模式：-c start|stop|update，不显示窗口
            if (args != null && args.Length > 0)
            {
                HandleCommandLine(args);
                return;
            }

            // 单实例检查：已运行则提示并退出
            bool createdNew;
            instanceMutex = new Mutex(true, @"Local\AmzPilot-Panel", out createdNew);
            if (!createdNew)
            {
                MessageBox.Show(
                    "AmzPilot 选品库控制台已在运行，请勿重复启动。",
                    "提示", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            // 未处理异常写文件：WinExe 没有控制台，崩了就只剩“窗口闪一下”，
            // 之前排查“关窗直接退出”就是靠这个日志。
            AppDomain.CurrentDomain.UnhandledException += (s, e) =>
                Program.TrayLog("[崩溃] " + e.ExceptionObject);
            Application.ThreadException += (s, e) =>
                Program.TrayLog("[UI异常] " + e.Exception);

            var form = new MainForm();
            Application.Run(form);
        }

        /// <summary>命令行模式。</summary>
        private static void HandleCommandLine(string[] args)
        {
            string cmd = args.Length > 1 ? args[1].ToLowerInvariant() : "";
            switch (cmd)
            {
                case "start":
                case "serve":
                case "stop":
                case "update":
                    RunCommand(cmd);
                    break;
                default:
                    CliLog("用法: AmzPilot.exe -c start|serve|stop|update");
                    break;
            }
        }

        private static void RunCommand(string cmd)
        {
            try
            {
                switch (cmd)
                {
                    case "serve":
                    case "start":
                        {
                            foreach (var s in Runtime.PrepareEnvironment()) CliLog(s);
                            var py = Runtime.FindPython();
                            var entry = Runtime.FindBackendEntry();
                            if (py != null && entry != null)
                            {
                                Runtime.StartBackend(py, entry);
                                CliLog("后端进程已拉起：" + py);
                                // 浏览器内核由后端 MP 浏览器栈（CloakBrowser）按需下载与拉起，
                                // 外壳不再自开 CDP 端口。
                                CliLog("服务地址：" + Runtime.SiteUrl);
                                // serve：前台常驻（脚本/无界面场景），Ctrl+C 退出；
                                // start：只负责拉起，退出后由面板继续托管前端服务。
                                if (cmd == "serve")
                                {
                                    CliLog("前台常驻中（logs\\cli.log），Ctrl+C 退出");
                                    try { Console.CancelKeyPress += (s, e) => { e.Cancel = true; }; } catch { }
                                    System.Threading.Thread.Sleep(System.Threading.Timeout.Infinite);
                                }
                            }
                            else
                            {
                                if (py == null) CliLog(@"缺少便携版 Python：runtime\python\python.exe");
                                if (entry == null) CliLog(@"缺少后端程序包：runtime\backend\amzpilot_backend.py");
                                CliLog("运行环境未就绪");
                            }
                            break;
                        }
                    case "stop":
                        Runtime.StopBackend();
                        CliLog("服务已停止");
                        break;
                    case "update":
                        foreach (var s in Runtime.PrepareEnvironment(force: true)) CliLog(s);
                        break;
                }
            }
            catch (Exception ex)
            {
                CliLog("执行失败: " + ex.Message);
            }
        }

        /// <summary>托盘/崩溃日志写 logs\panel.log：WinExe 无控制台，出问题只能看文件。</summary>
        public static void TrayLog(string message)
        {
            try
            {
                Console.WriteLine(message);
                Directory.CreateDirectory(Runtime.LogDir);
                File.AppendAllText(
                    Path.Combine(Runtime.LogDir, "panel.log"),
                    $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {message}{Environment.NewLine}",
                    Encoding.UTF8);
            }
            catch { }
        }
        /// <summary>命令行模式的日志：exe 是 WinExe，没有控制台可看，统一写 logs\cli.log。</summary>
        private static void CliLog(string message)
        {
            try
            {
                Console.WriteLine(message);
                Directory.CreateDirectory(Runtime.LogDir);
                File.AppendAllText(
                    Path.Combine(Runtime.LogDir, "cli.log"),
                    $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {message}{Environment.NewLine}",
                    Encoding.UTF8);
            }
            catch { }
        }
    }

    /// <summary>主窗口：服务状态 + 实时日志 + 操作按钮。</summary>
    internal class MainForm : Form
    {
        private readonly Label _statusDot = new Label();
        private readonly Label _statusText = new Label();
        private readonly Label _statusDetail = new Label();
        private readonly TextBox _logBox = new TextBox();
        private readonly Button _btnStart = new Button();
        private readonly Button _btnStop = new Button();
        private readonly Button _btnRestart = new Button();
        private readonly Button _btnSite = new Button();
        private readonly Button _btnConfig = new Button();
        private readonly Button _btnVersion = new Button();
        private readonly Button _btnClose = new Button();
        private readonly System.Windows.Forms.Timer _timer = new System.Windows.Forms.Timer();

        private bool _preparing;

        public MainForm()
        {
            Text = "AmzPilot 选品库 服务管理控制台";
            Width = 700;
            Height = 500;
            MinimumSize = new Size(640, 440);
            StartPosition = FormStartPosition.CenterScreen;
            Font = new Font("Microsoft YaHei UI", 9F);

            BuildUi();

            // 🔴 关键：句柄必须由 UI 线程创建。
            //    后台线程的 BeginInvoke 依赖句柄归属本线程才能正确封送；
            //    句柄若在后台线程创建，窗口消息无人处理 —— 表现为界面卡死、日志不显示。
            if (!IsHandleCreated)
            {
                CreateHandle();
                CreateControl();
            }

            // 间隔不低于 3 秒：太短会加剧网络与 UI 压力
            _timer.Interval = Math.Max(3000, 3000);
            // 🔴 关键：刷新必须是【异步】的。
            //    早期版本在 UI 线程上同步等 HTTP（GetAwaiter().GetResult()），
            //    网络一慢（Win10 上 TLS 握手 / 后端未启动时等满 3 秒超时）
            //    整个界面就卡住无法操作 —— 表现为「exe 卡死」。
            _timer.Tick += async (s, e) => await RefreshStatusAsync();
            _timer.Start();
            Shown += async (s, e) => await RefreshStatusAsync();
            // 关闭窗口缩到右下角托盘（Windows 版 MP 启动器同样的交互），
            // 只有托盘菜单「退出」才真正结束进程。
            SetupTray();
        }

        private NotifyIcon _tray;
        private bool _exiting;

        private void SetupTray()
        {
            Icon appIcon;
            try { appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
            catch { appIcon = SystemIcons.Application; }

            var menu = new ContextMenuStrip();
            menu.Items.Add("打开面板", null, (s, e) => RestoreFromTray());
            menu.Items.Add("打开站点", null, (s, e) => OpenSite());
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("启动服务", null, (s, e) => { RestoreFromTray(); StartService(); });
            menu.Items.Add("停止服务", null, (s, e) => StopService());
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("退出", null, (s, e) => ExitApplication());

            _tray = new NotifyIcon
            {
                Icon = appIcon,
                Text = "AmzPilot 选品库 服务管理控制台",
                Visible = true,
                ContextMenuStrip = menu,
            };
            _tray.DoubleClick += (s, e) => RestoreFromTray();
            _tray.BalloonTipTitle = "AmzPilot";
            _tray.BalloonTipText = "面板已缩到托盘，服务仍在后台运行。双击图标可重新打开。";
            Icon = appIcon;
        }

        private void RestoreFromTray()
        {
            ShowInTaskbar = true;
            Show();
            WindowState = FormWindowState.Normal;
            Activate();
        }

        private void ExitApplication()
        {
            _exiting = true;
            try { _timer.Stop(); } catch { }
            try { Runtime.StopBackend(); } catch { }
            if (_tray != null)
            {
                _tray.Visible = false;
                _tray.Dispose();
                _tray = null;
            }
            Close();
            Application.Exit();
        }

        private void BuildUi()
        {
            var root = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 4,
                Padding = new Padding(10, 8, 10, 8),
            };
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            Controls.Add(root);

            // ---- 标题 ----
            var title = new Label
            {
                Text = "AmzPilot 选品库 服务管理控制台",
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleCenter,
                Font = new Font("Microsoft YaHei UI", 13F, FontStyle.Bold),
                Height = 30,
            };
            root.Controls.Add(title, 0, 0);

            // ---- 服务状态 ----
            var statusGroup = new GroupBox
            {
                Text = "服务状态",
                Dock = DockStyle.Fill,
                AutoSize = true,
                Padding = new Padding(10, 6, 10, 6),
            };
            var statusRow = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                AutoSize = true,
                WrapContents = false,
            };
            _statusDot.Text = "●";
            _statusDot.Font = new Font("Microsoft YaHei UI", 12F);
            _statusDot.ForeColor = Color.Gray;
            _statusDot.AutoSize = true;
            _statusText.Text = "检查中…";
            _statusText.Font = new Font("Microsoft YaHei UI", 9.5F, FontStyle.Bold);
            _statusText.ForeColor = Color.DimGray;
            _statusText.AutoSize = true;
            _statusText.Margin = new Padding(0, 6, 0, 0);
            _statusDetail.Text = "";
            _statusDetail.ForeColor = Color.Gray;
            _statusDetail.AutoSize = true;
            _statusDetail.Margin = new Padding(24, 6, 0, 0);
            statusRow.Controls.Add(_statusDot);
            statusRow.Controls.Add(_statusText);
            statusRow.Controls.Add(_statusDetail);
            statusGroup.Controls.Add(statusRow);
            root.Controls.Add(statusGroup, 0, 1);

            // ---- 运行日志 ----
            var logGroup = new GroupBox { Text = "运行日志", Dock = DockStyle.Fill, Padding = new Padding(8) };
            _logBox.Multiline = true;
            _logBox.ReadOnly = true;
            _logBox.ScrollBars = ScrollBars.Both;
            _logBox.WordWrap = false;
            _logBox.Dock = DockStyle.Fill;
            _logBox.Font = new Font("Consolas", 9F);
            _logBox.BackColor = Color.FromArgb(30, 34, 41);
            _logBox.ForeColor = Color.FromArgb(212, 220, 228);
            logGroup.Controls.Add(_logBox);
            root.Controls.Add(logGroup, 0, 2);

            // ---- 底部按钮 ----
            var btnRow = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                AutoSize = true,
                FlowDirection = FlowDirection.LeftToRight,
            };
            btnRow.Controls.AddRange(new Control[]
            {
                MakeButton(_btnStart, "启动服务"),
                MakeButton(_btnStop, "停止服务"),
                MakeButton(_btnRestart, "重启服务"),
                MakeButton(_btnSite, "打开站点"),
                MakeButton(_btnConfig, "配置"),
                MakeButton(_btnVersion, "检查更新"),
                MakeButton(_btnClose, "关闭"),
            });
            root.Controls.Add(btnRow, 0, 3);

            _btnStart.Click += (s, e) => StartService();
            _btnStop.Click += (s, e) => StopService();
            _btnRestart.Click += (s, e) => { StopService(); System.Threading.Thread.Sleep(2500); StartService(); };
            _btnSite.Click += (s, e) => OpenSite();
            _btnConfig.Click += (s, e) => ShowConfig();
            _btnVersion.Click += (s, e) => CheckVersion();
            _btnClose.Click += (s, e) => Close();
        }

        private static Button MakeButton(Button btn, string text)
        {
            btn.Text = text;
            btn.AutoSize = true;
            btn.Height = 30;
            btn.MinimumSize = new Size(88, 30);
            btn.Margin = new Padding(0, 0, 8, 0);
            btn.FlatStyle = FlatStyle.Standard;
            return btn;
        }

        // ---------------- 状态刷新 ----------------

        private async Task RefreshStatusAsync()
        {
            var (running, error, detail) = await Runtime.QueryStatusAsync();
            _statusDot.ForeColor = running
                ? Color.FromArgb(63, 185, 80)
                : (error != null ? Color.FromArgb(248, 81, 73) : Color.Gray);
            _statusText.Text = running ? "运行中" : "已停止";
            _statusText.ForeColor = running ? Color.FromArgb(63, 185, 80) : Color.DimGray;
            _statusDetail.Text = detail ?? "";
            _btnStart.Enabled = !running && !_preparing;
            _btnStop.Enabled = running;
            if (error != null) AppendLog("[异常] " + error);
            PullLog();
        }

        private long _logOffset = -1;

        private void PullLog()
        {
            try
            {
                var logFile = Path.Combine(Runtime.LogDir, "amzpilot.log");
                if (!File.Exists(logFile)) return;

                var info = new FileInfo(logFile);
                // 🔴 增量读取：只读新追加的部分。
                //    全量重读在日志变大时会卡住 UI（Win10 上尤其明显）。
                long offset = _logOffset < 0 ? Math.Max(0, info.Length - 65536) : _logOffset;
                if (info.Length < offset)
                {
                    offset = 0;   // 日志被截断（服务重启），从头读
                }

                using (var fs = new FileStream(
                    logFile, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    fs.Seek(offset, SeekOrigin.Begin);
                    using (var reader = new StreamReader(fs, Encoding.UTF8))
                    {
                        string chunk = reader.ReadToEnd();
                        _logOffset = fs.Position;

                        var lines = chunk
                            .Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)
                            .Where(l => !l.Contains("httpx:") && !l.Contains("HTTP Request:"))
                            .ToArray();
                        if (lines.Length == 0) return;

                        foreach (var line in lines)
                        {
                            _logBox.AppendText(line + Environment.NewLine);
                        }
                        // 限制总行数，超了就裁掉前面的
                        if (_logBox.Lines.Length > 500)
                        {
                            _logBox.Lines = _logBox.Lines
                                .Skip(_logBox.Lines.Length - 300).ToArray();
                        }
                        _logBox.SelectionStart = _logBox.TextLength;
                        _logBox.ScrollToCaret();
                    }
                }
            }
            catch { }
        }

        // 🔴 日志批量缓冲（照搬成熟实现的做法）：
        //    逐行 BeginInvoke 在海量输出时会灌满 UI 消息队列，
        //    窗口长时间无法处理消息而显示"无响应"——这就是卡死的真正原因。
        //    正确做法：后台线程先把条目合并进缓冲，只在「没有挂起刷新时」排一条封送消息，
        //    UI 线程一次消费一批。
        private static readonly object LogBatchLock = new object();
        private static readonly List<string> LogBatch = new List<string>();
        private static bool _logFlushPending;   // 单飞防抖：任意时刻最多一条挂起刷新
        private const int MaxFlushItems = 500;  // 单批条数上限：防止一次封送过多阻塞 UI

        private void AppendLog(string message)
        {
            var line = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {message}";

            if (InvokeRequired)
            {
                // 后台线程：先合并进缓冲，仅在没有挂起刷新时排一条封送消息
                bool shouldFlush = false;
                lock (LogBatchLock)
                {
                    LogBatch.Add(line);
                    if (!_logFlushPending)
                    {
                        _logFlushPending = true;
                        shouldFlush = true;
                    }
                }
                if (shouldFlush)
                {
                    try { BeginInvoke(new Action(FlushLogBatch)); }
                    catch { _logFlushPending = false; }   // 面板退出中，静默丢弃
                }
                return;
            }

            // UI 线程：直接追加
            if (_logBox == null) return;
            _logBox.AppendText(line + Environment.NewLine);
            _logBox.SelectionStart = _logBox.TextLength;
            _logBox.ScrollToCaret();
        }

        /// <summary>批量刷新合并日志（仅 UI 线程执行）。</summary>
        private void FlushLogBatch()
        {
            List<string> batch;
            lock (LogBatchLock)
            {
                batch = new List<string>(LogBatch);
                LogBatch.Clear();
                _logFlushPending = false;
            }
            if (batch.Count == 0 || _logBox == null) return;

            if (batch.Count > MaxFlushItems)
            {
                batch = batch.Skip(batch.Count - MaxFlushItems).ToArray().ToList();
            }
            _logBox.AppendText(string.Join(Environment.NewLine, batch) + Environment.NewLine);

            if (_logBox.Lines.Length > 500)
            {
                _logBox.Lines = _logBox.Lines.Skip(_logBox.Lines.Length - 300).ToArray();
            }
            _logBox.SelectionStart = _logBox.TextLength;
            _logBox.ScrollToCaret();
        }

        // ---------------- 操作 ----------------

        private void StartService()
        {
            if (_preparing)
            {
                AppendLog("[面板] 环境准备中，请稍候…");
                return;
            }
            AppendLog("[面板] 正在启动服务…");
            _preparing = true;
            _btnStart.Enabled = false;
            Task.Run(() =>
            {
                try
                {
                    if (!Runtime.IsReady())
                    {
                        AppendLog("[面板] 首次运行，正在准备运行环境（需要下载）…");
                        foreach (var step in Runtime.PrepareEnvironment(null))
                        {
                            AppendLog("[面板] " + step);
                        }
                    }
                    else
                    {
                        // exe 只构建一次：每次启动服务前对一下远端版本，有新版就换后端包，
                        // 否则用户装了新 exe 却一直在跑旧的 amzpilot。
                        try
                        {
                            AppendLog("[面板] 检查 amzpilot 版本…");
                            var latest = Runtime.FetchLatestVersion().GetAwaiter().GetResult();
                            var current = Runtime.CurrentVersion;
                            if (latest != null && Runtime.IsNewer(latest, current))
                            {
                                AppendLog($"[面板] 发现新版本 v{latest}（当前 v{current}），正在更新…");
                                foreach (var step in Runtime.UpdateBackend("latest"))
                                {
                                    AppendLog("[面板] " + step);
                                }
                            }
                            else if (latest != null)
                            {
                                AppendLog($"[面板] 已是最新版本 v{current}");
                            }
                        }
                        catch (Exception ex)
                        {
                            AppendLog("[面板] 版本检查失败（继续用本地版本）：" + ex.Message);
                        }
                    }
                    var py = Runtime.FindPython();
                    var entry = Runtime.FindBackendEntry();
                    if (py == null || entry == null)
                    {
                        if (py == null) AppendLog(@"[面板] 缺少便携版 Python：runtime\python\python.exe");
                        if (entry == null) AppendLog(@"[面板] 缺少后端程序包：runtime\backend\amzpilot_backend.py");
                        AppendLog("[面板] 运行环境未就绪，无法启动（可点「检查更新」或删除 runtime 目录重试）");
                        return;
                    }
                    Runtime.StartBackend(py, entry);
                    AppendLog("[面板] 服务已启动（后台运行，无命令行窗口；浏览器内核由后端按需拉起）");
                    // 首次采集要下载 MP 内核，提示一下避免误以为卡住
                    AppendLog(Runtime.FindBrowser() == null
                        ? "[面板] 浏览器内核尚未就绪：首次采集时由 MP 浏览器栈自动下载"
                        : "[面板] 浏览器内核已就绪");
                }
                catch (Exception ex)
                {
                    AppendLog("[面板] 启动失败：" + ex.Message);
                }
                finally
                {
                    _preparing = false;
                    BeginInvoke(new Action(async () => await RefreshStatusAsync()));
                }
            });
        }

        private void StopService()
        {
            AppendLog("[面板] 正在停止服务…");
            var ok = Runtime.StopBackend();
            AppendLog(ok ? "[面板] 服务已优雅关闭" : "[面板] 服务未在运行");
            BeginInvoke(new Action(async () => await RefreshStatusAsync()));
        }

        private void OpenSite()
        {
            try
            {
                System.Diagnostics.Process.Start(new ProcessStartInfo(Runtime.SiteUrl) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                AppendLog("[面板] 打开站点失败：" + ex.Message);
            }
        }

        private void ShowConfig()
        {
            try
            {
                using (var dlg = new ConfigDialog())
                {
                    if (dlg.ShowDialog(this) == DialogResult.OK)
                    {
                        AppendLog("[面板] 配置已保存");
                    }
                }
            }
            catch (Exception ex)
            {
                AppendLog("[面板] 打开配置失败：" + ex.Message);
            }
        }

        private void CheckVersion()
        {
            Task.Run(async () =>
            {
                try
                {
                    var latest = await Runtime.FetchLatestVersion();
                    var current = Runtime.CurrentVersion;
                    if (string.IsNullOrEmpty(latest))
                    {
                        AppendLog($"[面板] 检查更新失败（当前 v{current}）");
                        return;
                    }
                    AppendLog($"[面板] 最新版本 v{latest}（当前 v{current}）—— {Runtime.ReleasePageUrl}");
                    if (!Runtime.IsNewer(latest, current))
                    {
                        AppendLog("[面板] 已是最新版本");
                        return;
                    }

                    // 有新版：先停服务（否则 runtime\\backend 里的文件被 python 占用，
                    // 删不掉也覆盖不了），再只重下后端包 —— 不动 Python 与内核。
                    AppendLog("[面板] 发现新版本，开始更新后端程序包…");
                    Runtime.StopBackend();
                    System.Threading.Thread.Sleep(2000);
                    foreach (var step in Runtime.UpdateBackend())
                    {
                        AppendLog("[面板] " + step);
                    }
                    AppendLog(Runtime.FindBackendEntry() != null
                        ? $"[面板] 后端已更新到 v{latest}，点「启动服务」生效"
                        : "[面板] 后端更新失败，仍使用旧版本");
                }
                catch (Exception ex)
                {
                    AppendLog("[面板] 检查更新失败：" + ex.Message);
                }
            });
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            Program.TrayLog($"FormClosing reason={e.CloseReason} exiting={_exiting}");
            // 点右上角 X / Alt+F4 / 任务栏关闭：缩到托盘，服务继续跑；
            // 只有托盘「退出」才真正结束。
            // 🔴 不要只判断 CloseReason.UserClosing：外部 WM_CLOSE（脚本、任务栏右键）
            //    的 CloseReason 可能是 None，会直接退出进程。
            bool systemShutdown = e.CloseReason == CloseReason.WindowsShutDown
                || e.CloseReason == CloseReason.TaskManagerClosing
                || e.CloseReason == CloseReason.ApplicationExitCall;
            if (!_exiting && !systemShutdown)
            {
                e.Cancel = true;
                try
                {
                    ShowInTaskbar = false;
                    Hide();
                    Program.TrayLog($"缩到托盘（CloseReason={e.CloseReason}）");
                    if (_tray != null)
                    {
                        _tray.Visible = true;
                        _tray.ShowBalloonTip(3000);
                    }
                }
                catch (Exception ex)
                {
                    // 托盘相关 API 在无 shell 的会话里可能失败；绝不能因此让进程退出。
                    Program.TrayLog("缩托盘失败（保持后台运行）：" + ex.Message);
                }
                return;
            }
            _timer.Stop();
            if (_tray != null)
            {
                _tray.Visible = false;
                _tray.Dispose();
                _tray = null;
            }
            base.OnFormClosing(e);
        }
    }
}
