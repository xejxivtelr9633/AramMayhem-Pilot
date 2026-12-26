using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace AramMayhem
{
    // No network requests during extraction. Only an explicit user choice can
    // start a first-time download. Data is independent of the versioned program.
    internal static class DataSetup
    {
        internal static readonly string Folder = Path.Combine(RuntimeFiles.Profile, "data");
        private static readonly string Database = Path.Combine(Folder, "cache", "normalized_db.json");

        private static int Acquire(IProgress<string> progress, CancellationToken token)
        {
            var info = new ProcessStartInfo {
                FileName = Path.Combine(RuntimeFiles.Root, "runtime", "python.exe"),
                Arguments = "-B -X utf8 -m backend.prepare_data --accept-data-terms",
                WorkingDirectory = RuntimeFiles.Root,
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false)
            };
            info.EnvironmentVariables["ARAM_MAYHEM_HOME"] = RuntimeFiles.Profile;
            info.EnvironmentVariables["ARAM_MAYHEM_DATA"] = Folder;
            using (var child = new Process { StartInfo = info })
            {
                child.OutputDataReceived += delegate(object sender, DataReceivedEventArgs args) {
                    if (!String.IsNullOrEmpty(args.Data)) progress.Report(args.Data);
                };
                child.ErrorDataReceived += delegate { };
                token.ThrowIfCancellationRequested();
                if (!child.Start()) return 1;
                try
                {
                    child.BeginOutputReadLine();
                    child.BeginErrorReadLine();
                    var clock = Stopwatch.StartNew();
                    while (!child.WaitForExit(200))
                    {
                        token.ThrowIfCancellationRequested();
                        if (clock.Elapsed > TimeSpan.FromMinutes(12)) return 1;
                    }
                    child.WaitForExit();
                    return child.ExitCode;
                }
                finally
                {
                    try { if (!child.HasExited) child.Kill(); }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                }
            }
        }

        internal static async Task<bool> EnsureAsync(
            Form host, IProgress<string> progress, CancellationToken token)
        {
            if (File.Exists(Database)) return true;
            if (Program.SelfTest) return false;
            const string details =
                "原创代码采用 MITNC-1.1（MIT + No Capture）。未被第 2 条排除的使用者可依约商用。\n" +
                "对局统计和游戏图标需单独下载，适用各自的授权条件。准备完成后可离线使用。\n\n" +
                "统计取自 github.com/czgreat/aramhex-data（CC BY-NC 4.0，" +
                "仅限非商业使用），在本机筛选、合并并生成索引。\n" +
                "统计下载失败时会尝试第三方 GH-Proxy（gh-proxy.org）和 GitHub 官方接口。\n" +
                "静态字典与图标由 CommunityDragon 提供，权利归 Riot Games 等权利人所有。" +
                "本项目独立开发，未经官方认可。下载会连接上述服务，不会发送对局或截图。\n" +
                "正式模式默认每天向 GitHub 检查一次程序版本，可在「设置」中关闭。\n\n" +
                "确认有权按上述条件使用并联网准备资料？\n" +
                "选「是」下载，选「否」查看本地授权说明，选「取消」退出。";
            while (true)
            {
                token.ThrowIfCancellationRequested();
                var choice = MessageBox.Show(host, details, "首次准备 · 数据来源与使用条件",
                    MessageBoxButtons.YesNoCancel, MessageBoxIcon.Information, MessageBoxDefaultButton.Button3);
                if (choice == DialogResult.Cancel) return false;
                if (choice == DialogResult.No)
                {
                    string notices = File.ReadAllText(Path.Combine(RuntimeFiles.Root, "THIRD_PARTY.md"))
                        + "\n\n项目许可原文\n\n" + File.ReadAllText(Path.Combine(RuntimeFiles.Root, "LICENSE"));
                    using (var dialog = new Form { Text = "第三方授权说明与项目许可", Width = 720,
                        Height = 520, StartPosition = FormStartPosition.CenterParent })
                    {
                        dialog.Controls.Add(new TextBox { Dock = DockStyle.Fill, Multiline = true,
                            ScrollBars = ScrollBars.Vertical, ReadOnly = true,
                            Text = notices.Replace("\r\n", "\n").Replace("\n", "\r\n") });
                        dialog.ShowDialog(host);
                    }
                    continue;
                }
                int result = await Task.Run(() => Acquire(progress, token), token);
                token.ThrowIfCancellationRequested();
                if (result == 2 && File.Exists(Database))
                    MessageBox.Show(host, "部分图标尚未下载，识别可能不完整。可先手动搜索，稍后点击「同步数据」补齐。",
                        "图标准备提示", MessageBoxButtons.OK, MessageBoxIcon.Information);
                if ((result == 0 || result == 2) && File.Exists(Database)) return true;
                if (MessageBox.Show(host,
                    "资料准备失败。请检查 GitHub、GH-Proxy、CommunityDragon 的连接和本机写入权限。\n" +
                    "也可以按说明将已合法取得的资料放入以下目录后重新打开助手。\n" + Folder,
                    "未能准备资料", MessageBoxButtons.RetryCancel,
                    MessageBoxIcon.Warning) != DialogResult.Retry) return false;
            }
        }
    }
}
