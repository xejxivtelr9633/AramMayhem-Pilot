using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace AramMayhem
{
    // Only this type depends on WebView2. Load it after the host has prepared the
    // payload, so a missing runtime can still show a useful browser fallback.
    internal static class PanelView
    {
        // Compact mode is temporary and independent of the user's TopMost setting.
        // The title bar is draggable only with mouse pass-through switched off.
        private sealed class CompactWindow
        {
            private readonly PanelMode mode = new PanelMode();
            internal bool Deferred { get; private set; }
            private bool compact;
            private FormWindowState state;
            private bool maximize;
            private readonly WebView2 view;
            private double zoom;

            internal CompactWindow(WebView2 control)
            {
                view = control;
            }

            private static double Dpi(Form host)
            {
                using (Graphics graphics = host.CreateGraphics()) return graphics.DpiX / 96.0;
            }

            private void Arrange(MainWindow host, bool entering)
            {
                Screen display = Screen.FromControl(host);
                Rectangle work = display.WorkingArea;
                Rectangle previous = host.Bounds;
                host.MinimumSize = Size.Empty;
                Size chrome = host.Size - host.ClientSize;
                double dpi = Dpi(host), factor;
                Rectangle target = host.LayoutSettings.CompactBounds(
                    display.Bounds, work, chrome, dpi, out factor);
                if (!entering)
                {
                    // Anchor to the same top-right corner even after a manual move.
                    target.X = Math.Max(work.Left, Math.Min(previous.Right, work.Right) - target.Width);
                    target.Y = Math.Max(work.Top, Math.Min(previous.Top, work.Bottom - target.Height));
                }
                view.ZoomFactor = factor;
                host.Bounds = target;
                host.MinimumSize = new Size(Math.Min(target.Width, (int)(300 * dpi * factor) + chrome.Width),
                    Math.Min(target.Height, (int)(145 * dpi * factor) + chrome.Height));
            }

            internal void Preference(MainWindow host, CoreWebView2 browser, string command)
            {
                int before = host.LayoutSettings.Percent;
                string reply = host.LayoutSettings.Handle(command);
                if (reply == null) return;
                if (compact && host.LayoutSettings.Percent != before) Arrange(host, false);
                browser.PostWebMessageAsString(reply);
                if (reply.StartsWith("mini-pass-", StringComparison.Ordinal))
                    SyncMouse(host, browser);
            }

            internal void SyncMouse(MainWindow host, CoreWebView2 browser)
            {
                bool enabled = compact && host.LayoutSettings.PassMouse;
                bool ok = host.SetMousePass(enabled);
                browser.PostWebMessageAsString(!ok ? "mouse-pass-unavailable" :
                    enabled ? "mouse-pass-active" : "mouse-pass-idle");
            }

            internal void Set(MainWindow host, CoreWebView2 browser, string command)
            {
                string previous = mode.Message;
                mode.Request(command, host.LayoutSettings.AvoidFour, host.LayoutSettings.AutoMini);
                // Never bring a minimized window back to the foreground for a resize.
                Deferred = mode.Compact != compact && host.WindowState == FormWindowState.Minimized;
                if (Deferred) return;
                if (mode.Compact != compact)
                {
                    if (mode.Compact)
                    {
                        state = host.WindowState;
                        // Normal windows can move without calling ShowWindow, which
                        // could take focus away from the game during a reroll.
                        if (state != FormWindowState.Normal) host.WindowState = FormWindowState.Normal;
                        host.LayoutSettings.BeforeCompact = host.Bounds;
                        maximize = host.MaximizeBox;
                        host.MaximizeBox = false;
                        zoom = view.ZoomFactor;
                        Arrange(host, true);
                    }
                    else
                    {
                        host.SetMousePass(false);
                        if (host.WindowState != FormWindowState.Normal) host.WindowState = FormWindowState.Normal;
                        view.ZoomFactor = zoom;
                        host.MaximizeBox = maximize;
                        Rectangle bounds = host.LayoutSettings.BeforeCompact;
                        Screen display = Screen.FromRectangle(bounds);
                        if (!display.WorkingArea.IntersectsWith(bounds)) display = Screen.PrimaryScreen;
                        host.MinimumSize = WindowLayout.Minimum(display.WorkingArea);
                        host.Bounds = WindowLayout.MainBounds(bounds, display.Bounds, display.WorkingArea, Dpi(host));
                        host.LayoutSettings.BeforeCompact = Rectangle.Empty;
                        if (state == FormWindowState.Maximized) host.WindowState = state;
                    }
                    compact = mode.Compact;
                }
                if (command == "mini-status" || mode.Message != previous)
                {
                    SyncMouse(host, browser);
                    browser.PostWebMessageAsString(mode.Message);
                }
            }
        }

        // This preference belongs to the native window. Its lifetime is independent of
        // WebView storage, the local HTTP port, and the version-specific runtime.
        private static void PinWindow(Form host, CoreWebView2 browser, string marker, string command)
        {
            bool persisted = true;
            if (command != "pin-status")
            {
                host.TopMost = command == "pin-on";
                try
                {
                    if (host.TopMost) File.WriteAllText(marker, "1");
                    else File.Delete(marker);
                }
                catch (IOException) { persisted = false; }
                catch (UnauthorizedAccessException) { persisted = false; }
            }
            browser.PostWebMessageAsString((host.TopMost ? "pin-on" : "pin-off") +
                (persisted ? "" : "-temporary"));
        }

        internal static async Task<Control> CreateAsync(
            MainWindow host, string address, bool demo, Action failed, CancellationToken token)
        {
            CoreWebView2Environment.SetLoaderDllFolderPath(Path.Combine(RuntimeFiles.Root, "desktop"));
            string storage = Path.Combine(RuntimeFiles.UserRoot, "WebView", RuntimeFiles.Identity,
                demo ? "demo" : "live");
            var view = new WebView2
            {
                DefaultBackgroundColor = Color.FromArgb(10, 16, 25),
                Dock = DockStyle.Fill,
                CreationProperties = new CoreWebView2CreationProperties {
                    UserDataFolder = storage,
                    Language = "zh-CN"
                }
            };
            host.Controls.Add(view);
            view.SendToBack();
            try
            {
                await view.EnsureCoreWebView2Async(null);
                token.ThrowIfCancellationRequested();
                view.AllowExternalDrop = false;
                var browser = view.CoreWebView2;
                var settings = browser.Settings;
                settings.IsStatusBarEnabled = false;
                settings.IsPasswordAutosaveEnabled = false;
                settings.IsGeneralAutofillEnabled = false;
                settings.AreHostObjectsAllowed = false;
                settings.AreDefaultContextMenusEnabled = false;
                settings.IsWebMessageEnabled = true;
                browser.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs args)
                {
                    if (args.Uri != address) args.Cancel = true;
                };
                browser.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs args)
                {
                    args.Handled = true;
                    if (!args.IsUserInitiated) return;
                    if (args.Uri == "https://github.com/czgreat/aramhex-data" ||
                        args.Uri == "https://creativecommons.org/licenses/by-nc/4.0/" ||
                        args.Uri == "https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/main/LICENSE" ||
                        args.Uri == "https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/main/THIRD_PARTY.md" ||
                        args.Uri == "https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/main/PRIVACY.md" ||
                        args.Uri == "https://github.com/xejxivtelr9633/AramMayhem-Pilot/releases/latest" ||
                        System.Text.RegularExpressions.Regex.IsMatch(args.Uri,
                            @"\Ahttps://github\.com/xejxivtelr9633/AramMayhem-Pilot/releases/tag/v[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}\z") ||
                        args.Uri == "https://www.communitydragon.org/")
                        Program.Open(args.Uri);
                };
                browser.PermissionRequested += delegate(object sender, CoreWebView2PermissionRequestedEventArgs args)
                {
                    args.State = CoreWebView2PermissionState.Deny;
                };
                string marker = Path.Combine(RuntimeFiles.Profile, "config",
                    demo ? "demo.pinned" : "window.pinned");
                host.TopMost = File.Exists(marker);
                var compact = new CompactWindow(view);
                host.ExpandRequested += delegate
                {
                    if (!token.IsCancellationRequested && !view.IsDisposed)
                        compact.Set(host, browser, "mini-off");
                };
                var opacity = new WindowOpacity(RuntimeFiles.Profile, demo);
                DesktopUpdate update = null;
                if (!demo && !Program.SelfTest && RuntimeFiles.Bundled)
                    update = new DesktopUpdate(new Uri(address).Port, browser.PostWebMessageAsString,
                        host.Close, token);
                host.Resize += delegate
                {
                    if (compact.Deferred && host.WindowState != FormWindowState.Minimized &&
                        !token.IsCancellationRequested && !view.IsDisposed)
                        compact.Set(host, browser, "mini-status");
                };
                browser.WebMessageReceived += delegate(object sender, CoreWebView2WebMessageReceivedEventArgs args)
                {
                    if (args.Source != address || token.IsCancellationRequested) return;
                    if (args.WebMessageAsJson.StartsWith(MiniExpand.Prefix, StringComparison.Ordinal))
                    {
                        bool placed = host.PlaceExpandButton(args.WebMessageAsJson);
                        browser.PostWebMessageAsString(placed ? "expand-mounted" : "expand-fallback");
                        return;
                    }
                    if (update != null && update.Handle(args.WebMessageAsJson)) return;
                    switch (args.WebMessageAsJson)
                    {
                        case "\"open-profile\"": Program.Open(RuntimeFiles.Profile); break;
                        case "\"pin-status\"": PinWindow(host, browser, marker, "pin-status"); break;
                        case "\"pin-on\"": PinWindow(host, browser, marker, "pin-on"); break;
                        case "\"pin-off\"": PinWindow(host, browser, marker, "pin-off"); break;
                        case "\"mini-status\"":
                        case "\"mini-on\"":
                        case "\"mini-off\"":
                        case "\"game-start\"":
                        case "\"game-end\"":
                        case "\"four-blocked\"":
                        case "\"four-visible\"":
                        case "\"four-end\"":
                            compact.Set(host, browser, args.TryGetWebMessageAsString());
                            break;
                        default:
                            string reply = opacity.Handle(args.WebMessageAsJson,
                                delegate(double value)
                                {
                                    host.Opacity = value;
                                    if (!host.LayoutSettings.BeforeCompact.IsEmpty)
                                        compact.SyncMouse(host, browser);
                                });
                            if (reply != null) browser.PostWebMessageAsString(reply);
                            else compact.Preference(host, browser, args.WebMessageAsJson);
                            break;
                    }
                };
                var loaded = new TaskCompletionSource<bool>();
                browser.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs args)
                {
                    loaded.TrySetResult(args.IsSuccess);
                };
                browser.ProcessFailed += delegate(object sender, CoreWebView2ProcessFailedEventArgs args)
                {
                    if (args.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                        args.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                    {
                        loaded.TrySetResult(false);
                        if (!token.IsCancellationRequested) failed();
                    }
                };
                browser.Navigate(address);
                if (await Task.WhenAny(loaded.Task, Task.Delay(15000, token)) != loaded.Task ||
                    !loaded.Task.Result) throw new TimeoutException();
                // Check the actual local SPA, including the first WebSocket update.
                // This expression only reads our own document. No input, screen or game access.
                string check = "document.documentElement.lang==='zh-CN' && " +
                    "document.getElementById('version').textContent.length>3 && " +
                    "document.getElementById('connection-note').hidden";
                if (demo) check += " && document.querySelectorAll('#build li').length===6" +
                    " && document.querySelectorAll('#results .card').length>0";
                for (int i = 0; i < 120; i++)
                {
                    token.ThrowIfCancellationRequested();
                    if (await browser.ExecuteScriptAsync(check) == "true") return view;
                    await Task.Delay(80, token);
                }
                throw new TimeoutException();
            }
            catch
            {
                view.Dispose();
                throw;
            }
        }
    }
}
