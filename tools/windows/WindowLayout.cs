using System;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;

namespace AramMayhem
{
    // Manual mini mode outlives an offer. A temporary one ends with the row,
    // not when moving the panel exposes the previously hidden card.
    internal sealed class PanelMode
    {
        private bool inGame, inRow, dismissed, clearRow;
        private string mode = "mini-off";
        internal bool Compact { get { return mode != "mini-off"; } }
        internal bool SafeCorner { get { return Compact && (mode == "mini-auto" || clearRow); } }
        internal string Message { get { return mode; } }

        internal void Request(string command, bool allowAvoidance, bool autoMini = true)
        {
            switch (command)
            {
                case "game-start":
                    // A page reload can send another start after a manual expansion.
                    if (inGame) return;
                    inGame = true;
                    if (autoMini) mode = "mini-on";
                    break;
                case "game-end":
                    inGame = inRow = dismissed = clearRow = false;
                    mode = "mini-off";
                    break;
                case "four-blocked":
                case "four-visible":
                    inRow = true;
                    if (command == "four-blocked" && allowAvoidance && !dismissed)
                    {
                        if (!Compact) mode = "mini-auto";
                        // A custom mini window can itself be over an icon. Stay
                        // in the clear until the offer ends, including rerolls.
                        clearRow = true;
                    }
                    break;
                case "four-end":
                    inRow = dismissed = clearRow = false;
                    if (mode == "mini-auto") mode = "mini-off";
                    break;
                case "mini-on":
                    mode = "mini-on";
                    break;
                case "mini-off":
                    dismissed = inRow;
                    clearRow = false;
                    mode = "mini-off";
                    break;
            }
        }
    }

    // Coordinates are native desktop pixels. No display names or handles are persisted.
    internal sealed class WindowLayout
    {
        private readonly string mainFile, miniFile, sizeFile, avoidFile, autoFile, passFile;
        private static readonly Regex SizeCommand = new Regex(
            @"\A""mini-size-save-([89][05]|1[0-4][05]|150)""\z", RegexOptions.CultureInvariant);
        private static readonly Regex ToggleCommand = new Regex(
            @"\A""(auto-mini|avoid-four|mini-pass)-(status|on|off)""\z", RegexOptions.CultureInvariant);
        internal int Percent { get; private set; }
        internal bool AvoidFour { get; private set; }
        internal bool AutoMini { get; private set; }
        internal bool PassMouse { get; private set; }
        internal Rectangle BeforeCompact { get; set; }
        internal Rectangle Mini { get; private set; }

        internal WindowLayout(string profile, bool demo)
        {
            string prefix = Path.Combine(profile, "config", demo ? "demo-" : "window-");
            mainFile = prefix + "bounds.local.txt";
            miniFile = prefix + "mini-bounds.local.txt";
            sizeFile = prefix + "mini-size.local.txt";
            avoidFile = prefix + "avoid-four.local.txt";
            AvoidFour = Read(avoidFile) != "0";
            autoFile = prefix + "auto-mini.local.txt";
            AutoMini = Read(autoFile) != "0";
            passFile = prefix + "mini-pass.local.txt";
            PassMouse = Read(passFile) != "0";
            int n;
            Percent = Int32.TryParse(Read(sizeFile), NumberStyles.None, CultureInfo.InvariantCulture, out n)
                && n >= 80 && n <= 150 && n % 5 == 0 ? n : 100;
            // A manual layout keeps its own scale. Old profiles without one
            // continue to use their screen-relative size and top-right corner.
            string[] fields = Read(miniFile).Split(',');
            if (fields.Length == 5 && Int32.TryParse(fields[4], NumberStyles.None,
                CultureInfo.InvariantCulture, out n) && n >= 80 && n <= 150 && n % 5 == 0)
            {
                Mini = ParseBounds(fields);
                if (!Mini.IsEmpty) Percent = n;
            }
        }

