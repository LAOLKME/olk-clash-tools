// SPDX-License-Identifier: GPL-3.0-only
using System;
using System.ComponentModel;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[assembly: AssemblyTitle("流量簿 · 清理工具")]
[assembly: AssemblyProduct("olk-clash-tools")]
[assembly: AssemblyVersion("1.0.0.0")]

namespace OlkCleanup
{
    internal static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        public static void Main()
        {
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try
            {
                var storage = new Storage(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                          AppDomain.CurrentDomain.BaseDirectory);
                Application.Run(new Window(storage, new Monitor(18761)));
            }
            catch (Exception e)
            {
                MessageBox.Show(e.Message, "流量簿 · 无法启动", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }
    }

    internal sealed class Window : Form
    {
        private static readonly Color Ink = Color.FromArgb(23, 44, 52);
        private static readonly Color Muted = Color.FromArgb(78, 100, 112);
        private static readonly Color Green = Color.FromArgb(8, 111, 96);
        private static readonly Color Red = Color.FromArgb(173, 56, 42);
        private readonly Storage storage;
        private readonly Monitor monitor;
        private readonly Label total, database, backup, cache, message;
        private readonly CheckBox include;
        private readonly Button remove, refresh, cancel;
        private Plan plan;
        private bool running;

        internal Window(Storage storage, Monitor monitor)
        {
            this.storage = storage;
            this.monitor = monitor;
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(568, 498);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            Text = "olk-clash-tools  ·  清理工具";
            Font = new Font("Microsoft YaHei UI", 9.5f);
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;

            TextAt("清理流量簿数据", 26, 17, 480, 39, 17, Ink, true);
            TextAt("保留程序文件和 Clash 配置。重新启动流量簿时会创建新的数据库。", 27, 59, 520, 26, 9.5f, Muted, false);
            var band = new Panel { Bounds = new Rectangle(27, 99, 514, 65), BackColor = Color.FromArgb(231, 246, 241) };
            Controls.Add(band);
            var caption = TextAt("预计清理", 16, 13, 130, 38, 10.5f, Green, true);
            band.Controls.Add(caption);
            total = TextAt("", 160, 9, 336, 46, 17, Green, true);
            total.TextAlign = ContentAlignment.MiddleRight;
            band.Controls.Add(total);
            database = Row(174, "统计数据库、设置和写入日志");
            cache = Row(215, "当前解压目录的 Python 缓存");
            backup = Row(256, "");
            include = new CheckBox { Text = "同时删除本地备份", Checked = true, ForeColor = Ink,
                Bounds = new Rectangle(31, 259, 309, 35), AutoSize = false, TabIndex = 1 };
            Controls.Add(include);
            include.BringToFront();
            include.CheckedChanged += delegate { UpdateAmount(); };

            var path = TextAt(storage.Data, 31, 307, 506, 26, 9, Muted, false);
            path.AutoEllipsis = true;
            message = TextAt("", 31, 336, 506, 72, 9.5f, Muted, false);
            message.TextAlign = ContentAlignment.TopLeft;
            refresh = MakeButton("重新扫描", 28, 105, false);
            cancel = MakeButton("关闭", 305, 94, false);
            remove = MakeButton("开始清理", 410, 130, true);
            cancel.DialogResult = DialogResult.Cancel;
            CancelButton = cancel;
            refresh.Click += delegate { Preview(); };
            remove.Click += delegate { Confirm(); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (running && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
            };
            ResumeLayout(false);
            Preview();
        }

        private Label TextAt(string value, int x, int y, int w, int h, float size, Color color, bool bold)
        {
            var label = new Label { Text = value, Bounds = new Rectangle(x,y,w,h), ForeColor = color,
                Font = new Font(Font.FontFamily, size, bold ? FontStyle.Bold : FontStyle.Regular),
                TextAlign = ContentAlignment.MiddleLeft, UseMnemonic = false, AutoSize = false };
            Controls.Add(label);
            return label;
        }

        private Label Row(int y, string text)
        {
            if (text != "") TextAt(text, 31, y, 336, 41, 10, Ink, false);
            var value = TextAt("", 373, y, 162, 41, 9.5f, Muted, false);
            value.TextAlign = ContentAlignment.MiddleRight;
            Controls.Add(new Panel { Bounds = new Rectangle(30,y+40,508,1), BackColor = Color.FromArgb(227,235,235) });
            return value;
        }

        private Button MakeButton(string text, int x, int width, bool danger)
        {
            var b = new Button { Text = text, Bounds = new Rectangle(x, 429, width, 41),
                FlatStyle = FlatStyle.Flat, BackColor = danger ? Red : Color.White, Cursor = Cursors.Hand,
                ForeColor = danger ? Color.White : Ink, UseVisualStyleBackColor = false };
            b.FlatAppearance.BorderColor = danger ? Red : Color.FromArgb(203,217,217);
            Controls.Add(b);
            return b;
        }

        private static string Bytes(long size)
        {
            string[] units = { "B", "KB", "MB", "GB", "TB" };
            int n = 0;
            double value = size;
            while (value >= 1000 && n < units.Length-1) { value /= 1000; n++; }
            return value.ToString("0.##") + " " + units[n];
        }

        private string Summary(Kind kind)
        {
            return plan.Files.Count(f => f.Kind == kind) + " 个文件   " + Bytes(plan.Size(kind));
        }

        private void Preview()
        {
            try
            {
                plan = storage.Scan(true, false);
                database.Text = Summary(Kind.Database);
                cache.Text = Summary(Kind.Cache);
                backup.Text = Summary(Kind.Backup);
                include.Enabled = plan.Files.Any(f => f.Kind == Kind.Backup);
                UpdateAmount();
            }
            catch (Exception e)
            {
                plan = null;
                total.Text = "无法扫描";
                database.Text = cache.Text = backup.Text = "—";
                remove.Enabled = include.Enabled = false;
                message.ForeColor = Red;
                message.Text = e.Message;
            }
        }

        private void UpdateAmount()
        {
            if (plan == null) return;
            var items = plan.Files.Where(f => include.Checked || f.Kind != Kind.Backup).ToList();
            total.Text = Bytes(items.Sum(f => f.Size));
            bool hasEmpty = plan.EmptyWhenDone.Any(d => Directory.Exists(d) &&
                !Directory.EnumerateFileSystemEntries(d).Any());
            remove.Enabled = !running && (items.Count > 0 || hasEmpty);
            message.ForeColor = Muted;
            message.Text = remove.Enabled
                ? "确认后会先退出流量簿，再永久删除选中的数据。所有使用同一账户的副本共享这些统计。"
                    + (include.Checked && include.Enabled ? "如需保留备份，请取消上方勾选。" : "其他文件会保留。")
                : (plan.Skipped.Count > 0 ? "发现孤立日志，未能核实来源，已保留。" : "没有需要清理的已选数据。");
        }

        private void Confirm()
        {
            bool backups = include.Checked;
            Plan reviewed = plan;
            string warning = "确定退出流量簿并永久删除以下内容吗？\n\n"
                + "• 当前账户的流量统计、提醒和倍率设置\n• 本解压目录的流量簿缓存\n"
                + (backups && include.Enabled ? "• 流量簿的本地备份\n" : "")
                + "\n" + storage.Data + "\n\n此操作无法撤销。不会删除程序或修改 Clash。";
            if (MessageBox.Show(this, warning, "确认清理", MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;

            running = true;
            remove.Enabled = refresh.Enabled = include.Enabled = cancel.Enabled = false;
            message.ForeColor = Green;
            message.Text = "正在等待流量簿正常退出并核对文件…";
            var worker = new BackgroundWorker();
            worker.DoWork += delegate(object sender, DoWorkEventArgs e) {
                using (monitor.StopAndReserve()) e.Result = storage.Clean(reviewed, backups);
            };
            worker.RunWorkerCompleted += delegate(object sender, RunWorkerCompletedEventArgs e) {
                running = false;
                refresh.Enabled = cancel.Enabled = true;
                Preview();
                if (e.Error != null)
                {
                    message.ForeColor = Red;
                    message.Text = "未完成清理。请检查提示并重新扫描。";
                    MessageBox.Show(this, e.Error.Message, "清理未完成", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
                else
                {
                    var result = (Plan)e.Result;
                    message.ForeColor = result.Skipped.Count > 0 ? Red : Green;
                    message.Text = "已删除 " + result.Files.Count + " 个文件。"
                        + (!backups ? "已保留本地备份。" : "")
                        + (result.Skipped.Count > 0 ? "未识别的文件和非空目录已保留。" : "清理完成，可关闭此窗口。");
                }
                worker.Dispose();
            };
            worker.RunWorkerAsync();
        }
    }
}
