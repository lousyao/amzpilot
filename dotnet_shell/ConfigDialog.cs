using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text.Json;
using System.Windows.Forms;

namespace AMZScout
{
    /// <summary>
    /// 配置对话框：代理 / 抓取节奏 / 配送邮编 / 运行环境状态。
    ///
    /// 配置写入 exe 同级的 data\config.json，保存即生效
    /// （代理会立即应用到后端的环境变量与 git 全局配置）。
    /// </summary>
    internal class ConfigDialog : Form
    {
        private readonly ComboBox _proxyType = new ComboBox();
        private readonly TextBox _proxyHost = new TextBox();
        private readonly TextBox _proxyPort = new TextBox();
        private readonly TextBox _schemaGap = new TextBox();
        private readonly TextBox _dailyBudget = new TextBox();
        private readonly TextBox _zipcode = new TextBox();
        private readonly Label _envLabel = new Label();

        public ConfigDialog()
        {
            Text = "配置";
            Width = 540;
            Height = 420;
            StartPosition = FormStartPosition.CenterParent;
            Font = new Font("Microsoft YaHei UI", 9F);
            BuildUi();
            LoadConfig();
        }

        private void BuildUi()
        {
            var root = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 2,
                RowCount = 8,
                Padding = new Padding(14),
            };
            root.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 130));
            root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            Controls.Add(root);

            AddRow(root, 0, "代理类型", _proxyType);
            _proxyType.DropDownStyle = ComboBoxStyle.DropDownList;
            _proxyType.Items.AddRange(new object[] { "跟随系统代理", "手动 http 代理", "关闭代理" });

            AddRow(root, 1, "代理主机", _proxyHost);
            _proxyHost.Width = 300;

            AddRow(root, 2, "代理端口", _proxyPort);
            _proxyPort.Width = 120;

            AddRow(root, 3, "抓取间隔（秒）", _schemaGap);
            _schemaGap.Width = 120;

            AddRow(root, 4, "每日请求预算", _dailyBudget);
            _dailyBudget.Width = 120;

            AddRow(root, 5, "美国配送邮编", _zipcode);
            _zipcode.Width = 200;

            _envLabel.Dock = DockStyle.Fill;
            _envLabel.AutoSize = true;
            _envLabel.Padding = new Padding(0, 8, 0, 0);
            _envLabel.ForeColor = Color.DimGray;
            root.Controls.Add(_envLabel, 0, 6);
            root.SetColumnSpan(_envLabel, 2);

            var buttons = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                AutoSize = true,
                FlowDirection = FlowDirection.RightToLeft,
            };
            var ok = new Button { Text = "保存", AutoSize = true, Height = 30, MinimumSize = new Size(88, 30) };
            var cancel = new Button { Text = "取消", AutoSize = true, Height = 30, MinimumSize = new Size(88, 30) };
            ok.Click += (s, e) => { SaveConfig(); DialogResult = DialogResult.OK; Close(); };
            cancel.Click += (s, e) => { DialogResult = DialogResult.Cancel; Close(); };
            buttons.Controls.Add(ok);
            buttons.Controls.Add(cancel);
            root.Controls.Add(buttons, 0, 7);
            root.SetColumnSpan(buttons, 2);
        }

        private static void AddRow(TableLayoutPanel root, int row, string label, Control ctrl)
        {
            var lbl = new Label
            {
                Text = label,
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                AutoSize = true,
            };
            root.Controls.Add(lbl, 0, row);
            root.Controls.Add(ctrl, 1, row);
        }

        // ---------------- 配置读写 ----------------

        private static string ConfigPath => Path.Combine(Runtime.DataDir, "config.json");

        private static Dictionary<string, object> ReadConfig()
        {
            try
            {
                if (File.Exists(ConfigPath))
                {
                    var json = File.ReadAllText(ConfigPath);
                    var node = JsonNodeHelper.ParseObject(json);
                    return node;
                }
            }
            catch { }
            return new Dictionary<string, object>();
        }

        private void LoadConfig()
        {
            var system = ConfigHelper.GetSystemSection();
            var proxyType = ConfigHelper.GetString(system, "proxy_type", "system");
            _proxyType.SelectedIndex = proxyType == "http" ? 1 : (string.IsNullOrEmpty(proxyType) ? 2 : 0);
            _proxyHost.Text = ConfigHelper.GetString(system, "proxy_host", "");
            _proxyPort.Text = ConfigHelper.GetString(system, "proxy_port", "0");
            _schemaGap.Text = ConfigHelper.GetString(system, "category_gap_seconds", "45");
            _dailyBudget.Text = ConfigHelper.GetString(system, "daily_request_budget", "120");
            _zipcode.Text = ConfigHelper.GetString(system, "us_zipcode", "10001");

            var python = Runtime.FindPython();
            var backend = Runtime.FindBackendEntry();
            var browser = Runtime.FindBrowser();
            _envLabel.Text =
                "运行环境\r\n" +
                $"● 便携版 Python：{(python ?? "未准备")}\r\n" +
                $"● 后端程序包：{(backend ?? "未准备")}\r\n" +
                $"● 浏览器内核：{(browser ?? "未准备（可用系统 Chrome）")}";
        }

        private void SaveConfig()
        {
            try
            {
                var cfg = ConfigHelper.ReadAll();
                var system = ConfigHelper.GetSystemSectionOf(cfg);
                system["proxy_type"] = _proxyType.SelectedIndex switch
                {
                    1 => "http",
                    2 => "",
                    _ => "system",
                };
                system["proxy_host"] = _proxyHost.Text.Trim();
                system["proxy_port"] = int.TryParse(_proxyPort.Text.Trim(), out var pp) ? pp : 0;
                system["category_gap_seconds"] = int.TryParse(_schemaGap.Text.Trim(), out var sg) ? sg : 45;
                system["daily_request_budget"] = int.TryParse(_dailyBudget.Text.Trim(), out var db) ? db : 120;
                system["us_zipcode"] = string.IsNullOrWhiteSpace(_zipcode.Text) ? "10001" : _zipcode.Text.Trim();
                cfg["system"] = system;

                Directory.CreateDirectory(Runtime.DataDir);
                File.WriteAllText(
                    ConfigPath,
                    JsonSerializer.Serialize(cfg, new JsonSerializerOptions { WriteIndented = true }),
                    new System.Text.UTF8Encoding(false));
            }
            catch (Exception ex)
            {
                MessageBox.Show("保存失败：" + ex.Message, "提示",
                    MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }
    }

    /// <summary>配置读写的 JSON 小工具。</summary>
    internal static class ConfigHelper
    {
        public static Dictionary<string, object> ReadAll()
        {
            try
            {
                var path = Path.Combine(Runtime.DataDir, "config.json");
                if (File.Exists(path))
                {
                    var node = JsonNodeHelper.ParseObject(File.ReadAllText(path));
                    return node;
                }
            }
            catch { }
            return new Dictionary<string, object>();
        }

        public static Dictionary<string, object> GetSystemSection()
        {
            var all = ReadAll();
            return GetSystemSectionOf(all);
        }

        public static Dictionary<string, object> GetSystemSectionOf(Dictionary<string, object> all)
        {
            if (all.TryGetValue("system", out var v) && v is Dictionary<string, object> sys)
            {
                return sys;
            }
            return new Dictionary<string, object>();
        }

        public static string GetString(Dictionary<string, object> section, string key, string fallback)
        {
            if (section != null && section.TryGetValue(key, out var v) && v != null)
            {
                return v.ToString();
            }
            return fallback;
        }
    }

    /// <summary>极简 JSON 解析（只取顶层与 system 段，避免引入额外依赖）。</summary>
    internal static class JsonNodeHelper
    {
        public static Dictionary<string, object> ParseObject(string json)
        {
            var result = new Dictionary<string, object>();
            try
            {
                using (var doc = JsonDocument.Parse(json))
                {
                    foreach (var prop in doc.RootElement.EnumerateObject())
                    {
                        if (prop.Value.ValueKind == JsonValueKind.Object)
                        {
                            var sub = new Dictionary<string, object>();
                            foreach (var p2 in prop.Value.EnumerateObject())
                            {
                                sub[p2.Name] = p2.Value.ValueKind == JsonValueKind.String
                                    ? p2.Value.GetString()
                                    : p2.Value.ToString();
                            }
                            result[prop.Name] = sub;
                        }
                        else if (prop.Value.ValueKind == JsonValueKind.String)
                        {
                            result[prop.Name] = prop.Value.GetString();
                        }
                        else
                        {
                            result[prop.Name] = prop.Value.ToString();
                        }
                    }
                }
            }
            catch { }
            return result;
        }
    }
}
