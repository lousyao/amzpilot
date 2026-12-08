using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace AMZScout
{
    /// <summary>
    /// AMZ 选品库 —— 服务管理控制台。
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
            instanceMutex = new Mutex(true, @"Local\AMZScout-Panel", out createdNew);
            if (!createdNew)
            {
                MessageBox.Show(
                    "AMZ 选品库控制台已在运行，请勿重复启动。",
                    "提示", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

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
                case "stop":
                case "update":
                    RunCommand(cmd);
                    break;
                default:
                    Console.WriteLine("用法: AMZScout.exe -c start|stop|update");
                    break;
            }
        }

        private static void RunCommand(string cmd)
        {
            try
            {
                switch (cmd)
                {
                    case "start":
                        {
                            foreach (var s in Runtime.PrepareEnvironment()) Console.WriteLine(s);
                            var py = Runtime.FindPython();
                            var entry = Runtime.FindBackendEntry();
                            if (py != null && entry != null)
                            {
                                Runtime.StartBackend(py, entry);
                                Console.WriteLine("服务已启动");
                            }
                            else
                            {
                                Console.WriteLine("运行环境未就绪");
                            }
                            break;
                        }
                    case "stop":
                        Runtime.StopBackend();
                        Console.WriteLine("服务已停止");
                        break;
                    case "update":
                        foreach (var s in Runtime.PrepareEnvironment(force: true)) Console.WriteLine(s);
                        break;
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("执行失败: " + ex.Message);
            }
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
            Text = "AMZ 选品库 服务管理控制台";
            Width = 700;
            Height = 500;
            MinimumSize = new Size(640, 440);
            StartPosition = FormStartPosition.CenterScreen;
            Font = new Font("Microsoft YaHei UI", 9F);

            BuildUi();

            _timer.Interval = 2000;
            _timer.Tick += (s, e) => RefreshStatus();
            _timer.Start();
            Shown += (s, e) => RefreshStatus();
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
                Text = "AMZ 选品库 服务管理控制台",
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

        private void RefreshStatus()
        {
            var (running, error, detail) = Runtime.QueryStatus();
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

        private void PullLog()
        {
            try
            {
                var logFile = Path.Combine(Runtime.LogDir, "amz_scout.log");
                if (!File.Exists(logFile)) return;
                var lines = File.ReadAllLines(logFile);
                var filtered = lines
                    .Where(l => !l.Contains("httpx:") && !l.Contains("HTTP Request:"))
                    .ToArray();
                // .NET Framework 4.8 没有 TakeLast，手动取尾部 200 行
                if (filtered.Length > 200)
                {
                    filtered = filtered.Skip(filtered.Length - 200).ToArray();
                }
                if (filtered.Length == 0) return;
                _logBox.Text = string.Join(Environment.NewLine, filtered);
                _logBox.SelectionStart = _logBox.TextLength;
                _logBox.ScrollToCaret();
            }
            catch { }
        }

        private void AppendLog(string message)
        {
            var stamp = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
            _logBox.AppendText($"[{stamp}] {message}{Environment.NewLine}");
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
                    var py = Runtime.FindPython();
                    var entry = Runtime.FindBackendEntry();
                    if (py == null || entry == null)
                    {
                        AppendLog("[面板] 运行环境未就绪，无法启动");
                        return;
                    }
                    Runtime.StartBackend(py, entry);
                    AppendLog("[面板] 服务已启动（后台运行，无命令行窗口）");
                }
                catch (Exception ex)
                {
                    AppendLog("[面板] 启动失败：" + ex.Message);
                }
                finally
                {
                    _preparing = false;
                    BeginInvoke(new Action(RefreshStatus));
                }
            });
        }

        private void StopService()
        {
            AppendLog("[面板] 正在停止服务…");
            var ok = Runtime.StopBackend();
            AppendLog(ok ? "[面板] 服务已优雅关闭" : "[面板] 服务未在运行");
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
                    if (!string.IsNullOrEmpty(latest))
                    {
                        AppendLog($"[面板] 最新版本 v{latest}（当前 v{current}）—— {Runtime.ReleasePageUrl}");
                    }
                    else
                    {
                        AppendLog($"[面板] 检查更新失败（当前 v{current}）");
                    }
                }
                catch (Exception ex)
                {
                    AppendLog("[面板] 检查更新失败：" + ex.Message);
                }
            });
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            _timer.Stop();
            base.OnFormClosing(e);
        }
    }
}
