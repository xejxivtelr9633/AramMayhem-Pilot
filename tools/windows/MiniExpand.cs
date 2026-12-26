using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.Text.RegularExpressions;
using System.Windows.Forms;

namespace AramMayhem
{
    // A child HWND of a click-through WebView would also be skipped. Give only
    // the visible expand button an owned, non-activating top-level surface.
    internal sealed class MiniExpand : Form
    {
        internal const string Prefix = "\"mini-expand:";
        private static readonly Regex AnchorMessage = new Regex(
            @"\A""mini-expand:(\d{1,5}),(\d{1,5}),(\d{1,5}),(\d{1,5}),(\d{1,5}),(\d{1,5})""\z",
            RegexOptions.CultureInvariant);
        private readonly Form host;
        private readonly Action expand;
        private string anchor;
        private bool hover;

        internal MiniExpand(Form host, Action expand)
        {
            this.host = host;
            this.expand = expand;
            AutoScaleMode = AutoScaleMode.None;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            Cursor = Cursors.Hand;
            DoubleBuffered = true;
            Text = AccessibleName = "展开主窗口";
            AccessibleRole = AccessibleRole.PushButton;
            host.LocationChanged += Follow;
            host.ClientSizeChanged += Follow;
            host.VisibleChanged += Follow;
        }

        protected override bool ShowWithoutActivation { get { return true; } }

        protected override CreateParams CreateParams
        {
            get
            {
                var p = base.CreateParams;
                p.ExStyle |= 0x08000000 | 0x80; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
                return p;
            }
        }

        // The view fills the host client area. Map CSS edges through the actual
        // viewport once, including WebView zoom, DPI and fractional rounding.
        internal static Rectangle LocalBounds(string message, Size client)
        {
            if (message == null || message.Length > 55) return Rectangle.Empty;
            Match m = AnchorMessage.Match(message);
            if (!m.Success) return Rectangle.Empty;
            int[] p = new int[6];
            for (int i = 0; i < p.Length; i++)
                if (!Int32.TryParse(m.Groups[i + 1].Value, NumberStyles.None,
                        CultureInfo.InvariantCulture, out p[i])) return Rectangle.Empty;
            int w = p[0], h = p[1], x = p[2], y = p[3], r = p[4], b = p[5];
            if (w < 220 || h < 65 || w > 16384 || h > 8640 ||
                r > w || b > h || w - r > w * .04 + 2 || y > 10 ||
                r - x < 40 || r - x > 80 || b - y < 18 || b - y > 32)
                return Rectangle.Empty;
            double sx = (double)client.Width / w, sy = (double)client.Height / h;
            if (sx < .2 || sx > 12 || Math.Abs(sx - sy) > .035 * sx) return Rectangle.Empty;
            return Rectangle.FromLTRB((int)Math.Round(x * sx), (int)Math.Round(y * sy),
                (int)Math.Round(r * sx), (int)Math.Round(b * sy));
        }

        internal void Clear()
        {
            anchor = null;
            hover = false;
            if (!IsDisposed && Visible) Hide();
        }

        internal bool Place(string message)
        {
            if (message == null) { Clear(); return false; }
            anchor = message;
            Follow(null, EventArgs.Empty);
            return !IsDisposed && Visible;
        }

        private void Follow(object sender, EventArgs args)
        {
            if (IsDisposed || Disposing || anchor == null || host.IsDisposed || host.Disposing) return;
            Rectangle box = LocalBounds(anchor, host.ClientSize);
            if (!host.Visible || host.WindowState == FormWindowState.Minimized || box.IsEmpty)
            {
                if (Visible) Hide();
                return;
            }
            try
            {
                box.Location = host.PointToScreen(box.Location);
                if (Bounds != box) Bounds = box;
                if (Opacity != host.Opacity) Opacity = host.Opacity;
                if (!Visible) Show(host);
            }
            catch (System.ComponentModel.Win32Exception) { Clear(); }
            catch (InvalidOperationException) { Clear(); }
        }

        // Match the visible rounded button, including its click-through corners.
        protected override void OnSizeChanged(EventArgs e)
        {
            base.OnSizeChanged(e);
            int w = ClientSize.Width, h = ClientSize.Height;
            int d = (int)Math.Round(Math.Min(w, h) * .56);
            if (d < 2) return;
            using (var outline = new GraphicsPath())
            {
                outline.AddArc(0, 0, d, d, 180, 90);
                outline.AddArc(w - d, 0, d, d, 270, 90);
                outline.AddArc(w - d, h - d, d, d, 0, 90);
                outline.AddArc(0, h - d, d, d, 90, 90);
                outline.CloseFigure();
                Region = new Region(outline);
            }
        }

        protected override void OnMouseEnter(EventArgs e)
        {
            base.OnMouseEnter(e);
            hover = true;
            Invalidate();
        }
        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            hover = false;
            Invalidate();
        }
        protected override void OnMouseClick(MouseEventArgs e)
        {
            base.OnMouseClick(e);
            if (e.Button == MouseButtons.Left && Visible && anchor != null &&
                ClientRectangle.Contains(e.Location) && (Region == null || Region.IsVisible(e.Location)))
                expand();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            var area = ClientRectangle;
            if (area.Width < 2 || area.Height < 2) return;
            e.Graphics.Clear(hover ? Color.FromArgb(151, 249, 224) : Color.FromArgb(98, 227, 197));
            using (var font = new Font("Microsoft YaHei UI", area.Height * .51f, FontStyle.Bold, GraphicsUnit.Pixel))
                TextRenderer.DrawText(e.Graphics, "展开", font, area, Color.FromArgb(10, 35, 39),
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter |
                    TextFormatFlags.SingleLine | TextFormatFlags.NoPadding);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                host.LocationChanged -= Follow;
                host.ClientSizeChanged -= Follow;
                host.VisibleChanged -= Follow;
            }
            base.Dispose(disposing);
        }
    }
}
