// SPDX-License-Identifier: GPL-3.0-only
using System;
using System.ComponentModel;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[assembly: AssemblyTitle("Traffic Meter Cleanup")]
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
                MessageBox.Show(e.Message, Locale.Get("cleanup.start"), MessageBoxButtons.OK, MessageBoxIcon.Error);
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
        private readonly ComboBox language;
        private readonly Dictionary<Control, string> labels = new Dictionary<Control, string>();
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
            Text = Locale.Get("cleanup.title");
            Font = new Font("Microsoft YaHei UI", 9.5f);
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;

            TextAt("cleanup.heading", 26, 15, 365, 40, 17, Ink, true);
            TextAt("cleanup.help", 27, 53, 520, 42, 9f, Muted, false);
            language = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList,
                Bounds = new Rectangle(413, 23, 127, 32), AccessibleName = "Language" };
            language.Items.AddRange(new object[] { "English", Locale.Get("page.chinese") });
            language.SelectedIndex = 0;
            Controls.Add(language);
            var band = new Panel { Bounds = new Rectangle(27, 99, 514, 65), BackColor = Color.FromArgb(231, 246, 241) };
            Controls.Add(band);
            var caption = TextAt("cleanup.size", 16, 13, 130, 38, 10.5f, Green, true);
            band.Controls.Add(caption);
            total = TextAt("", 160, 9, 336, 46, 17, Green, true);
            total.TextAlign = ContentAlignment.MiddleRight;
            band.Controls.Add(total);
            database = Row(174, "cleanup.database");
            cache = Row(215, "cleanup.cache");
            backup = Row(256, "");
            include = new CheckBox { Text = Locale.Get("cleanup.include"), Checked = true, ForeColor = Ink,
                Bounds = new Rectangle(31, 259, 309, 35), AutoSize = false, TabIndex = 1 };
            Controls.Add(include);
            include.BringToFront();
            labels.Add(include, "cleanup.include");
            include.CheckedChanged += delegate { UpdateAmount(); };

            var path = TextAt(storage.Data, 31, 307, 506, 26, 9, Muted, false);
            path.AutoEllipsis = true;
            message = TextAt("", 31, 336, 506, 72, 9.5f, Muted, false);
            message.TextAlign = ContentAlignment.TopLeft;
            refresh = MakeButton("cleanup.refresh", 28, 105, false);
            cancel = MakeButton("cleanup.close", 305, 94, false);
            remove = MakeButton("cleanup.remove", 410, 130, true);
            cancel.DialogResult = DialogResult.Cancel;
            CancelButton = cancel;
            refresh.Click += delegate { Preview(); };
            remove.Click += delegate { Confirm(); };
            language.SelectedIndexChanged += delegate {
                Locale.Select(language.SelectedIndex == 1 ? "zh-CN" : "en");
                var chinese = Locale.Get("page.chinese");
                if ((string)language.Items[1] != chinese) language.Items[1] = chinese;
                language.AccessibleName = Locale.Get("page.language");
                Text = Locale.Get("cleanup.title");
                foreach (var label in labels) label.Key.Text = Locale.Get(label.Value);
                Preview();
            };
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
            if (value.StartsWith("cleanup.", StringComparison.Ordinal))
            {
                labels.Add(label, value);
                label.Text = Locale.Get(value);
            }
            Controls.Add(label);
            return label;
        }

        private Label Row(int y, string text)
        {
            if (text != "") TextAt(text, 31, y, 303, 41, 9.5f, Ink, false);
            var value = TextAt("", 340, y, 195, 41, 9f, Muted, false);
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
            labels.Add(b, text);
            b.Text = Locale.Get(text);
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
            int count = plan.Files.Count(f => f.Kind == kind);
            return count + Locale.Get(count == 1 ? "cleanup.file" : "cleanup.files") + "  ·  " + Bytes(plan.Size(kind));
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
                total.Text = Locale.Get("cleanup.scanError");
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
                ? Locale.Get("cleanup.explain")
                    + (include.Checked && include.Enabled ? Locale.Get("cleanup.keep") : Locale.Get("cleanup.other"))
                : (plan.Skipped.Count > 0 ? Locale.Get("cleanup.logs") : Locale.Get("cleanup.empty"));
        }

        private void Confirm()
        {
            bool backups = include.Checked;
            Plan reviewed = plan;
            string warning = Locale.Get("cleanup.confirm") + "\n\n"
                + "• " + Locale.Get("cleanup.confirmData") + "\n• " + Locale.Get("cleanup.confirmCache") + "\n"
                + (backups && include.Enabled ? "• " + Locale.Get("cleanup.confirmBackups") + "\n" : "")
                + "\n" + storage.Data + "\n\n" + Locale.Get("cleanup.caution") + "\n" + Locale.Get("cleanup.safe");
            if (MessageBox.Show(this, warning, Locale.Get("cleanup.caption"), MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;

            running = true;
            remove.Enabled = refresh.Enabled = include.Enabled = cancel.Enabled = language.Enabled = false;
            message.ForeColor = Green;
            message.Text = Locale.Get("cleanup.wait");
            var worker = new BackgroundWorker();
            worker.DoWork += delegate(object sender, DoWorkEventArgs e) {
                using (monitor.StopAndReserve()) e.Result = storage.Clean(reviewed, backups);
            };
            worker.RunWorkerCompleted += delegate(object sender, RunWorkerCompletedEventArgs e) {
                running = false;
                refresh.Enabled = cancel.Enabled = language.Enabled = true;
                Preview();
                if (e.Error != null)
                {
                    message.ForeColor = Red;
                    message.Text = Locale.Get("cleanup.check");
                    MessageBox.Show(this, e.Error.Message, Locale.Get("cleanup.incomplete"), MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
                else
                {
                    var result = (Plan)e.Result;
                    message.ForeColor = result.Skipped.Count > 0 ? Red : Green;
                    message.Text = Locale.Get("cleanup.deleted").Replace("{count}", result.Files.Count.ToString())
                        + (!backups ? Locale.Get("cleanup.retained") : "")
                        + (result.Skipped.Count > 0 ? Locale.Get("cleanup.skipped") : Locale.Get("cleanup.done"));
                }
                worker.Dispose();
            };
            worker.RunWorkerAsync();
        }
    }
}
