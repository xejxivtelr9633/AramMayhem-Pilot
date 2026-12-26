using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace AramMayhem
{
    // A local, numeric pipe from our own child server. Never accept positioning
    // commands from a browser tab or forward input to the game.
    internal sealed class CardScore
    {
        internal Rectangle Box;
        internal int Value, Rate, Flags;
        internal bool Best { get { return (Flags & 1) != 0; } }
        internal string RateLabel
        {
            get { return ((Flags & 4) != 0 ? "全体胜率" : "胜率") +
                ((Flags & 2) != 0 ? " · 小样本" : ""); }
        }
        internal string RateText
        {
            get { return Rate < 0 ? "暂无" : (Rate / 10.0).ToString("F1", CultureInfo.InvariantCulture) + "%"; }
        }

        // game HWND followed by up to four tuples of slot,x,y,w,h,score,permille,flags.
        // A gap stays in place. Never infer a slot from the number of labels.
        internal static CardScore[] Parse(string line, out IntPtr game)
        {
            game = IntPtr.Zero;
            if (String.IsNullOrEmpty(line) || line.Length > 320) return null;
            string[] entries = line.Split(' ');
            long target;
            if (entries.Length < 2 || entries.Length > 5 ||
                !Int64.TryParse(entries[0], NumberStyles.None, CultureInfo.InvariantCulture, out target)
                || target <= 0) return null;
            var slots = new CardScore[4];
            int previous = -1;
            for (int i = 1; i < entries.Length; i++)
            {
                string[] fields = entries[i].Split(',');
                int[] n = new int[8];
                if (fields.Length != n.Length) return null;
                for (int j = 0; j < n.Length; j++)
                    if (!Int32.TryParse(fields[j], NumberStyles.AllowLeadingSign,
                        CultureInfo.InvariantCulture, out n[j])) return null;
                if (n[0] <= previous || n[0] >= 4 ||
                    Math.Abs((long)n[1]) > 200000 || Math.Abs((long)n[2]) > 200000 ||
                    n[4] < 26 || n[4] > 640 || n[3] < n[4] * 3.5 || n[3] > n[4] * 7.5 ||
                    n[5] < 0 || n[5] > 100 || n[6] < -1 || n[6] > 1000 ||
                    n[7] < 0 || n[7] > 7 || (n[6] < 0 && n[7] != 0)) return null;
                var box = new Rectangle(n[1], n[2], n[3], n[4]);
                if (previous >= 0 && slots[previous].Box.Right > box.Left) return null;
                slots[n[0]] = new CardScore { Box = box, Value = n[5], Rate = n[6], Flags = n[7] };
                previous = n[0];
            }
            game = new IntPtr(target);
            return slots;
        }
    }

    internal sealed class ScoreWindow : Form
    {
        private readonly MousePass pass = new MousePass();
        private CardScore score;

        internal ScoreWindow()
        {
            AutoScaleMode = AutoScaleMode.None;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            DoubleBuffered = true;
            BackColor = Color.FromArgb(9, 21, 32);
        }

        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get
            {
                var p = base.CreateParams;
                // NOACTIVATE | TOOLWINDOW | LAYERED | TRANSPARENT from creation.
                p.ExStyle |= 0x08000000 | 0x80 | 0x80000 | 0x20;
                return p;
            }
        }

        internal void Place(CardScore next)
        {
            if (score != null && score.Box == next.Box && score.Value == next.Value &&
                score.Rate == next.Rate && score.Flags == next.Flags && Visible) return;
            score = next;
            if (Bounds != next.Box) Bounds = next.Box;
            if (!Visible)
            {
                // Verify the pass-through style before exposing even one pixel.
                if (!pass.Set(Handle, true, 1.0)) return;
                Show();
                if (Bounds != next.Box) Bounds = next.Box;
            }
            Invalidate();
        }

        private static GraphicsPath Outline(int w, int h, float inset)
        {
            float d = h * .34f, right = w - inset - d, bottom = h - inset - d;
            var p = new GraphicsPath();
            p.AddArc(inset, inset, d, d, 180, 90);
            p.AddArc(right, inset, d, d, 270, 90);
            p.AddArc(right, bottom, d, d, 0, 90);
            p.AddArc(inset, bottom, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }

        protected override void OnSizeChanged(EventArgs e)
        {
            base.OnSizeChanged(e);
            if (Width < 2 || Height < 2) return;
            using (var p = Outline(Width, Height, 0)) Region = new Region(p);
        }

        private static void Label(Graphics g, Rectangle area, string text, string family,
                                  float size, FontStyle style, Color ink)
        {
            const TextFormatFlags flags = TextFormatFlags.HorizontalCenter |
                TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine |
                TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix;
            using (var font = new Font(family, size, style, GraphicsUnit.Pixel))
            {
                var needed = TextRenderer.MeasureText(g, text, font, Size.Empty, flags);
                if (needed.Width <= area.Width)
                    TextRenderer.DrawText(g, text, font, area, ink, flags);
                else
                    using (var fit = new Font(family, size * area.Width / needed.Width, style, GraphicsUnit.Pixel))
                        TextRenderer.DrawText(g, text, fit, area, ink, flags);
            }
        }

        internal static void PaintScore(Graphics g, Size size, CardScore data)
        {
            int w = size.Width, h = size.Height;
            if (w < 91 || h < 26 || data == null) return;
            var best = data.Best;
            var mint = Color.FromArgb(106, 248, 211);
            var bright = Color.FromArgb(243, 248, 255);
            var muted = Color.FromArgb(190, 209, 225);
            var frame = best ? mint : Color.FromArgb(85, 119, 146);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var fill = new LinearGradientBrush(new Rectangle(0, 0, w, h),
                best ? Color.FromArgb(13, 59, 56) : Color.FromArgb(16, 34, 51),
                Color.FromArgb(7, 17, 29), 10f))
                g.FillRectangle(fill, 0, 0, w, h);
            float stroke = Math.Max(1f, h * (best ? .032f : .019f));
            using (var edge = new Pen(frame, stroke))
            using (var path = Outline(w, h, stroke / 2f + .2f))
                g.DrawPath(edge, path);

            int mid = (int)Math.Round(w * .46), split = (int)Math.Round(h * .414);
            using (var line = new Pen(Color.FromArgb(110, frame), Math.Max(1, h * .018f)))
                g.DrawLine(line, mid, h * .19f, mid, h * .81f);
            int pad = Math.Max(2, h / 14);
            var left = new Rectangle(pad, pad, mid - pad * 2, split - pad);
            var right = new Rectangle(mid + pad, pad, w - mid - pad * 2, split - pad);
            float small = Math.Max(9, h * .236f), large = h * .439f;
            Label(g, left, best ? "推理值 · 优选" : "推理值", "Microsoft YaHei UI",
                small, FontStyle.Regular, best ? mint : muted);
            Label(g, right, data.RateLabel, "Microsoft YaHei UI", small, FontStyle.Regular, muted);
            left.Y = right.Y = split - 1;
            left.Height = right.Height = h - split - pad + 1;
            Label(g, left, data.Value.ToString(CultureInfo.InvariantCulture), "Segoe UI",
                large, FontStyle.Bold, best ? mint : bright);
            Label(g, right, data.RateText, data.Rate < 0 ? "Microsoft YaHei UI" : "Segoe UI",
                data.Rate < 0 ? h * .34f : large, FontStyle.Bold, data.Rate < 0 ? muted : bright);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            PaintScore(e.Graphics, ClientSize, score);
        }
    }

    // Lives on the host UI thread. Expire overlays even if a capture driver or
    // the local service stalls. No polling timer runs outside an active row.
    internal sealed class CardScores : IDisposable
    {
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
        [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr window);
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out Edges box);
        [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(Point point);
        [DllImport("user32.dll")] private static extern IntPtr GetAncestor(IntPtr window, uint flags);
        [StructLayout(LayoutKind.Sequential)]
        private struct Edges { internal int Left, Top, Right, Bottom; }

        private readonly Form host;
        private readonly Func<IntPtr> foreground;
        private readonly Timer guard = new Timer { Interval = 65 };
        private readonly ScoreWindow[] windows = new ScoreWindow[4];
        private IntPtr game;
        private int received;
        private CardScore[] row;

        internal CardScores(Form host, Func<IntPtr> foreground = null)
        {
            this.host = host;
            this.foreground = foreground ?? GetForegroundWindow;
            guard.Tick += delegate { if (!Allowed()) Clear(); };
        }

        private bool Allowed()
        {
            Edges rect;
            if (row == null || unchecked((uint)(Environment.TickCount - received)) > 1150 ||
                !host.IsHandleCreated || host.IsDisposed || !IsWindowVisible(game) ||
                IsIconic(game) || !GetWindowRect(game, out rect)) return false;
            var front = foreground();
            if (front != game && front != host.Handle) return false;
            var bounds = Rectangle.FromLTRB(rect.Left, rect.Top, rect.Right, rect.Bottom);
            foreach (var item in row)
            {
                if (item == null) continue;
                if (!bounds.Contains(item.Box)) return false;
                if (front == host.Handle)
                {
                    var p = item.Box;
                    var point = new Point(p.Left + p.Width / 2, p.Top + p.Height / 2);
                    if (GetAncestor(WindowFromPoint(point), 2) != game) return false;
                }
            }
            return true;
        }

        internal void Receive(string text, int at)
        {
            received = at;
            row = CardScore.Parse(text, out game);
            if (!Allowed()) { Clear(); return; }
            try
            {
                for (int i = 0; i < row.Length; i++)
                {
                    if (row[i] == null)
                    {
                        if (windows[i] != null) windows[i].Hide();
                        continue;
                    }
                    if (windows[i] == null) windows[i] = new ScoreWindow();
                    windows[i].Place(row[i]);
                }
                guard.Start();
            }
            catch (System.ComponentModel.Win32Exception) { Clear(); }
            catch (InvalidOperationException) { Clear(); }
            catch (ArgumentException) { Clear(); }
        }

        internal void Clear()
        {
            guard.Stop();
            row = null;
            foreach (var window in windows)
                if (window != null && window.Visible) window.Hide();
        }

        public void Dispose()
        {
            guard.Dispose();
            foreach (var window in windows)
                if (window != null) window.Dispose();
        }
    }
}
