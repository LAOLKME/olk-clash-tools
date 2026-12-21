// SPDX-License-Identifier: GPL-3.0-only
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace OlkCleanup
{
    internal enum Kind { Database, Backup, Cache }

    internal sealed class Entry
    {
        internal string Path;
        internal long Size;
        internal Kind Kind;
    }

    internal sealed class Plan
    {
        internal readonly List<Entry> Files = new List<Entry>();
        internal readonly List<string> EmptyWhenDone = new List<string>();
        internal readonly List<string> Skipped = new List<string>();

        internal long Size(Kind kind)
        {
            return Files.Where(f => f.Kind == kind).Sum(f => f.Size);
        }
    }

    internal sealed class Storage
    {
        internal readonly string Data;
        internal readonly string Package;
        private static readonly Regex BackupName = new Regex(
            @"\Ameter-[0-9]{8}-[0-9]{6}-[0-9]{6}\.sqlite3\z");
        private static readonly Regex TempName = new Regex(@"\Atmp[a-z0-9_]{8}\z");
        private static readonly string[] Sidecars = { "-journal", "-shm", "-wal" };

        internal Storage(string localAppData, string package)
        {
            if (String.IsNullOrWhiteSpace(localAppData) || !Path.IsPathRooted(localAppData))
                throw new IOException(Locale.Get("cleanup.profile"));
            Data = Path.GetFullPath(Path.Combine(localAppData, "ClashTools"));
            Package = Path.GetFullPath(package);
        }

        // Check each path component. Never walk a junction/symlink into a different folder.
        private static bool ExistsSafely(string path, bool directory)
        {
            string full = Path.GetFullPath(path);
            if (full.StartsWith(@"\\", StringComparison.Ordinal))
                throw new IOException(Locale.Get("cleanup.network"));
            string root = Path.GetPathRoot(full);
            string cursor = root;
            try
            {
                foreach (string part in full.Substring(root.Length).Split(
                    new [] { Path.DirectorySeparatorChar }, StringSplitOptions.RemoveEmptyEntries))
                {
                    cursor = Path.Combine(cursor, part);
                    if ((File.GetAttributes(cursor) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException(Locale.Get("cleanup.link") + "\n" + cursor);
                }
                bool actual = (File.GetAttributes(full) & FileAttributes.Directory) != 0;
                if (actual != directory) throw new IOException(Locale.Get("cleanup.type") + "\n" + full);
                return true;
            }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
        }

        private static void Include(Plan plan, string path, Kind kind)
        {
            if (!ExistsSafely(path, false)) return;
            plan.Files.Add(new Entry { Path = path, Kind = kind, Size = new FileInfo(path).Length });
        }

        // A different program could use a similarly named folder. Verify our schema
        // after the monitor has closed and SQLite has checkpointed its WAL.
        private static bool IsMeterFile(string path)
        {
            using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.None))
            {
                byte[] bytes = new byte[65536];
                int count = file.Read(bytes, 0, bytes.Length);
                string header = Encoding.ASCII.GetString(bytes, 0, count);
                return header.StartsWith("SQLite format 3\0", StringComparison.Ordinal)
                    && header.Contains("CREATE TABLE usage") && header.Contains("CREATE TABLE days")
                    && header.Contains("CREATE TABLE prefs") && header.Contains("CREATE TABLE rates");
            }
        }

        private static void Database(Plan plan, string path, Kind kind, bool verify)
        {
            if (!ExistsSafely(path, false))
            {
                foreach (string suffix in Sidecars)
                    if (ExistsSafely(path + suffix, false)) plan.Skipped.Add(path + suffix);
                return;
            }
            if (verify && !IsMeterFile(path))
            {
                plan.Skipped.Add(path);
                return;
            }
            foreach (string suffix in Sidecars) Include(plan, path + suffix, kind);
            Include(plan, path, kind);
        }

        private static void Backups(Plan plan, string dir, bool verify, bool allowTemp)
        {
            if (!ExistsSafely(dir, true)) return;
            foreach (string item in Directory.GetFileSystemEntries(dir))
            {
                string name = Path.GetFileName(item);
                if (BackupName.IsMatch(name)) Database(plan, item, Kind.Backup, verify);
                else if (allowTemp && TempName.IsMatch(name)) Backups(plan, item, verify, false);
            }
            plan.EmptyWhenDone.Add(dir);
        }

        private void Cache(Plan plan, string module, string modules)
        {
            string dir = Path.Combine(Package, module, "__pycache__");
            if (!ExistsSafely(dir, true)) return;
            var names = new Regex(@"\A(?:" + modules + @")\.cpython-[0-9]+[a-z]*(?:\.opt-[12])?\.pyc\z");
            foreach (string item in Directory.GetFiles(dir))
                if (names.IsMatch(Path.GetFileName(item))) Include(plan, item, Kind.Cache);
            plan.EmptyWhenDone.Add(dir);
        }

        internal Plan Scan(bool backups, bool verify)
        {
            var plan = new Plan();
            if (ExistsSafely(Data, true))
            {
                Database(plan, Path.Combine(Data, "meter.sqlite3"), Kind.Database, verify);
                if (backups) Backups(plan, Path.Combine(Data, "backups"), verify, true);
                plan.EmptyWhenDone.Add(Data);
            }
            // Only the copy alongside an identifiable olk-clash-tools installation
            // is eligible. A standalone copy never searches other application folders.
            string index = Path.Combine(Package, "web", "index.html");
            if (File.Exists(index) && File.Exists(Path.Combine(Package, "app.pyw"))
                && File.Exists(Path.Combine(Package, "meter", "service.py"))
                && ExistsSafely(index, false) && File.ReadAllText(index).Contains("clash-tools-local-meter"))
            {
                Cache(plan, "", "app");
                Cache(plan, "meter", "__init__|model|pipe|service|tray|guard|i18n|egress|geo|extension");
                Cache(plan, "tests", "__init__|test_meter|test_storage|test_cleanup|test_guard|test_i18n|test_egress|test_extension");
            }
            return plan;
        }

        internal Plan Clean(Plan shown, bool backups)
        {
            var plan = Scan(backups, true);
            var reviewed = new HashSet<string>(shown.Files.Select(f => f.Path), StringComparer.OrdinalIgnoreCase);
            // An online database can change size and lose its WAL during a graceful exit.
            // New data/backup files must be previewed first.
            if (plan.Files.Any(f => !reviewed.Contains(f.Path)))
                throw new IOException(Locale.Get("cleanup.changed"));
            foreach (Entry item in plan.Files)
            {
                if (!ExistsSafely(item.Path, false)) continue;
                if ((File.GetAttributes(item.Path) & FileAttributes.ReadOnly) != 0)
                    throw new IOException(Locale.Get("cleanup.readonly") + "\n" + item.Path);
                using (File.Open(item.Path, FileMode.Open, FileAccess.Read, FileShare.None)) { }
            }
            foreach (Entry item in plan.Files)
                if (ExistsSafely(item.Path, false)) File.Delete(item.Path);
            foreach (string dir in plan.EmptyWhenDone)
            {
                if (!ExistsSafely(dir, true)) continue;
                if (!Directory.EnumerateFileSystemEntries(dir).Any())
                    Directory.Delete(dir, false);
                else if (!String.Equals(dir, Data, StringComparison.OrdinalIgnoreCase) ||
                         Directory.EnumerateFileSystemEntries(dir).Any(
                             p => backups || Path.GetFileName(p) != "backups"))
                    plan.Skipped.Add(dir);
            }
            return plan;
        }
    }
}
