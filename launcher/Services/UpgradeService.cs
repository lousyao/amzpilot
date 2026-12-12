using System;
using System.IO;
using System.IO.Compression;
using System.Text.RegularExpressions;
using System.Threading;

namespace AmzPilot.Services
{
    /// <summary>
    /// AmzPilot 版本升级：Release 资产即代码，
    ///   · AmzPilot-backend.zip：后端程序包（含前端 dist、VERSION、DEPS_VERSION）
    ///   · AmzPilot-deps.zip：运行依赖包（DEPS_VERSION 变化时才下载）
    ///
    /// 流程与 MoviePilot 启动器一致：比对远端最新 tag → 停止服务 → 下载覆盖 → 依赖检查 → 启动服务。
    /// exe 只构建一次，升级只换运行时的后端包，面板无需重装。
    /// </summary>
    public static class UpgradeService
    {
        private const string ReleasesApi = "https://api.github.com/repos/" + AppConfig.RepoSlug + "/releases/latest";

        private static string AssetUrl(string asset, string tag)
        {
            if (string.IsNullOrWhiteSpace(tag) || string.Equals(tag, "latest", StringComparison.OrdinalIgnoreCase))
            {
                return "https://github.com/" + AppConfig.RepoSlug + "/releases/latest/download/" + asset;
            }
            // tag 原样使用（本仓库 tag 带 v 前缀，例如 v2.3.4）；
            // 早期实现会 TrimStart('v') 拼成 /download/2.3.4/，GitHub 直接 404。
            return "https://github.com/" + AppConfig.RepoSlug + "/releases/download/" + tag.Trim() + "/" + asset;
        }

        /// <summary>查询远端最新版本 tag（不带 v 前缀）；失败返回 null。</summary>
        public static string FetchLatestVersion(Action<string> log)
        {
            try
            {
                string json = EnvironmentSetup.HttpGetText(ReleasesApi, log, true, 30);
                if (string.IsNullOrEmpty(json)) return null;
                Match m = Regex.Match(json, "\"tag_name\"\\s*:\\s*\"([^\"]+)\"");
                if (!m.Success) return null;
                return m.Groups[1].Value.Trim().TrimStart('v', 'V');
            }
            catch (Exception ex)
            {
                log.Warn("查询远端版本失败: " + ex.Message);
                return null;
            }
        }

        /// <summary>远端是否有比本地更新的版本。</summary>
        public static bool HasNewMpVersion(Action<string> log)
        {
            string latest = FetchLatestVersion(log);
            if (latest == null) return false;
            return IsNewer(latest, AppConfig.APP_VERSION);
        }

        /// <summary>面板"检查更新"用：返回是否存在新版本（失败按无更新处理并写日志）。</summary>
        public static bool CheckNewMpVersion(Action<string> log)
        {
            bool has = HasNewMpVersion(log);
            log.Info(has
                ? "发现新版本（本地 " + AppConfig.APP_VERSION + "）"
                : "当前已是最新版本 " + AppConfig.APP_VERSION);
            return has;
        }

        public static bool IsNewer(string latest, string current)
        {
            try
            {
                return new Version(Normalize(latest)) > new Version(Normalize(current));
            }
            catch
            {
                return false;
            }
        }

        private static string Normalize(string v)
        {
            string t = (v ?? "").Trim().TrimStart('v', 'V');
            int dash = t.IndexOf('-');
            if (dash > 0) t = t.Substring(0, dash);
            string[] parts = t.Split('.');
            while (parts.Length < 3)
            {
                t += ".0";
                parts = t.Split('.');
            }
            return t;
        }

        /// <summary>启动时自动更新（配置项 AutoUpdateOnStart）：有新版本才升级。</summary>
        public static void CheckUpdateOnStart(Action<string> log)
        {
            try
            {
                if (!AppSettings.Current.AutoUpdateOnStart) return;
                if (!HasNewMpVersion(log)) return;
                Upgrade(log, (ok, msg) => { if (ok) log.Info(msg); else log.Error(msg); });
            }
            catch (Exception ex)
            {
                log.Warn("启动更新检查失败: " + ex.Message);
            }
        }

