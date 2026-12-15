// SPDX-License-Identifier: GPL-3.0-only
// Only compiled into the disposable integration test binary, never into Cleanup.exe.
using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

namespace OlkCleanup
{
    internal static class Fixture
    {
        [STAThread]
        public static int Main(string[] args)
        {
            var root = new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory);
            if (!root.Name.StartsWith("olk-cleanup-fixture-", StringComparison.Ordinal)
                || !File.Exists(Path.Combine(root.FullName, "test-fixture.marker"))) return 2;
            var storage = new Storage(Path.Combine(root.FullName, "FakeUser"),
                                      Path.Combine(root.FullName, "FakePackage"));
            try
            {
                var plan = storage.Scan(true, false);
                if (args[0] == "preview" || args[0] == "preview-zh")
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (var form = new Window(storage, new Monitor(0)))
                    {
                        form.ShowInTaskbar = false;
                        form.Opacity = 0;
                        form.Show();
                        if (args[0] == "preview-zh")
                        {
                            foreach (Control control in form.Controls)
                                if (control is ComboBox) ((ComboBox)control).SelectedIndex = 1;
                            if (!form.Text.Contains("清理工具")) return 4;
                        }
                        else if (!form.Text.Contains("Cleanup")) return 4;
                        using (var picture = new Bitmap(form.Width,form.Height))
                        {
                            form.DrawToBitmap(picture, new Rectangle(Point.Empty,form.Size));
                            picture.Save(Path.Combine(root.FullName,"preview.png"));
                        }
                        form.Close();
                    }
                    return 0;
                }
                if (args[0] == "race")
                    File.Copy(Path.Combine(storage.Data,"meter.sqlite3"),
                              Path.Combine(storage.Data,"backups","meter-20300101-120000-999999.sqlite3"));
                if (args[0] == "locked")
                {
                    using (File.Open(Path.Combine(storage.Data,"meter.sqlite3"), FileMode.Open,
                                     FileAccess.Read, FileShare.None)) storage.Clean(plan, true);
                    return 0;
                }
                int port = Convert.ToInt32(args[1]);
                if (port < 20000 || port > 65535) return 3;
                using (new Monitor(port).StopAndReserve())
                {
                    var result = storage.Clean(plan, args[0] != "keep");
                    Console.WriteLine("removed=" + result.Files.Count + " skipped=" + result.Skipped.Count);
                }
                return 0;
            }
            catch (Exception e)
            {
                Console.WriteLine(e.GetType().Name);
                return 10;
            }
        }
    }
}
