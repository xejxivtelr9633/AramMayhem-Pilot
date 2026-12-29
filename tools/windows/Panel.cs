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
            private MiniLayoutEditor editor;
            private bool temporary;
            private Rectangle dragStart;

            internal CompactWindow(WebView2 control)
            {
                view = control;
                view.Disposed += delegate { if (editor != null && !editor.IsDisposed) editor.Close(); };
            }

            private void Arrange(MainWindow host)
            {
                view.ZoomFactor = MiniPlacement.Apply(host, host, host.LayoutSettings, mode.SafeCorner);
            }

            private void Report(MainWindow host, CoreWebView2 browser)
            {
                if (host.Disposing || host.IsDisposed || view.Disposing || view.IsDisposed ||
                    view.CoreWebView2 == null) return;
                browser.PostWebMessageAsString(host.LayoutSettings.Handle("\"mini-size-status\""));
                browser.PostWebMessageAsString("mini-layout-" + (editor == null ? "closed-" : "open-") +
                    (host.LayoutSettings.Mini.IsEmpty ? "default" : "custom") +
                    (temporary ? "-temporary" : ""));
            }

            internal void Edit(MainWindow host, CoreWebView2 browser, string command)
            {
                if (command == "mini-layout-status") { Report(host, browser); return; }
                if (compact || host.WindowState == FormWindowState.Minimized) return;
                if (command == "mini-layout-done")
                {
                    if (editor != null) editor.Close();
                    else Report(host, browser);
                    return;
                }
                if (command == "mini-layout-reset")
                {
                    if (editor != null) editor.RestoreDefault();
                    else
                    {
                        temporary = !host.LayoutSettings.ResetMini();
                        Report(host, browser);
                    }
                    return;
                }
                if (editor != null) { editor.Activate(); return; }
                editor = new MiniLayoutEditor(host, host.LayoutSettings, delegate(bool persisted) {
                    temporary = !persisted;
                    Report(host, browser);
                });
                editor.FormClosed += delegate {
                    editor = null;
                    Report(host, browser);
                };
                try { editor.Show(host); }
                catch (System.ComponentModel.Win32Exception)
                {
                    editor.Dispose();
                    editor = null;
                    browser.PostWebMessageAsString("mini-layout-unavailable");
                    return;
                }
                Report(host, browser);
            }

            internal void StartDrag(MainWindow host)
            {
                dragStart = compact && !mode.SafeCorner && host.WindowState == FormWindowState.Normal
                    ? host.Bounds : Rectangle.Empty;
            }

            internal void EndDrag(MainWindow host, CoreWebView2 browser)
            {
                Rectangle start = dragStart;
                dragStart = Rectangle.Empty;
                if (!compact || mode.SafeCorner || start.IsEmpty || start == host.Bounds ||
                    host.WindowState != FormWindowState.Normal) return;
                host.Bounds = MiniPlacement.Constrain(host);
                temporary = !host.LayoutSettings.SaveMini(host.Bounds);
                view.ZoomFactor = WindowLayout.MiniZoom(host.ClientSize, MiniPlacement.Dpi(host));
                Report(host, browser);
            }

            internal void Preference(MainWindow host, CoreWebView2 browser, string command)
            {
                int before = host.LayoutSettings.Percent;
                string reply = host.LayoutSettings.Handle(command);
                if (reply == null) return;
                if (host.LayoutSettings.Percent != before)
                {
                    if (compact) Arrange(host);
                    if (editor != null) editor.Reposition();
                }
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
                bool safe = mode.SafeCorner;
                mode.Request(command, host.LayoutSettings.AvoidFour, host.LayoutSettings.AutoMini);
                // Never bring a minimized window back to the foreground for a resize.
                Deferred = mode.Compact != compact && host.WindowState == FormWindowState.Minimized;
                if (Deferred) return;
                if (mode.Compact != compact)
                {
                    if (mode.Compact)
                    {
                        if (editor != null) editor.Close();
                        state = host.WindowState;
                        // Normal windows can move without calling ShowWindow, which
                        // could take focus away from the game during a reroll.
                        if (state != FormWindowState.Normal) host.WindowState = FormWindowState.Normal;
                        host.LayoutSettings.BeforeCompact = host.Bounds;
                        maximize = host.MaximizeBox;
                        host.MaximizeBox = false;
                        zoom = view.ZoomFactor;
                        Arrange(host);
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
                        host.Bounds = WindowLayout.MainBounds(bounds, display.Bounds, display.WorkingArea, MiniPlacement.Dpi(host));
                        host.LayoutSettings.BeforeCompact = Rectangle.Empty;
                        if (state == FormWindowState.Maximized) host.WindowState = state;
                    }
                    compact = mode.Compact;
                }
                else if (compact && safe != mode.SafeCorner && !host.LayoutSettings.Mini.IsEmpty &&
                    host.WindowState == FormWindowState.Normal) Arrange(host);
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
                        args.Uri == "https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/v0.16.0-beta.1/PRIVACY.md" ||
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
                host.ResizeBegin += delegate { compact.StartDrag(host); };
                host.ResizeEnd += delegate
                {
                    if (!token.IsCancellationRequested && !view.IsDisposed)
                        compact.EndDrag(host, browser);
                };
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
                        case "\"mini-layout-status\"":
                        case "\"mini-layout-edit\"":
                        case "\"mini-layout-done\"":
                        case "\"mini-layout-reset\"":
                            compact.Edit(host, browser, args.TryGetWebMessageAsString());
                            break;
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