        /// <summary>升级到最新 Release：停服务 → 下载覆盖后端包 → 依赖检查 → 启动服务。</summary>
        public static void Upgrade(Action<string> log, Action<bool, string> done)
        {
            try
            {
                string latest = FetchLatestVersion(log);
                if (latest == null)
                {
                    done(false, "无法获取远端版本（请检查网络 / 代理）");
                    return;
                }
                if (!IsNewer(latest, AppConfig.APP_VERSION))
                {
                    done(true, "当前已是最新版本 " + AppConfig.APP_VERSION + "，无需更新");
                    return;
                }

                log.Info("开始升级: " + AppConfig.APP_VERSION + " → " + latest);
                ServiceManager.StopServices(log);
                Thread.Sleep(500);

                if (!DownloadAndReplaceBackend(log, "v" + latest))
                {
                    done(false, "后端程序包更新失败（旧版本保留，可稍后重试）");
                    return;
                }

                // 依赖版本可能一起变：按新包的 DEPS_VERSION 判断是否需要重新下载
                if (!EnsureDepsIfNeeded(log, "v" + latest))
                {
                    done(false, "运行依赖安装失败（可重试「检查更新」）");
                    return;
                }

                ServiceManager.StartServices(log);
                done(true, "已升级到 v" + latest + "，服务已重启");
            }
            catch (Exception ex)
            {
                done(false, "升级过程异常: " + ex.Message);
            }
        }

        /// <summary>
        /// 启动前自动更新（exe 只构建一次的核心约定）：发现远端有新版本就先换后端包。
        /// 服务此时尚未启动，没有文件占用问题。返回 true 表示已更新或本来就最新。
        /// </summary>
        public static bool UpdateBackendToLatest(Action<string> log)
        {
            try
            {
                string latest = FetchLatestVersion(log);
                if (latest == null) return false;
                if (!IsNewer(latest, AppConfig.APP_VERSION)) return true;

                log.Info("发现新版本 v" + latest + "（当前 v" + AppConfig.APP_VERSION + "），先更新后端程序包...");
                if (!DownloadAndReplaceBackend(log, "v" + latest))
                {
                    log.Error("后端程序包更新失败，本次先用本地版本启动");
                    return false;
                }
                if (!EnsureDepsIfNeeded(log, "v" + latest))
                {
                    log.Error("运行依赖安装失败，本次先用本地版本启动");
                    return false;
                }
                log.Info("已更新到 v" + latest);
                return true;
            }
            catch (Exception ex)
            {
                log.Warn("启动前更新检查失败（继续用本地版本）: " + ex.Message);
                return false;
            }
        }

        /// <summary>运行环境修复：重新走一遍环境准备（缺什么补什么），然后重启服务。</summary>
        public static void FixCodeConflict(Action<string> log, Action<bool, string> done)
        {
            try
            {
                ServiceManager.StopServices(log);
                EnvironmentSetup.EnsureEnvironment(log);
                if (!AppConfig.IsReady())
                {
                    done(false, "运行环境仍不完整（缺少 Python 或后端包），请检查网络 / 代理");
                    return;
                }
                ServiceManager.StartServices(log);
                done(true, "运行环境已修复，服务已重启");
            }
            catch (Exception ex)
            {
                done(false, "修复运行环境异常: " + ex.Message);
            }
        }

        /// <summary>确保后端代码存在（缺失时下载）；返回错误信息，成功返回 null。</summary>
        public static string EnsureCode(Action<string> log)
        {
            if (AppConfig.GetBackendEntry() != null) return null;
            EnvironmentSetup.EnsureEnvironment(log);
            return AppConfig.GetBackendEntry() == null ? "后端程序包缺失且自动下载失败" : null;
        }

