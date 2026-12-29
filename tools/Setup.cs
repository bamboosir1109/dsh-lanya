// Windows .NET Framework, C# 5. No admin elevation, network or DSH changes.
// The build supplies ReleaseData.Version and the hash of the embedded package.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace LanyaSetup
{
    internal static class Package
    {
        static string Hash(Stream stream)
        {
            using (var algorithm = SHA256.Create())
                return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }

        static void DirectoryOnly(string path)
        {
            Directory.CreateDirectory(path);
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("程序目录中包含链接，请检查后再继续。");
        }

        static void CheckOrWrite(ZipArchive archive, string folder, bool write)
        {
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var entry in archive.Entries)
            {
                var name = entry.FullName;
                if (!names.Add(name) || name.IndexOfAny(new[]{'\\', ':'}) >= 0 || name.Length > 160)
                    throw new InvalidDataException("安装文件清单有误。");
                var parts = name.Split('/');
                string path = folder;
                foreach (var part in parts)
                {
                    if (String.IsNullOrWhiteSpace(part) || part == "." || part.EndsWith(".") || part.EndsWith(" "))
                        throw new InvalidDataException("安装文件路径有误。");
                    path = Path.Combine(path, part);
                    if (folder.Length == 0) continue;
                    if (write && path != Path.Combine(folder, name.Replace('/', '\\'))) DirectoryOnly(path);
                    if ((File.Exists(path) || Directory.Exists(path)) &&
                        (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("程序文件中包含链接，已停止。");
                }
                using (var source = entry.Open())
                {
                    if (folder.Length == 0) { source.CopyTo(Stream.Null); continue; }
                    if (write)
                    {
                        using (var dest = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                            source.CopyTo(dest);
                    }
                    else
                    {
                        using (var local = File.OpenRead(path))
                            if (local.Length != entry.Length || Hash(local) != Hash(source))
                                throw new IOException("已有程序包与正式版不一致。请备份并检查 " + path);
                    }
                }
            }
            foreach (var key in new[]{"install.ps1", "package.json", "config/install-files.json",
                                        "docs/INSTALL.md", "plugin/lib/index.js", "history.html"})
                if (!names.Contains(key)) throw new InvalidDataException("安装包缺少必要文件 " + key);
        }

        // Verify-only mode does not create files. A released version lives in
        // its own directory because the DSH plugin link must outlast Setup.
        internal static string Prepare(string local)
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            {
                if (stream == null || Hash(stream) != ReleaseData.Hash)
                    throw new InvalidDataException("内置程序包校验失败，请从正式发布页重新下载。");
                stream.Position = 0;
                using (var archive = new ZipArchive(stream, ZipArchiveMode.Read))
                {
                    CheckOrWrite(archive, "", false);
                    if (local == null) return "";
                    var home = Path.Combine(local, "dsh-lanya");
                    var parent = Path.Combine(home, "packages");
                    DirectoryOnly(home);
                    DirectoryOnly(parent);
                    var folder = Path.Combine(parent, "v" + ReleaseData.Version + "-" + ReleaseData.Hash.Substring(0, 10));
                    if (!Directory.Exists(folder))
                    {
                        var draft = Path.Combine(parent, ".stage-" + Guid.NewGuid().ToString("N"));
                        DirectoryOnly(draft);
                        try
                        {
                            CheckOrWrite(archive, draft, true);
                            CheckOrWrite(archive, draft, false);
                            Directory.Move(draft, folder);
                        }
                        catch
                        {
                            // Preserve partial files for inspection. Never delete an unknown tree.
                            throw new IOException("无法准备本地程序，请检查磁盘空间和目录权限。\n" + draft);
                        }
                    }
                    DirectoryOnly(folder);
                    CheckOrWrite(archive, folder, false);
                    return folder;
                }
            }
        }

        static string Arg(string input)
        {
            if (String.IsNullOrWhiteSpace(input) || input.IndexOfAny(new[]{'"','\r','\n','\0'}) >= 0 ||
                input.StartsWith("-") || input.EndsWith("\\"))
                throw new ArgumentException("请检查工作区路径和角色目录名。");
            return "\"" + input + "\"";
        }

        internal static Dictionary<string, object> Run(string folder, string target, string role,
                                                       int provider, bool update, bool preview,
                                                       bool migrate, string reviewedPlan)
        {
            target = target.Trim().TrimEnd('\\', '/');
            if (target.Length < 4 || target[1] != ':' || (target[2] != '\\' && target[2] != '/'))
                throw new ArgumentException("工作区需要完整的本地文件夹路径，请点击「浏览」选择。");
            target = Path.GetFullPath(target);
            var exe = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            var args = "-NoProfile -NonInteractive -File " + Arg(Path.Combine(folder, "install.ps1")) +
                       " -Report -Target " + Arg(target);
            if (role.Length > 0) args += " -DataDir " + Arg(role);
            if (provider > 0) args += " -QQBackend " + (provider == 1 ? "napcat" : "snowluma");
            if (update) args += " -Force";
            if (migrate) args += " -CopyLegacySettings";
            if (preview) args += " -WhatIf";
            else
            {
                if (String.IsNullOrEmpty(reviewedPlan)) throw new InvalidOperationException("请先检查安装计划。");
                args += " -ExpectedPlan " + Arg(reviewedPlan);
            }
            var options = new ProcessStartInfo(exe, args) {
                WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            using (var p = Process.Start(options))
            {
                var output = p.StandardOutput.ReadToEndAsync();
                var error = p.StandardError.ReadToEndAsync();
                p.WaitForExit();
                string detail = error.Result.Trim();
                if (p.ExitCode != 0)
                {
                    var reason = detail.Split('\n')[0].Trim();
                    if (detail.Contains("UnauthorizedAccess") || detail.Contains("PSSecurityException"))
                        reason = "Windows 阻止了脚本运行，请检查执行策略和来源，或联系设备管理员。";
                    else if (detail.Contains("plan changed"))
                        reason = "安装计划发生变化，请重新检查后再安装。";
                    else if (detail.Contains("Invalid project configuration"))
                        reason = "配置文件不是有效的 JSON 对象。请修复后重试，或取消复制早期配置。";
                    else if (detail.Contains("without project.json"))
                        reason = "找到了原程序，但缺少项目配置。请填入原来的角色目录名再试。";
                    else if (detail.Contains("backend selection"))
                        reason = "已有项目请选「保留原设置」，更换后端需在部署后单独进行。";
                    else if (detail.Contains("DataDir differs"))
                        reason = "角色目录与原配置不一致。请留空，沿用项目设置。";
                    else if (detail.Contains("single folder name"))
                        reason = "角色目录只能填一个文件夹名，不能是路径、系统保留名或程序目录。";
                    else if (detail.Contains("link or junction"))
                        reason = "检测到链接或目录联接，安装已中止。请选择普通本地文件夹。";
                    throw new IOException(reason.Length == 0 ? "请检查工作区权限、文件占用和可用空间。" : reason);
                }
                var result = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output.Result.Trim());
                if (!ReleaseData.Version.Equals(result["version"]) || preview != (bool)result["preview"])
                    throw new InvalidDataException("未能确认本次操作。请先核对目录，不要重复安装。");
                return result;
            }
        }
    }

    internal sealed class Wizard : Form
    {
        readonly Color ink = Color.FromArgb(24, 46, 59);
        readonly Color teal = Color.FromArgb(13, 111, 107);
        readonly Color muted = Color.FromArgb(73, 97, 108);
        readonly TextBox workspace = new TextBox(), role = new TextBox();
        readonly ComboBox backend = new ComboBox();
        readonly CheckBox update = new CheckBox(), migrate = new CheckBox();
        readonly Button choose = new Button(), preview = new Button(), install = new Button();
        readonly Button copy = new Button(), open = new Button();
        readonly Label heading, message;
        bool busy, ready;
        string source, plan;
        public Wizard()
        {
            Text = "dsh-lanya  ·  Windows 安装向导";
            Font = new Font("Microsoft YaHei UI", 10f);
            StartPosition = FormStartPosition.CenterScreen;
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            BackColor = Color.White;
            ForeColor = ink;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            AutoScroll = true;
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(656, 544);
            var band = new Panel { BackColor = ink };
            Place(band, 0, 0, 656, 96);
            var logo = new PictureBox { SizeMode = PictureBoxSizeMode.Zoom };
            using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png"))
            using (var image = Image.FromStream(s)) logo.Image = new Bitmap(image);
            logo.SetBounds(28, 19, 58, 58);
            band.Controls.Add(logo);
            Caption("dsh-lanya", 103, 12, 310, 40, Color.White, 20, true, band);
            Caption("QQ 角色集成包  /  DeepSeek Harness", 105, 52, 400, 26,
                    Color.FromArgb(183, 221, 219), 10, false, band);
            Caption("v" + ReleaseData.Version, 458, 26, 166, 35,
                    Color.FromArgb(151, 236, 207), 13, true, band).TextAlign = ContentAlignment.MiddleRight;

            Caption("工作区", 30, 112, 110, 24, ink, 10, true);
            Caption("新建独立目录，升级时选原工作区。", 128, 112, 495, 24, muted, 9);
            workspace.AccessibleName = "工作区路径";
            workspace.Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "qq-character-work");
            Place(workspace, 30, 144, 497, 32);
            ActionButton(choose, "浏览…", 538, 140, 87, false);
            choose.Click += delegate {
                using (var dialog = new FolderBrowserDialog { Description = "请选择 DSH 工作区根目录" })
                {
                    if (Directory.Exists(workspace.Text)) dialog.SelectedPath = workspace.Text;
                    if (dialog.ShowDialog(this) == DialogResult.OK) workspace.Text = dialog.SelectedPath;
                }
            };

            Caption("角色目录名", 30, 187, 115, 24, ink, 10, true);
            Caption("可留空", 145, 187, 120, 24, muted, 9);
            Caption("QQ 接入", 342, 187, 220, 24, ink, 10, true);
            role.AccessibleName = "角色目录名";
            Place(role, 30, 218, 286, 32);
            backend.AccessibleName = "QQ 接入";
            backend.DropDownStyle = ComboBoxStyle.DropDownList;
            backend.Items.AddRange(new object[]{"保留原设置  /  新装用 NapCatQQ", "NapCatQQ", "SnowLuma"});
            backend.SelectedIndex = 0;
            Place(backend, 342, 217, 283, 32);
            update.Text = "更新已有程序文件，保留配置与个人资料";
            update.ForeColor = ink;
            Place(update, 30, 257, 304, 30);
            migrate.Text = "复制早期配置，保留原件";
            migrate.Visible = false;
            Place(migrate, 342, 257, 284, 30);
            var panel = new Panel { BackColor = Color.FromArgb(238, 247, 246) };
            Place(panel, 30, 301, 595, 107);
            heading = Caption("", 15, 8, 565, 25, teal, 10, true, panel);
            message = Caption("", 15, 35, 564, 65, ink, 9.25f, false, panel);
            message.TextAlign = ContentAlignment.TopLeft;

            ActionButton(open, "查看程序目录", 30, 421, 141, false);
            ActionButton(copy, "复制插件命令", 180, 421, 134, false);
            ActionButton(preview, "检查安装", 361, 421, 122, false);
            ActionButton(install, "开始安装", 493, 421, 132, true);
            Caption("Windows 10 / 11     ·     PowerShell 5.1     ·     Node.js 22.13+     ·     Python 3.10+", 30, 473, 602, 24, muted, 9);
            Caption("请先核对安装包来源和 SHA-256。向导不会登录 QQ、替换 DSH 插件或重启服务。", 30, 498, 604, 23, muted, 9);
            Change(null, EventArgs.Empty);
            workspace.TextChanged += Change;
            role.TextChanged += Change;
            backend.SelectedIndexChanged += Change;
            update.CheckedChanged += Change;
            migrate.CheckedChanged += Change;
            preview.Click += async delegate { await Execute(true); };
            install.Click += async delegate { await Execute(false); };
            open.Click += delegate {
                try { Process.Start(new ProcessStartInfo(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe"), "\"" + source + "\"") { UseShellExecute = true }); }
                catch { Status("程序目录", source, false); }
            };
            copy.Click += delegate {
                try
                {
                    var cli = FindCli();
                    if (cli == null)
                    {
                        using (var picker = new OpenFileDialog {
                            Title = "选择 DSH 安装目录中的 resources / runtime / cli / bin / dsh.cmd",
                            Filter = "DSH 命令行 (dsh.cmd, dsh.exe)|dsh.cmd;dsh.exe",
                            CheckFileExists = true, Multiselect = false, RestoreDirectory = true })
                        {
                            if (picker.ShowDialog(this) != DialogResult.OK)
                            {
                                Status("尚未复制命令", "请选择 DSH 安装目录里的 resources\\runtime\\cli\\bin\\dsh.cmd，也可查看 docs/INSTALL.md 手动接入。", false);
                                return;
                            }
                            cli = picker.FileName;
                        }
                    }
                    Clipboard.SetText(PluginCommand(cli, source));
                    Status("插件命令已复制", "请先核对 profile 名称，再在 PowerShell 中执行。按 docs/INSTALL.md 配置工作区、身份和后端。", false);
                }
                catch (ArgumentException ex) { Status("未能复制", ex.Message, true); }
                catch { Status("未能复制", "请打开程序目录，查看 docs/INSTALL.md。", true); }
            };
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
            ResumeLayout(true);
        }

        // Never run a selected executable or modify a profile. The user
        // reviews the exact absolute paths in PowerShell before applying.
        static string FindCli()
        {
            foreach (string part in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            {
                string folder = part.Trim().Trim('"');
                if (folder.Length < 3 || folder[1] != ':' || folder[2] != '\\') continue;
                foreach (var name in new[]{"dsh.cmd", "dsh.exe"})
                {
                    string candidate = Path.Combine(folder, name);
                    if (File.Exists(candidate)) return Path.GetFullPath(candidate);
                }
            }
            return null;
        }

        internal static string PluginCommand(string cli, string package)
        {
            string file = Path.GetFileName(cli).ToLowerInvariant();
            if (file != "dsh.cmd" && file != "dsh.exe") throw new ArgumentException("请选择 DSH 命令行。");
            if ((cli + package).IndexOfAny(new[]{'\r', '\n', '%', '&', '|', '<', '>', '^', '"', '!'}) >= 0)
                throw new ArgumentException("路径包含命令行特殊字符，请参考安装手册。");
            return "& '" + cli.Replace("'", "''") + "' plugin --profile desktop add 'link:" +
                   package.Replace("'", "''") + "'";
        }

        void Place(Control c, int x, int y, int width, int height)
        {
            c.SetBounds(x, y, width, height);
            Controls.Add(c);
        }
        Label Caption(string text, int x, int y, int w, int h, Color color, float size,
                      bool bold = false, Control parent = null)
        {
            var l = new Label { Text = text, UseMnemonic = false, ForeColor = color,
                TextAlign = ContentAlignment.MiddleLeft, AutoEllipsis = true,
                Font = new Font(Font.FontFamily, size, bold ? FontStyle.Bold : FontStyle.Regular) };
            l.SetBounds(x, y, w, h);
            (parent ?? this).Controls.Add(l);
            return l;
        }
        void ActionButton(Button b, string title, int x, int y, int w, bool primary)
        {
            b.Text = title;
            b.FlatStyle = FlatStyle.Flat;
            b.ForeColor = primary ? Color.White : ink;
            b.BackColor = primary ? teal : Color.White;
            b.FlatAppearance.BorderColor = primary ? teal : Color.FromArgb(188, 206, 211);
            b.Cursor = Cursors.Hand;
            Place(b, x, y, w, 38);
        }
        void Status(string title, string text, bool failure)
        {
            heading.Text = title;
            heading.ForeColor = failure ? Color.FromArgb(151, 63, 47) : teal;
            message.Text = text;
        }
        void Change(object sender, EventArgs e)
        {
            ready = false;
            plan = null;
            if (sender == workspace || sender == role)
            {
                migrate.Checked = false;
                migrate.Visible = false;
            }
            open.Visible = copy.Visible = false;
            EnableForm();
            Status("01    先确认安装位置", "检查时会把已校验的程序包保存到本机应用目录，不会写入工作区。\n角色目录留空时，新装使用 character，升级时沿用原设置。", false);
        }
        void EnableForm()
        {
            workspace.Enabled = role.Enabled = backend.Enabled = choose.Enabled = update.Enabled = migrate.Enabled = preview.Enabled = !busy;
            install.Enabled = ready && !busy;
            install.BackColor = install.Enabled ? teal : Color.FromArgb(220, 229, 231);
            install.FlatAppearance.BorderColor = install.BackColor;
            UseWaitCursor = busy;
        }

        async Task Execute(bool check)
        {
            if (busy || (!check && !ready)) return;
            busy = true;
            ready = false;
            EnableForm();
            open.Visible = copy.Visible = false;
            string target = workspace.Text, roleName = role.Text.Trim();
            int provider = backend.SelectedIndex;
            bool replace = update.Checked, copySettings = migrate.Checked;
            Status(check ? "正在检查" : "正在安装", "正在核对程序和工作区。请稍候，完成前请保留这个窗口。", false);
            try
            {
                var result = await Task.Run(() => {
                    source = Package.Prepare(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData));
                    return Package.Run(source, target, roleName, provider, replace, check, copySettings, plan);
                });
                string counts = String.Format("新增 {0}　更新 {1}　未变化 {2}　保护 {3}　跳过 {4}",
                    result["created"], result["updated"], result["unchanged"], result["protected"], result["skipped"]);
                if (check)
                {
                    bool skipped = (int)result["skipped"] > 0;
                    bool legacy = (int)result["legacy"] > 0;
                    migrate.Visible = legacy;
                    if (!legacy && copySettings) { migrate.Checked = false; Change(null, EventArgs.Empty); return; }
                    ready = !skipped;
                    plan = (string)result["plan"];
                    Status(skipped ? "有程序需要更新" : "02    确认计划后开始安装", counts + "\n" +
                        (skipped ? "请先备份工作区，勾选更新后重新检查。" + (legacy ? " 可选择复制早期配置。" : "") :
                        legacy && !copySettings ? "发现早期配置，部分组件需要新文件名。可勾选复制配置后重新检查。" :
                        legacy ? "将按新文件名复制配置，原件不变。请先备份工作区。" :
                        "角色目录为 " + result["role"] + "。请确认安装位置并备份已有工作区。"), skipped);
                }
                else
                {
                    migrate.Visible = false;
                    migrate.Checked = false;
                    Status("03    配套程序已安装", counts + "\n" +
                        ((int)result["legacy"] > 0 && !copySettings
                         ? "早期配置仍需迁移。请保留程序目录，按 docs/INSTALL.md 继续。"
                         : "请保留程序目录。接下来核对插件命令，按 docs/INSTALL.md 配置 DSH 和 QQ。"), false);
                    open.Visible = copy.Visible = true;
                }
            }
            catch (Exception ex) { Status(check ? "检查未通过" : "安装未完成，请检查工作区", ex.Message, true); }
            finally { busy = false; EnableForm(); }
        }
    }

    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length == 1 && args[0] == "--verify")
            {
                try { Package.Prepare(null); return 0; }
                catch { return 1; }
            }
            if (args.Length != 0) return 2;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new Wizard());
            return 0;
        }
    }
}
