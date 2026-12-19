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
        // Keep the native title bar so the window can be repositioned normally.
        private sealed class CompactWindow
        {
            private bool compact;
            private Rectangle bounds;
            private FormWindowState state;
            private Size minimum;
            private bool maximize;
            private readonly WebView2 view;
            private double zoom;

            internal CompactWindow(WebView2 control)
            {
                view = control;
            }

            internal void Set(Form host, CoreWebView2 browser, bool? requested)
            {
                if (requested.HasValue && requested.Value != compact)
                {
                    if (requested.Value)
                    {
                        var display = Screen.FromControl(host);
                        Rectangle work = display.WorkingArea;
                        state = host.WindowState;
                        host.WindowState = FormWindowState.Normal;
                        bounds = host.Bounds;
                        minimum = host.MinimumSize;
                        maximize = host.MaximizeBox;
                        float scale;
                        using (Graphics graphics = host.CreateGraphics()) scale = graphics.DpiX / 96f;
                        host.MinimumSize = Size.Empty;
                        host.MaximizeBox = false;
                        Size chrome = host.Size - host.ClientSize;
                        zoom = view.ZoomFactor;
                        // Leave space for a fourth card. If it cannot fit beside
                        // the row, keep the panel above the name and icon area.
                        Rectangle screen = display.Bounds;
                        int safeWidth = work.Right - screen.Left - screen.Width / 2
                            - (int)Math.Ceiling(0.675 * screen.Height) - 3;
                        int w = Math.Min(work.Width, (int)Math.Ceiling(380 * scale * zoom) + chrome.Width);
                        if (safeWidth >= 254 + chrome.Width) w = Math.Min(w, safeWidth);
                        double fit = Math.Max(0.45, (w - chrome.Width) / (368.0 * scale));
                        view.ZoomFactor = Math.Min(zoom, fit);
                        double compactScale = scale * view.ZoomFactor;
                        int h = Math.Min(work.Height, (int)Math.Ceiling(216 * compactScale) + chrome.Height);
                        if (safeWidth < w)
                        {
                            int clear = screen.Top + (int)(screen.Height * 0.175) - work.Top;
                            if (clear >= 78 + chrome.Height)
                            {
                                h = Math.Min(h, clear);
                                double fitHeight = (h - chrome.Height) / (164.0 * scale);
                                view.ZoomFactor = Math.Min(view.ZoomFactor, Math.Max(0.38, fitHeight));
                                compactScale = scale * view.ZoomFactor;
                            }
                        }
                        host.Bounds = new Rectangle(work.Right - w, work.Top, w, h);
                        host.MinimumSize = new Size(Math.Min(w, (int)(300 * compactScale) + chrome.Width),
                            Math.Min(h, (int)(145 * compactScale) + chrome.Height));
                    }
                    else
                    {
                        host.WindowState = FormWindowState.Normal;
                        view.ZoomFactor = zoom;
                        host.MaximizeBox = maximize;
                        host.MinimumSize = minimum;
                        Rectangle area = Screen.FromRectangle(bounds).WorkingArea;
                        if (!area.IntersectsWith(bounds)) bounds.Location = area.Location;
                        host.Bounds = bounds;
                        if (state == FormWindowState.Maximized) host.WindowState = state;
                    }
                    compact = requested.Value;
                }
                browser.PostWebMessageAsString(compact ? "mini-on" : "mini-off");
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
            Form host, string address, bool demo, Action failed, CancellationToken token)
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
                var opacity = new WindowOpacity(RuntimeFiles.Profile, demo);
                browser.WebMessageReceived += delegate(object sender, CoreWebView2WebMessageReceivedEventArgs args)
                {
                    if (args.Source != address || token.IsCancellationRequested) return;
                    switch (args.WebMessageAsJson)
                    {
                        case "\"open-profile\"": Program.Open(RuntimeFiles.Profile); break;
                        case "\"pin-status\"": PinWindow(host, browser, marker, "pin-status"); break;
                        case "\"pin-on\"": PinWindow(host, browser, marker, "pin-on"); break;
                        case "\"pin-off\"": PinWindow(host, browser, marker, "pin-off"); break;
                        case "\"mini-status\"": compact.Set(host, browser, null); break;
                        case "\"mini-on\"": compact.Set(host, browser, true); break;
                        case "\"mini-off\"": compact.Set(host, browser, false); break;
                        default:
                            string reply = opacity.Handle(args.WebMessageAsJson,
                                delegate(double value) { host.Opacity = value; });
                            if (reply != null) browser.PostWebMessageAsString(reply);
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
