using System;
using System.Drawing;
using System.Globalization;
using System.Windows.Forms;

namespace AramMayhem
{
    // Preview and WebView host must agree on *outer* physical bounds, even
    // when a different monitor has a different title bar or taskbar.
    internal static class MiniPlacement
    {
        internal static double Dpi(Form form)
        {
            using (Graphics g = form.CreateGraphics()) return g.DpiX / 96.0;
        }

        internal static double Apply(Form window, Form home, WindowLayout layout, bool safeCorner)
        {
            Screen display = Screen.FromControl(home);
            if (!safeCorner && !layout.Mini.IsEmpty)
            {
                Screen saved = Screen.FromRectangle(layout.Mini);
                if (saved.WorkingArea.IntersectsWith(layout.Mini)) display = saved;
            }
            window.MinimumSize = Size.Empty;
            double zoom = 1;
            for (int pass = 0; pass < 2; pass++)
            {
                Size chrome = window.Size - window.ClientSize;
                double dpi = Dpi(window);
                var box = layout.CompactBounds(display.Bounds, display.WorkingArea, chrome, dpi,
                    out zoom, safeCorner);
                window.Bounds = box;
                if (window.Bounds == box && chrome == window.Size - window.ClientSize &&
                    dpi == Dpi(window)) break;
            }
            window.MinimumSize = WindowLayout.CompactMinimum(display.WorkingArea,
                window.Size - window.ClientSize, Dpi(window));
            return zoom;
        }

        internal static Rectangle Constrain(Form form)
        {
            return WindowLayout.FitMini(form.Bounds, Screen.FromControl(form).WorkingArea,
                form.Size - form.ClientSize, Dpi(form));
        }
    }

    // A separate, interactive sizing frame, never a second application, game
    // capture or WebView. Only this window accepts drags while the main UI stays open.
    internal sealed class MiniLayoutEditor : Form
    {
        private readonly WindowLayout layout;
        private readonly Form home;
        private readonly Action<bool> changed;
        private readonly Button done, reset;
        private Font buttonFont;
        private Rectangle placed;
        private string hint = "拖动标题栏移动，拖动边框或四角调整大小";
        private bool temporary;

        internal MiniLayoutEditor(Form owner, WindowLayout settings, Action<bool> notify)
        {
            layout = settings;
            home = owner;
            changed = notify;
            Text = AccessibleName = "调整小窗 · 松手自动保存";
            Icon = owner.Icon;
            StartPosition = FormStartPosition.Manual;
            FormBorderStyle = FormBorderStyle.Sizable;
            MaximizeBox = MinimizeBox = ShowInTaskbar = false;
            AutoScaleMode = AutoScaleMode.None;
            BackColor = Color.FromArgb(12, 22, 34);
            ForeColor = Color.FromArgb(231, 240, 250);
            DoubleBuffered = ResizeRedraw = true;
            done = ActionButton("完成", true);
            reset = ActionButton("恢复右上角", false);
            done.Click += delegate { Close(); };
            reset.Click += delegate { RestoreDefault(); };
            AcceptButton = done;
            CancelButton = done;
            Resize += delegate { ArrangeButtons(); };
            ResizeEnd += delegate { Commit(); };
            FormClosing += delegate { Commit(); };
            Reposition();
        }

        private Button ActionButton(string caption, bool primary)
        {
            var button = new Button {
                Text = caption, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
                BackColor = primary ? Color.FromArgb(102, 229, 195) : Color.FromArgb(25, 43, 59),
                ForeColor = primary ? BackColor : ForeColor
            };
            button.FlatAppearance.BorderSize = 0;
            Controls.Add(button);
            return button;
        }

        private float ScaleUnit
        {
            get { return Math.Max(.72f, Math.Min(1.7f, Math.Min(ClientSize.Width / 350f,
                ClientSize.Height / 100f))); }
        }

        private void ArrangeButtons()
        {
            float s = ScaleUnit;
            int size = Math.Max(10, (int)Math.Round(s * 12));
            if (buttonFont == null || buttonFont.Size != size)
            {
                Font old = buttonFont;
                buttonFont = new Font("Microsoft YaHei UI", size, FontStyle.Regular, GraphicsUnit.Pixel);
                done.Font = reset.Font = buttonFont;
                if (old != null) old.Dispose();
            }
            int w = (int)(108 * s), h = (int)(29 * s);
            int x = ClientSize.Width / 2 - w, y = ClientSize.Height - h - (int)(9 * s);
            reset.Bounds = new Rectangle(x, y, w, h);
            done.Bounds = new Rectangle(x + w + (int)(10 * s), y, (int)(98 * s), h);
        }

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            if (disposing && buttonFont != null) { buttonFont.Dispose(); buttonFont = null; }
        }

        internal void Reposition()
        {
            MiniPlacement.Apply(this, home, layout, false);
            placed = Bounds;
            ArrangeButtons();
            Invalidate();
        }

        internal void RestoreDefault()
        {
            bool ok = layout.ResetMini();
            Reposition();
            Report(ok, "已恢复右上角，大小随屏幕自动调整");
        }

        internal void Commit()
        {
            if (WindowState != FormWindowState.Normal || placed == Bounds) return;
            Bounds = MiniPlacement.Constrain(this);
            placed = Bounds;
            Report(layout.SaveMini(placed), "位置和大小已保存，可继续拖动调整");
        }

        private void Report(bool ok, string message)
        {
            temporary = !ok;
            hint = ok ? message : "配置目录不可写，本次调整仅在退出前有效";
            Invalidate();
            changed(ok);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            float s = ScaleUnit;
            int mid = done.Top / 2, w = ClientSize.Width;
            var mint = Color.FromArgb(114, 232, 201);
            var line = String.Format(CultureInfo.InvariantCulture, "小窗预览    {0} × {1}", Width, Height);
            const TextFormatFlags flags = TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter |
                TextFormatFlags.SingleLine | TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis;
            using (var title = new Font("Microsoft YaHei UI", 17 * s, FontStyle.Bold, GraphicsUnit.Pixel))
            using (var note = new Font("Microsoft YaHei UI", 12 * s, GraphicsUnit.Pixel))
            using (var border = new Pen(Color.FromArgb(60, 138, 131), Math.Max(1, s)))
            {
                e.Graphics.DrawRectangle(border, 1, 1, w - 3, ClientSize.Height - 3);
                TextRenderer.DrawText(e.Graphics, line, title, new Rectangle(4, 3, w - 8, mid), mint, flags);
                TextRenderer.DrawText(e.Graphics, hint, note, new Rectangle(4, mid, w - 8, mid),
                    temporary ? Color.FromArgb(255, 193, 113) : ForeColor, flags);
            }
        }
    }
}