        private static string Read(string file)
        {
            try
            {
                if (File.Exists(file) && new FileInfo(file).Length <= 96)
                    return File.ReadAllText(file).Trim();
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            return "";
        }

        private static bool Write(string file, string text)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                File.WriteAllText(file, text);
                return true;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        internal string Handle(string json)
        {
            if (String.IsNullOrEmpty(json) || json.Length > 32) return null;
            Match option = ToggleCommand.Match(json);
            if (option.Success)
            {
                string key = option.Groups[1].Value;
                string action = option.Groups[2].Value;
                string path = key == "auto-mini" ? autoFile : key == "mini-pass" ? passFile : avoidFile;
                bool enabled = key == "auto-mini" ? AutoMini : key == "mini-pass" ? PassMouse : AvoidFour;
                bool persisted = true;
                if (action != "status")
                {
                    enabled = action == "on";
                    if (key == "auto-mini") AutoMini = enabled;
                    else if (key == "mini-pass") PassMouse = enabled;
                    else AvoidFour = enabled;
                    persisted = Write(path, enabled ? "1" : "0");
                }
                return key + (enabled ? "-on" : "-off") + (persisted ? "" : "-temporary");
            }
            bool save = json != "\"mini-size-status\"";
            if (save)
            {
                Match m = SizeCommand.Match(json);
                if (!m.Success) return null;
                Percent = Int32.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture);
            }
            string value = Percent.ToString(CultureInfo.InvariantCulture);
            bool ok = !save || (Mini.IsEmpty ? Write(sizeFile, value) : StoreMini());
            return "mini-size-" + value + (ok ? "" : "-temporary");
        }

        internal Rectangle Saved()
        {
            string[] fields = Read(mainFile).Split(',');
            return fields.Length == 4 ? ParseBounds(fields) : Rectangle.Empty;
        }

        private static Rectangle ParseBounds(string[] fields)
        {
            int[] values = new int[4];
            for (int i = 0; i < 4; i++)
                if (!Int32.TryParse(fields[i], NumberStyles.AllowLeadingSign,
                        CultureInfo.InvariantCulture, out values[i]) ||
                    values[i] < -262144 || values[i] > 262144) return Rectangle.Empty;
            if (values[2] < 100 || values[3] < 100) return Rectangle.Empty;
            return new Rectangle(values[0], values[1], values[2], values[3]);
        }

        private bool StoreMini()
        {
            return Write(miniFile, String.Format(CultureInfo.InvariantCulture, "{0},{1},{2},{3},{4}",
                Mini.Left, Mini.Top, Mini.Width, Mini.Height, Percent));
        }

        internal bool SaveMini(Rectangle bounds)
        {
            if (bounds.Width < 100 || bounds.Height < 100) return false;
            Mini = bounds;
            Percent = 100;
            return StoreMini();
        }

        internal bool ResetMini()
        {
            Mini = Rectangle.Empty;
            Percent = 100;
            bool cleared = Write(miniFile, "");
            return Write(sizeFile, "100") && cleared;
        }

        internal void SaveMain(Rectangle normal)
        {
            if (!BeforeCompact.IsEmpty) normal = BeforeCompact;
            if (normal.Width < 100 || normal.Height < 100) return;
            Write(mainFile, String.Format(CultureInfo.InvariantCulture, "{0},{1},{2},{3}",
                normal.Left, normal.Top, normal.Width, normal.Height));
        }

        internal static Size Minimum(Rectangle work)
        {
            return new Size(Math.Min(460, work.Width), Math.Min(450, work.Height));
        }

