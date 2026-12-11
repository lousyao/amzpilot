using System;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using AmzPilot.Services;

namespace AmzPilot
{
    internal static class Program
    {
        /// 单实例互斥锁（仅面板模式使用），防止重复启动多个面板
        private static Mutex instanceMutex;

        /// 应用程序的主入口点。
        [STAThread]
        static void Main(string[] args)
        {
            // 命令行模式：-c <start|stop|restart|update>，执行后退出，不显示窗口
            // （日志通过命名管道发送到面板运行日志区；面板未运行时静默执行）
            if (args != null && args.Length > 0)
            {
                // 命令行模式不占用面板单实例锁，且启动服务需要 config 模板，先释放内置资源
                BundledResources.Deploy();

                string arg0 = args[0].ToLowerInvariant();
                if (arg0 == "-c")
                {
                    if (args.Length >= 2)
                    {
                        RunCommandLine(args[1]);
                    }
                    else
                    {
                        SendLinesToPanel("[ERROR] 缺少命令参数，用法: AmzPilot -c <start|stop|restart|update>");
                    }
                    return;
                }
                // 未知参数：提示后退出，不启动面板
                SendLinesToPanel("[ERROR] 未知参数: " + args[0] + "（支持: -c start / stop / restart / update）");
                return;
            }

            // 单实例检查：已运行的面板则提示并退出。检查通过后才释放内置资源，
            // 避免在不同目录启动的第二个实例误释放 ico / config（互斥锁被拒时直接退出）
            bool createdNew;
            instanceMutex = new Mutex(true, "Local\\AmzPilot-Panel", out createdNew);
            if (!createdNew)
            {
                MessageBox.Show("AmzPilot 服务管理面板已在运行，请勿重复启动。", "提示",
                    MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            // 首次运行：把内置的 app.ico 与 config 模板（nginx.conf / common.conf）释放到 exe 同级目录
            // （平层布局，已存在不覆盖）
            BundledResources.Deploy();

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            // 全局异常兜底：WinExe 没有控制台，界面线程一抛异常就“窗口突然消失”。
            // 统一写 logs\panel.log，排查时有栈可看。
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += (s, e) =>
            {
                CrashLog("UI 线程异常", e.Exception);
                MessageBox.Show("面板出现异常：\n" + e.Exception.Message + "\n\n详情见 logs\\panel.log",
                    "AmzPilot", MessageBoxButtons.OK, MessageBoxIcon.Error);
            };
            AppDomain.CurrentDomain.UnhandledException += (s, e) =>
            {
                CrashLog("未处理异常", e.ExceptionObject as Exception);
            };

            try
            {
                Application.Run(new Form1());
            }
            finally
            {
                instanceMutex.ReleaseMutex();
            }
        }

        /// <summary>崩溃日志：写 logs\panel.log（与面板运行日志同一文件，时间线连续）。</summary>
        private static void CrashLog(string title, Exception ex)
        {
            try
            {
                Directory.CreateDirectory(AppConfig.LOGS_DIR);
                string line = "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] [崩溃] " + title + ": " +
                              (ex == null ? "(null)" : ex.ToString());
                File.AppendAllText(Path.Combine(AppConfig.LOGS_DIR, "panel.log"), line + Environment.NewLine, Encoding.UTF8);
            }
            catch { }
        }

        /// 将多行日志发送到面板运行日志区；面板未运行时静默（不阻塞、不报错）。
        private static void SendLinesToPanel(params string[] lines)
        {
            if (lines == null || lines.Length == 0) return;
            try
            {
                using (var client = new NamedPipeClientStream(".", AppConfig.PANEL_LOG_PIPE, PipeDirection.Out))
                {
                    client.Connect(500);
                    using (var writer = new StreamWriter(client, Encoding.UTF8) { AutoFlush = true })
                    {
                        foreach (string line in lines)
                        {
                            writer.WriteLine(line);
                        }
                    }
                }
            }
            catch
            {
                // 面板未运行：静默
            }
        }

        /// 命令行模式：执行服务操作（update 与面板"检查MP更新"确认后的升级流程一致），日志实时发送到面板运行日志区。
        private static void RunCommandLine(string command)
        {
            // 尝试连接面板日志管道；面板未运行时连接失败，日志转写文件（logs\cmd.log）
            StreamWriter pipeWriter = null;
            StreamWriter fileWriter = null;
            try
            {
                var client = new NamedPipeClientStream(".", AppConfig.PANEL_LOG_PIPE, PipeDirection.Out);
                client.Connect(500);
                pipeWriter = new StreamWriter(client, Encoding.UTF8) { AutoFlush = true };
            }
            catch
            {
                // 面板未运行：日志写入文件，便于排查命令行模式问题
                try
                {
                    Directory.CreateDirectory(AppConfig.LOGS_DIR);
                    fileWriter = new StreamWriter(Path.Combine(AppConfig.LOGS_DIR, "cmd.log"), true, Encoding.UTF8) { AutoFlush = true };
                }
                catch
                {
                }
            }

            Action<string> log = msg =>
            {
                try
                {
                    if (pipeWriter != null)
                    {
                        pipeWriter.WriteLine(msg);
                    }
                    else if (fileWriter != null)
                    {
                        fileWriter.WriteLine(DateTime.Now.ToString("HH:mm:ss") + " " + msg);
                    }
                }
                catch
                {
                    // 管道中断：后续日志静默丢弃
                }
            };

            try
            {
                switch (command.ToLowerInvariant())
                {
                    case "start":
                        // 环境就绪检查在 StartServices 内完成（缺失的便携版自动下载）
                        ServiceManager.StartServices(log);
                        break;
                    case "stop":
                        ServiceManager.StopServices(log);
                        break;
                    case "restart":
                        // 特例：app.env 中 MOVIEPILOT_AUTO_UPDATE 为 dev/release 时，执行启动检查更新并启动
                        if (IsAutoUpdateEnabled())
                        {
                            UpgradeService.Upgrade(log, (success, message) =>
                            {
                                if (success) { log.Info(message); }
                                else { log.Error(message); }
                            });
                            break;
                        }
                        // 与面板"重启服务"一致：先确保环境就绪，再停止服务，最后启动服务（纯重启，不检查更新）
                        EnvironmentSetup.EnsureEnvironment(log);
                        ServiceManager.StopServices(log);
                        ServiceManager.StartServices(log);
                        break;
                    case "update":
                        // 与面板"检查MP更新"确认后的升级流程一致：升级流程内部自行停止服务、更新代码、安装依赖并重启服务
                        UpgradeService.Upgrade(log, (success, message) =>
                        {
                            if (success) { log.Info(message); }
                            else { log.Error(message); }
                        });
                        break;
                    default:
                        log.Warn("未知命令: " + command + "（支持: start / stop / restart / update）");
                        break;
                }
            }
            catch (Exception ex)
            {
                log.Error("执行失败: " + ex.Message);
            }
            finally
            {
                if (pipeWriter != null) pipeWriter.Dispose();
                if (fileWriter != null) fileWriter.Dispose();
            }
        }

        /// 读取后端配置 app.env 的 MOVIEPILOT_AUTO_UPDATE 值，判断是否为 dev/release 模式（均可升级）
        private static bool IsAutoUpdateEnabled()
        {
            try
            {
                string envFile = Path.Combine(AppConfig.CurrentMpConfDir, "app.env");
                if (!File.Exists(envFile)) return false;
                foreach (string line in File.ReadAllLines(envFile))
                {
                    string trimmed = line.Trim();
                    if (!trimmed.StartsWith("MOVIEPILOT_AUTO_UPDATE=", StringComparison.OrdinalIgnoreCase)) continue;
                    string value = trimmed.Substring("MOVIEPILOT_AUTO_UPDATE=".Length).Trim().Trim('\'', '"');
                    return string.Equals(value, "true", StringComparison.OrdinalIgnoreCase);
                }
            }
            catch
            {
                // 读取失败按非 true 处理，走正常重启流程
            }
            return false;
        }
    }
}