        /// <summary>git 相关（AmzPilot 不需要），保留接口供面板调用。</summary>
        public static void EnsureGitReady(Action<string> log)
        {
        }

        /// <summary>分类模板备份（AmzPilot 无此机制），保留接口。</summary>
        public static void BackupCategoryYaml(Action<string> log)
        {
        }

        private static bool DownloadAndReplaceBackend(Action<string> log, string tag)
        {
            string archive = Path.Combine(AppConfig.TMP_DIR, AppConfig.BackendAsset);
            Directory.CreateDirectory(AppConfig.TMP_DIR);
            log.Info("下载后端程序包（" + tag + "）...");
            // 优先按 tag 直链：releases/latest 有 CDN 缓存，刚发版时可能还指向上一版，
            // 会出现"日志写已更新到新版本、文件其实是旧版本"的假升级。
            string url = AssetUrl(AppConfig.BackendAsset, tag);
            if (!EnvironmentSetup.HttpDownloadToFile(url, archive, log, false, 600))
            {
                log.Warn("按 tag 直链下载失败，改为解析 Release 资产地址重试");
                if (!EnvironmentSetup.HttpDownloadToFile(EnvironmentSetup.ResolveAssetUrl(AppConfig.BackendAsset, log), archive, log, false, 600))
                {
                    return false;
                }
            }
            try
            {
                string backup = AppConfig.BACKEND_DIR + ".bak";
                string staging = AppConfig.BACKEND_DIR + ".new";
                // 先完整解压到 .new 并校验，全部通过后才替换现有目录。
                // 这样解压途中被打断（进程被结束 / 断电）只会留下 .new，不会留下缺文件的 backend。
                try { if (Directory.Exists(staging)) Directory.Delete(staging, true); } catch { }
                int files = ZipExtract(archive, staging, log);
                if (files <= 0) return false;
                if (!File.Exists(Path.Combine(staging, AppConfig.BackendEntryName)))
                {
                    log.Error("后端程序包缺少入口文件 " + AppConfig.BackendEntryName + "，保留本地版本");
                    try { Directory.Delete(staging, true); } catch { }
                    return false;
                }
                // 编译扩展（mypyc 的 *.pyd）缺失时后端必然 ModuleNotFoundError，不能装
                string[] pyds = Directory.Exists(Path.Combine(staging, "app"))
                    ? Directory.GetFiles(Path.Combine(staging, "app"), "*.pyd", SearchOption.AllDirectories)
                    : new string[0];
                if (pyds.Length == 0)
                {
                    log.Error(@"后端包缺少编译扩展（app\**\*.pyd），保留本地版本");
                    try { Directory.Delete(staging, true); } catch { }
                    return false;
                }
                // 版本校验：包内 VERSION 必须等于目标 tag，否则丢弃（防止缓存旧包）
                string want = tag.TrimStart('v', 'V');
                string have = null;
                try
                {
                    string versionFile = Path.Combine(staging, AppConfig.VersionFileName);
                    if (File.Exists(versionFile)) have = File.ReadAllText(versionFile).Trim().TrimStart('v', 'V');
                }
                catch { }
                if (!string.IsNullOrEmpty(have) && !string.Equals(have, want, StringComparison.OrdinalIgnoreCase))
                {
                    log.Error("后端包版本不一致（下载到 " + have + "，目标 " + want + "），保留本地版本并稍后重试");
                    try { Directory.Delete(staging, true); } catch { }
                    return false;
                }
                try { if (Directory.Exists(backup)) Directory.Delete(backup, true); } catch { }
                if (Directory.Exists(AppConfig.BACKEND_DIR)) Directory.Move(AppConfig.BACKEND_DIR, backup);
                Directory.Move(staging, AppConfig.BACKEND_DIR);
                try { if (Directory.Exists(backup)) Directory.Delete(backup, true); } catch { }
                log.Info("后端程序包已更新: " + AppConfig.BACKEND_DIR);
                return true;
            }
            catch (Exception ex)
            {
                log.Error("解压后端程序包失败: " + ex.Message);
                return false;
            }
            finally
            {
                try { if (File.Exists(archive)) File.Delete(archive); } catch { }
            }
        }