        internal static Rectangle MainBounds(Rectangle saved, Rectangle screen, Rectangle work, double dpi)
        {
            Size min = Minimum(work);
            if (saved.IsEmpty || !work.IntersectsWith(saved))
            {
                // First launch or an unplugged monitor. Stay left of the first offer's icon.
                int left = work.Left + (int)Math.Round(12 * dpi);
                int limit = screen.Left + screen.Width / 2 - (int)Math.Ceiling(0.42 * screen.Height);
                saved = new Rectangle(left, work.Top, Math.Min((int)Math.Round(584 * dpi), limit - left),
                    (int)Math.Round(900 * dpi));
            }
            int width = Math.Max(min.Width, Math.Min(saved.Width, work.Width));
            int height = Math.Max(min.Height, Math.Min(saved.Height, work.Height));
            return new Rectangle(Math.Max(work.Left, Math.Min(saved.Left, work.Right - width)),
                Math.Max(work.Top, Math.Min(saved.Top, work.Bottom - height)), width, height);
        }

        internal static Size CompactMinimum(Rectangle work, Size chrome, double dpi)
        {
            double scale = Math.Max(.72, .25 * dpi);
            return new Size(Math.Min(work.Width, chrome.Width + (int)Math.Ceiling(380 * scale)),
                Math.Min(work.Height, Math.Max(100, chrome.Height + (int)Math.Ceiling(100 * scale))));
        }

        internal static Rectangle FitMini(Rectangle box, Rectangle work, Size chrome, double dpi)
        {
            Size min = CompactMinimum(work, chrome, dpi);
            int w = Math.Max(min.Width, Math.Min(box.Width, work.Width));
            int h = Math.Max(min.Height, Math.Min(box.Height, work.Height));
            return new Rectangle(Math.Max(work.Left, Math.Min(box.Left, work.Right - w)),
                Math.Max(work.Top, Math.Min(box.Top, work.Bottom - h)), w, h);
        }

        internal static double MiniZoom(Size client, double dpi)
        {
            // Keep at least 390 x 100 CSS pixels, even for a wide, shallow window.
            double scale = Math.Min(client.Width / 390.0, client.Height / 100.0);
            return Math.Max(.25, Math.Min(5, scale / dpi));
        }

        internal Rectangle CompactBounds(Rectangle screen, Rectangle work, Size chrome, double dpi,
            out double zoom, bool safeCorner = false)
        {
            if (!safeCorner && !Mini.IsEmpty && work.IntersectsWith(Mini))
            {
                // Always scale from the saved size, never from a rounded or
                // clamped previous result. Keep the chosen top-right anchor.
                int w = chrome.Width + (int)Math.Round((Mini.Width - chrome.Width) * Percent / 100.0);
                int h = chrome.Height + (int)Math.Round((Mini.Height - chrome.Height) * Percent / 100.0);
                Rectangle result = FitMini(new Rectangle(Mini.Right - w, Mini.Top, w, h), work, chrome, dpi);
                zoom = MiniZoom(result.Size - chrome, dpi);
                return result;
            }
            // Match the game HUD's physical scale, compensating once for WebView2's
            // own display DPI. Width, text, icons and hit targets grow together.
            double baseline = Math.Max(0.9, Math.Max(screen.Height / 1080.0,
                Math.Min(dpi, screen.Height / 1000.0)));
            double scale = baseline * Percent / 100.0;
            int inset = work.Top - screen.Top + chrome.Height;
            // On a small high-DPI panel even the title bar consumes a large
            // fraction of the clear band. Leave room for the shortest layout.
            scale = Math.Min(scale, Math.Max(0.85, (0.245 * screen.Height - inset) / 100.0));
            scale = Math.Min(scale, Math.Min((work.Width - chrome.Width) / 390.0,
                (work.Height - chrome.Height) / 196.0));
            scale = Math.Max(0.25 * dpi, scale);
            zoom = scale / dpi;
            int width = Math.Min(work.Width, (int)Math.Ceiling(390 * scale) + chrome.Width);
            // Keep the stock window above the fourth icon, using the condensed
            // CSS layout on smaller desktops instead of shrinking the text.
            int clear = (int)(0.22 * screen.Height) - inset;
            int content = (int)Math.Ceiling(Math.Max(100 * scale, Math.Min(196 * scale, clear)));
            int height = Math.Min(work.Height, content + chrome.Height);
            return new Rectangle(work.Right - width, work.Top, width, height);
        }
    }
}
