using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace AramMayhem
{
    // The single-file editions share one versioned payload and a stable user profile.
    // The folder edition loads the adjacent files and leaves its settings portable.
    internal static class RuntimeFiles
    {
        internal static readonly string UserRoot = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AramMayhem-Pilot");
        internal static readonly string ExeFolder = AppDomain.CurrentDomain.BaseDirectory;
        internal static readonly bool Bundled = !String.IsNullOrEmpty(BuildStamp.ArchiveHash);
        internal static readonly string Profile = Bundled ? UserRoot : ExeFolder;
        internal static readonly string Identity = ShortId(Profile.ToUpperInvariant());
        internal static string Root { get; private set; }

        private static string Hex(byte[] bytes)
        {
            return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }

        private static string ShortId(string value)
        {
            using (SHA256 hash = SHA256.Create())
                return Hex(hash.ComputeHash(Encoding.UTF8.GetBytes(value))).Substring(0, 16);
        }

        private static bool Complete(string folder)
        {
            foreach (string file in new [] {
                @"runtime\python.exe", @"runtime\python314._pth", @"backend\main.py",
                @"pyproject.toml", @"backend\updates.py", @"web\updates.js",
                @"backend\upgrade.py", @"backend\upgrade_worker.py",
                @"web\index.html", @"web\app.js", @"backend\prepare_data.py",
                @"LICENSE", @"THIRD_PARTY.md", @"PRIVACY.md",
                @"config\settings.json", @"desktop\WebView2Loader.dll"
            })
                if (!File.Exists(Path.Combine(folder, file))) return false;
            return true;
        }

        private static void Extract(string destination, IProgress<string> progress, CancellationToken token)
        {
            const string prefix = "aram-mayhem-pilot/";
            string stage = destination + ".partial-" + Guid.NewGuid().ToString("N");
            string basePath = Path.GetFullPath(stage) + Path.DirectorySeparatorChar;
            using (Stream source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Pilot.Payload"))
            {
                if (source == null) throw new InvalidDataException();
                progress.Report("首次启动，正在校验离线组件…");
                using (SHA256 hash = SHA256.Create())
                    if (Hex(hash.ComputeHash(source)) != BuildStamp.ArchiveHash)
                        throw new InvalidDataException();
                source.Position = 0;
                using (ZipArchive archive = new ZipArchive(source, ZipArchiveMode.Read))
                {
                    Directory.CreateDirectory(stage);
                    int count = 0, last = -1;
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        token.ThrowIfCancellationRequested();
                        string name = entry.FullName;
                        if (!name.StartsWith(prefix, StringComparison.Ordinal) ||
                            name.Contains(":") || name.Contains("\\") || name.Contains("../"))
                            throw new InvalidDataException();
                        string relative = name.Substring(prefix.Length).Replace('/', Path.DirectorySeparatorChar);
                        string path = Path.GetFullPath(Path.Combine(stage, relative));
                        if (!path.StartsWith(basePath, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException();
                        if (!String.IsNullOrEmpty(entry.Name))
                        {
                            Directory.CreateDirectory(Path.GetDirectoryName(path));
                            using (Stream input = entry.Open())
                            using (Stream output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                                input.CopyTo(output);
                        }
                        int percent = 100 * (++count) / archive.Entries.Count;
                        if (percent != last)
                        {
                            progress.Report("首次启动，正在准备离线组件  " + percent + "%");
                            last = percent;
                        }
                    }
                }
            }
            if (!Complete(stage)) throw new InvalidDataException();
            File.WriteAllText(Path.Combine(stage, ".ready"), BuildStamp.ArchiveHash);
            Directory.Move(stage, destination);
        }

        private static void SeedSettings(string root)
        {
            Directory.CreateDirectory(Path.Combine(Profile, "config"));
            foreach (string name in new [] {
                @"config\settings.json", @"config\roi_profile.json", @"config\rules_tags.json", ".env.example"
            })
            {
                string target = Path.Combine(Profile, name);
                if (!File.Exists(target))
                    File.Copy(Path.Combine(root, name), target, false);
            }
        }

        internal static void Prepare(IProgress<string> progress, CancellationToken token)
        {
            if (!Bundled)
            {
                if (!Complete(ExeFolder)) throw new InvalidDataException();
                Root = ExeFolder;
                return;
            }
            string versions = Path.Combine(UserRoot, "versions");
            Directory.CreateDirectory(versions);
            string folder = Path.Combine(versions, BuildStamp.ArchiveHash.Substring(0, 16));
            using (Mutex guard = new Mutex(false, @"Local\AramMayhem-Setup-" + Identity))
            {
                bool held;
                try { held = guard.WaitOne(TimeSpan.FromMinutes(2)); }
                catch (AbandonedMutexException) { held = true; }
                if (!held) throw new TimeoutException();
                try
                {
                    token.ThrowIfCancellationRequested();
                    if (!Directory.Exists(folder))
                        Extract(folder, progress, token);
                    string marker = Path.Combine(folder, ".ready");
                    if (!Complete(folder) || !File.Exists(marker) ||
                        File.ReadAllText(marker) != BuildStamp.ArchiveHash)
                        throw new InvalidDataException();
                    SeedSettings(folder);
                    Root = folder;
                }
                finally { guard.ReleaseMutex(); }
            }
        }

        internal static Assembly ResolveWebView(object sender, ResolveEventArgs args)
        {
            string name = new AssemblyName(args.Name).Name;
            if (Root == null || (name != "Microsoft.Web.WebView2.Core" &&
                name != "Microsoft.Web.WebView2.WinForms")) return null;
            string path = Path.Combine(Root, "desktop", name + ".dll");
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        }
    }
}