        /// <summary>解压 zip 到目标目录；成功返回解压出的文件数，失败返回 0（已记日志并清理半成品）。</summary>
        internal static int ZipExtract(string archive, string destDir, Action<string> log)
        {
            try
            {
                Directory.CreateDirectory(destDir);
                ZipFile.ExtractToDirectory(archive, destDir);
                int n = Directory.GetFiles(destDir, "*", SearchOption.AllDirectories).Length;
                log.Info("已解压后端程序包（" + n + " 个文件）");
                return n;
            }
            catch (Exception ex)
            {
                log.Error("解压后端程序包失败: " + ex.Message);
                try { if (Directory.Exists(destDir)) Directory.Delete(destDir, true); } catch { }
                return 0;
            }
        }

        private static bool EnsureDepsIfNeeded(Action<string> log, string tag)
        {
            string want = null;
            try
            {
                string f = Path.Combine(AppConfig.BACKEND_DIR, AppConfig.DepsVersionFileName);
                if (File.Exists(f)) want = File.ReadAllText(f).Trim();
            }
            catch { }
            if (string.IsNullOrEmpty(want)) return true;

            // 依赖只能装进 venv：新装目录 / 老布局升级时 venv 还不存在，
            // 必须先建好运行时，否则整次升级会被判成"运行依赖安装失败"。
            EnvironmentSetup.EnsurePythonRuntime(log);

            string venvDir = AppConfig.VENV_DIR;
            if (AppConfig.GetVenvPython() == null)
            {
                log.Error(@"虚拟环境未就绪（runtime\venv），无法安装依赖包");
                return false;
            }
            string marker = Path.Combine(venvDir, ".amz_deps_version");
            string have = File.Exists(marker) ? File.ReadAllText(marker).Trim() : null;
            if (string.Equals(have, want, StringComparison.OrdinalIgnoreCase)) return true;

            string archive = Path.Combine(AppConfig.TMP_DIR, AppConfig.DepsAsset);
            log.Info("依赖版本变化（" + (have ?? "无") + " → " + want + "），下载依赖包...");
            // 每个 release 都带全套资产：先按当前版本 tag 直链，失败再走 Release 列表解析
            bool downloaded = EnvironmentSetup.HttpDownloadToFile(
                AppConfig.ReleaseAssetUrl(AppConfig.APP_VERSION, AppConfig.DepsAsset), archive, log, false, 1800);
            if (!downloaded)
            {
                downloaded = EnvironmentSetup.HttpDownloadToFile(
                    EnvironmentSetup.ResolveAssetUrl(AppConfig.DepsAsset, log), archive, log, false, 1800);
            }
            if (!downloaded)
            {
                return false;
            }
            string extractDir = Path.Combine(AppConfig.TMP_DIR, "deps-" + Guid.NewGuid().ToString("N"));
            try
            {
                ZipFile.ExtractToDirectory(archive, extractDir);
                foreach (string dir in Directory.GetDirectories(extractDir, "*", SearchOption.AllDirectories))
                {
                    Directory.CreateDirectory(dir.Replace(extractDir, venvDir));
                }
                foreach (string file in Directory.GetFiles(extractDir, "*", SearchOption.AllDirectories))
                {
                    string dest = file.Replace(extractDir, venvDir);
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    File.Copy(file, dest, true);
                }
                File.WriteAllText(marker, want);
                log.Info("运行依赖包就绪（" + want + "）");
                return true;
            }
            catch (Exception ex)
            {
                log.Error("安装依赖包失败: " + ex.Message);
                return false;
            }
            finally
            {
                try { if (File.Exists(archive)) File.Delete(archive); } catch { }
                try { if (Directory.Exists(extractDir)) Directory.Delete(extractDir, true); } catch { }
            }
        }
    }
}

