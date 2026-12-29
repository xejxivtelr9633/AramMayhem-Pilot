using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace AramMayhem
{
    internal static class Program
    {
        internal const string Name = "海克斯大乱斗 · 战术助手";
        internal static bool Demo, SelfTest;
        internal static bool Updating;
        private static Guid trial;
        internal static int Port, Result;
        internal static readonly PilotServer Server = new PilotServer();
        internal static EventWaitHandle Activate;

        internal static void ConfirmUpdate()
        {
            if (!Updating) return;
            Updating = false;
            // Only acknowledge after both the service and the first WebView state loaded.
            string folder = Path.Combine(RuntimeFiles.ExeFolder, ".pilot-update-" + trial.ToString("N"));
            try
            {
                using (File.Open(Path.Combine(folder, "loaded"), FileMode.CreateNew)) { }
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        internal static void Open(string path)
        {
            try { Process.Start(new ProcessStartInfo(path) { UseShellExecute = true }); }
            catch (Exception) { MessageBox.Show("无法打开，请检查系统默认应用。", Name); }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
#if DEMO
            Demo = true;
#endif
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--mock") Demo = true;
                else if (args[i] == "--self-test") SelfTest = true;
                else if (args[i] == "--port" && i + 1 < args.Length &&
                    Int32.TryParse(args[++i], out Port) && Port >= 1024 && Port <= 65535) { }
                else
                {
                    MessageBox.Show("启动参数无效。可用 --mock 模拟对局，或用 --port 指定端口。", Name);
                    return 2;
                }
            }
            if (SelfTest) Result = 3;
            const string trialKey = "ARAM_MAYHEM_UPDATE_TRIAL";
            Updating = !SelfTest && !Demo && RuntimeFiles.Bundled &&
                Guid.TryParseExact(Environment.GetEnvironmentVariable(trialKey), "N", out trial);
            Environment.SetEnvironmentVariable(trialKey, null);
            string key = @"Local\AramMayhem-" + RuntimeFiles.Identity + (Demo ? "-Demo" : "-Live");
            if (SelfTest) key += "-Check";
            bool first;
            using (Activate = new EventWaitHandle(false, EventResetMode.AutoReset, key + "-Show"))
            using (Mutex instance = new Mutex(true, key, out first))
            {
                if (!first) { Activate.Set(); return SelfTest ? 4 : 0; }
                AppDomain.CurrentDomain.AssemblyResolve += RuntimeFiles.ResolveWebView;
                try
                {
                    using (MainWindow window = new MainWindow())
                        Application.Run(window);
                }
                catch (Exception)
                {
                    if (!SelfTest && !Updating)
                        MessageBox.Show("窗口未能启动。请检查运行文件是否完整。", Name,
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
                    Result = 1;
                }
                finally
                {
                    Server.Close();
                    instance.ReleaseMutex();
                }
            }
            return Result;
        }
    }

    internal sealed class MainWindow : Form
    {
        internal readonly WindowLayout LayoutSettings = new WindowLayout(RuntimeFiles.Profile, Program.Demo);
        private readonly CancellationTokenSource lifetime = new CancellationTokenSource();
        private readonly System.Windows.Forms.Timer activation = new System.Windows.Forms.Timer();
        private readonly MousePass mousePass = new MousePass();
        private MiniExpand expandButton;
        private CardScores cardScores;
        private readonly NotifyIcon restoreIcon = new NotifyIcon();
        internal event Action ExpandRequested;
        private readonly Panel cover = new Panel();
        private readonly Panel center = new Panel();
        private readonly Label status = new Label();
        private readonly ProgressBar dataProgress = new ProgressBar();
        private readonly Button folder = new Button();
        private readonly Button browser = new Button();
        private static readonly Version VersionInfo = typeof(MainWindow).Assembly.GetName().Version;
        private readonly string caption = Program.Name + " v" + VersionInfo.ToString(3) +
            (VersionInfo.Revision > 0 ? " 测试版 " + VersionInfo.Revision : "") +
            (Program.Demo ? "（演示版）" : "");
        private string address;
        private bool stopping;
        private Control panel;

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr handle, int attr, ref int value, int size);

        internal MainWindow()
        {
            Text = caption + " · 正在启动";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            restoreIcon.Icon = Icon;
            restoreIcon.Text = "海克斯大乱斗 · 点击展开主窗口";
            restoreIcon.MouseClick += delegate(object sender, MouseEventArgs e)
            {
                if (e.Button == MouseButtons.Left) ShowMain();
            };
            Activated += delegate
            {
                // A taskbar or Alt+Tab activation is an explicit way back in.
                if (!stopping && !cover.Visible && mousePass.Active && ExpandRequested != null)
                    ExpandRequested();
            };
            BackColor = Color.FromArgb(10, 16, 25);
            ForeColor = Color.White;
            Font = new Font("Microsoft YaHei UI", 10f);
            StartPosition = FormStartPosition.Manual;
            AutoScaleMode = AutoScaleMode.None;
            Rectangle saved = LayoutSettings.Saved();
            Screen display = saved.IsEmpty ? Screen.PrimaryScreen : Screen.FromRectangle(saved);
            if (!display.WorkingArea.IntersectsWith(saved)) display = Screen.PrimaryScreen;
            Rectangle work = display.WorkingArea;
            float scale;
            using (Graphics g = CreateGraphics()) scale = g.DpiX / 96.0f;
            MinimumSize = WindowLayout.Minimum(work);
            Bounds = WindowLayout.MainBounds(saved, display.Bounds, work, scale);
            // Keep the startup and repair controls accessible in a narrow saved window.
            float dpi = scale;
            scale = Math.Min(dpi, Math.Min((ClientSize.Width - 8) / 560f, (ClientSize.Height - 8) / 272f));
            scale = Math.Max(0.5f, scale);
            int dark = 1;
            try { DwmSetWindowAttribute(Handle, 20, ref dark, 4); }
            catch (DllNotFoundException) { }
            catch (EntryPointNotFoundException) { }
            cover.Dock = DockStyle.Fill;
            cover.Font = new Font("Microsoft YaHei UI", Math.Max(7f, 10f * scale / dpi));
            cover.BackColor = BackColor;
            Controls.Add(cover);
            center.Size = new Size((int)(560 * scale), (int)(272 * scale));
            cover.Controls.Add(center);
            cover.Resize += delegate { CenterCover(); };
            CenterCover();
            var mark = new PictureBox {
                Image = Icon.ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom,
                Size = new Size((int)(56 * scale), (int)(56 * scale)),
                Location = new Point((int)(252 * scale), 0)
            };
            center.Controls.Add(mark);
            center.Controls.Add(new Label {
                Text = "海克斯大乱斗", TextAlign = ContentAlignment.MiddleCenter,
                Font = new Font("Microsoft YaHei UI", Math.Max(9f, 18f * scale / dpi), FontStyle.Bold),
                Bounds = new Rectangle(0, (int)(66 * scale), center.Width, (int)(48 * scale))
            });
            status.Text = "正在启动战术助手…";
            status.ForeColor = Color.FromArgb(172, 196, 218);
            status.TextAlign = ContentAlignment.MiddleCenter;
            status.Bounds = new Rectangle(0, (int)(118 * scale), center.Width, (int)(60 * scale));
            center.Controls.Add(status);
            dataProgress.Bounds = new Rectangle((int)(105 * scale), (int)(182 * scale),
                (int)(350 * scale), (int)(8 * scale));
            dataProgress.Visible = false;
            center.Controls.Add(dataProgress);
            AddButton(folder, "打开配置目录", 125, scale);
            AddButton(browser, "在浏览器中打开", 287, scale);
            folder.Click += delegate { Program.Open(RuntimeFiles.Profile); };
            browser.Click += delegate { if (address != null) Program.Open(address); };
            activation.Interval = 200;
            activation.Tick += delegate
            {
                if (Program.Activate.WaitOne(0)) ShowMain();
            };
            activation.Start();
            Shown += Start;
        }

        private void ShowMain()
        {
            if (stopping || IsDisposed) return;
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            if (mousePass.Active && ExpandRequested != null) ExpandRequested();
            Show();
            BringToFront();
            Activate();
        }

        internal bool SetMousePass(bool enabled)
        {
            if (stopping || !IsHandleCreated) return false;
            if (!enabled && expandButton != null) expandButton.Clear();
            bool ok = mousePass.Set(Handle, enabled, Opacity);
            restoreIcon.Visible = mousePass.Active;
            return ok;
        }

        internal bool PlaceExpandButton(string message)
        {
            if (stopping || !mousePass.Active || LayoutSettings.BeforeCompact.IsEmpty) return false;
            if (expandButton == null || expandButton.IsDisposed)
                expandButton = new MiniExpand(this, ShowMain);
            return expandButton.Place(message);
        }

        private void ReceiveScores(string line)
        {
            if (stopping || !IsHandleCreated) return;
            int at = Environment.TickCount;
            try
            {
                BeginInvoke((Action)delegate
                {
                    if (stopping || IsDisposed || cover.Visible) return;
                    if (cardScores == null) cardScores = new CardScores(this);
                    cardScores.Receive(line, at);
                });
            }
            catch (InvalidOperationException) { }
        }

        private void CenterCover()
        {
            center.Location = new Point((cover.Width - center.Width) / 2, (cover.Height - center.Height) / 2);
        }

        private void AddButton(Button button, string text, int left, float scale)
        {
            button.Bounds = new Rectangle((int)(left * scale), (int)(198 * scale),
                (int)(148 * scale), (int)(40 * scale));
            button.Text = text;
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderColor = Color.FromArgb(42, 88, 87);
            button.BackColor = Color.FromArgb(22, 49, 53);
            button.ForeColor = Color.FromArgb(110, 232, 204);
            button.Cursor = Cursors.Hand;
            button.Visible = false;
            center.Controls.Add(button);
        }

        private void Problem(string message, int code)
        {
            if (stopping || IsDisposed) return;
            if (cardScores != null) cardScores.Clear();
            SetMousePass(false);
            Program.Result = code;
            Text = caption + " · 启动提示";
            cover.BringToFront();
            cover.Visible = true;
            dataProgress.Visible = false;
            status.Text = message;
            folder.Visible = Directory.Exists(RuntimeFiles.Profile);
            browser.Visible = address != null;
            if (Program.SelfTest || Program.Updating) Close();
        }

        private void ViewFailed()
        {
            Problem("无法显示内置面板，请检查 WebView2 运行环境。\n可在浏览器中继续使用，关闭本窗口将停止服务。", 12);
        }

        private async void Start(object sender, EventArgs args)
        {
            CancellationToken token = lifetime.Token;
            var report = new Progress<string>(delegate(string message)
            {
                if (stopping || address != null) return;
                status.Text = message;
                var match = System.Text.RegularExpressions.Regex.Match(message, @" · ([0-9]{1,3})%\z");
                dataProgress.Visible = match.Success;
                if (match.Success) dataProgress.Value = Math.Min(100, Int32.Parse(match.Groups[1].Value));
            });
            try
            {
                await Task.Run(() => RuntimeFiles.Prepare(report, token), token);
                token.ThrowIfCancellationRequested();
                if (!await DataSetup.EnsureAsync(this, report, token))
                {
                    if (!stopping) Close();
                    return;
                }
                token.ThrowIfCancellationRequested();
                status.Text = "正在加载国服数据…";
                dataProgress.Visible = false;
                if (!Program.Demo && !Program.SelfTest) Program.Server.ScoreLine += ReceiveScores;
                address = await Program.Server.StartAsync(Program.Demo, Program.Port, Handle, token);
                token.ThrowIfCancellationRequested();
                Program.Server.Stopped += delegate
                {
                    if (!IsHandleCreated || stopping) return;
                    try
                    {
                        BeginInvoke((Action)delegate
                        {
                            address = null;
                            Problem("本地服务已停止，请重新打开助手。", 13);
                        });
                    }
                    catch (InvalidOperationException) { }
                };
                status.Text = "正在打开战术面板…";
                panel = await PanelView.CreateAsync(this, address, Program.Demo, ViewFailed, token);
                token.ThrowIfCancellationRequested();
                cover.Visible = false;
                panel.BringToFront();
                if (!mousePass.Active) panel.Focus();
                Text = caption;
                Program.Result = 0;
                Program.ConfirmUpdate();
                if (Program.SelfTest) Close();
            }
            catch (OperationCanceledException) { if (!stopping) Problem("启动已取消。", 11); }
            catch (Exception)
            {
                if (stopping) return;
                if (address != null) ViewFailed();
                else if (RuntimeFiles.Root == null)
                    Problem("离线组件准备失败。请检查文件完整性、磁盘空间和写入权限。", 10);
                else
                    Problem("本地服务未能启动，请检查端口和配置目录里的 settings.json。", 11);
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (!Program.SelfTest)
                LayoutSettings.SaveMain(WindowState == FormWindowState.Normal ? Bounds : RestoreBounds);
            stopping = true;
            Program.Server.ScoreLine -= ReceiveScores;
            if (cardScores != null) cardScores.Clear();
            if (expandButton != null) expandButton.Clear();
            lifetime.Cancel();
            activation.Stop();
            if (panel != null) panel.Dispose();
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (cardScores != null) cardScores.Dispose();
                if (expandButton != null) expandButton.Dispose();
                restoreIcon.Dispose();
                activation.Dispose();
                lifetime.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
