using System;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using AramMayhem;

// Only synthetic windows on an inactive Windows desktop. Never switch desktops,
// send mouse input, open WebView or reference the application entry point.
internal static class MiniExpandTest
{
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr CreateDesktop(string name, IntPtr device, IntPtr mode,
        uint flags, uint access, IntPtr attributes);
    [DllImport("user32.dll")] static extern bool SetThreadDesktop(IntPtr desktop);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern int GetWindowLongW(IntPtr window, int index);

    static void Require(bool result, string detail)
    {
        if (!result) throw new Exception(detail);
    }

    static void VerifyHits(Rectangle box, IntPtr button, IntPtr background)
    {
        int x = box.Left + box.Width / 2, y = box.Top + box.Height / 2;
        foreach (Point p in new Point[] {
            new Point(x, y), new Point(box.Left, y), new Point(box.Right - 1, y),
            new Point(x, box.Top), new Point(x, box.Bottom - 1)
        }) Require(WindowFromPoint(p) == button, "missed button at " + p);
        foreach (Point p in new Point[] {
            new Point(box.Left - 1, y), new Point(box.Right, y),
            new Point(x, box.Top - 1), new Point(x, box.Bottom),
            box.Location, new Point(box.Right - 1, box.Bottom - 1),
            new Point(x - box.Width * 2, y), new Point(x, y + box.Height * 3)
        }) Require(WindowFromPoint(p) == background, "blocked underlying window at " + p);
    }

    static void CheckEditor()
    {
        string profile = Path.GetDirectoryName(Application.ExecutablePath);
        var layout = new WindowLayout(profile, false);
        using (var host = new Form())
        {
            host.AutoScaleMode = AutoScaleMode.None;
            host.StartPosition = FormStartPosition.Manual;
            host.Bounds = new Rectangle(15, 25, 508, 410);
            host.Show();
            var main = host.Bounds;
            layout.SaveMain(main);
            int saves = 0;
            Action<bool> changed = delegate(bool ok) { Require(ok, "editor save"); saves++; };
            using (var edit = new MiniLayoutEditor(host, layout, changed))
            {
                edit.Show(host);
                Application.DoEvents();
                Require(host.Visible && edit.Visible && edit.Owner == host && host.Bounds == main, "simultaneous windows");
                Require(edit.FormBorderStyle == FormBorderStyle.Sizable &&
                    (GetWindowLongW(edit.Handle,-20) & 0x20) == 0, "editor must receive drags");
                Require(edit.Bounds.Right == Screen.FromControl(host).WorkingArea.Right && saves == 0, "first preview");
                edit.Bounds = new Rectangle(82,134,472,229);
                var manual = edit.Bounds;
                // Raise the native form's drag-finished event without any real input.
                typeof(Form).GetMethod("OnResizeEnd", System.Reflection.BindingFlags.Instance |
                    System.Reflection.BindingFlags.NonPublic).Invoke(edit, new object[]{EventArgs.Empty});
                Require(saves == 1 && layout.Mini == manual, "save on release");
                Require(new WindowLayout(profile, false).Mini == manual, "save before closing");
                if (Environment.GetEnvironmentVariable("PILOT_COMPONENT_SHOTS") == "1")
                    using (var b = new Bitmap(edit.Width, edit.Height))
                    {
                        edit.DrawToBitmap(b, new Rectangle(Point.Empty, edit.Size));
                        b.Save(Path.Combine(".build","mini-layout-preview.png"),System.Drawing.Imaging.ImageFormat.Png);
                    }
                edit.Close();
                Require(saves == 1 && host.Bounds == main && layout.Saved() == main, "no duplicate save");
            }
            var next = new WindowLayout(profile, false);
            using (var edit = new MiniLayoutEditor(host, next, changed))
            {
                edit.Show(host);
                Application.DoEvents();
                Require(edit.Bounds == layout.Mini, "second preview uses the saved rectangle");
                using (var compact = new Form())
                {
                    compact.Show();
                    MiniPlacement.Apply(compact, host, next, false);
                    Require(compact.Bounds == edit.Bounds, "preview matches compact host exactly");
                    MiniPlacement.Apply(compact, host, next, true);
                    Require(compact.Bounds.Right == Screen.FromControl(host).WorkingArea.Right, "safe placement");
                    MiniPlacement.Apply(compact, host, next, false);
                    Require(compact.Bounds == edit.Bounds, "return to hand-sized mini");
                }
                edit.RestoreDefault();
                Require(next.Mini.IsEmpty && saves == 2 && edit.Bounds.Right ==
                    Screen.FromControl(host).WorkingArea.Right, "restore default preview");
                edit.Bounds = new Rectangle(45, 50, 422, 220);
                var final = edit.Bounds;
                edit.Close();
                Require(saves == 3 && new WindowLayout(profile, false).Mini == final, "save on close");
            }
        }
    }

    static void Check()
    {
        const string anchor = "\"mini-expand:390,196,324,4,382,31\"";
        int actions = 0;
        using (var background = new Form())
        using (var host = new Form())
        using (var view = new Panel())
        using (var button = new MiniExpand(host, delegate { actions++; }))
        {
            background.StartPosition = host.StartPosition = FormStartPosition.Manual;
            background.ShowInTaskbar = host.ShowInTaskbar = false;
            background.FormBorderStyle = host.FormBorderStyle = FormBorderStyle.None;
            background.Bounds = new Rectangle(0, 0, 940, 550);
            host.Bounds = new Rectangle(10, 20, 390, 196);
            view.Dock = DockStyle.Fill;
            host.Controls.Add(view);
            background.Show();
            host.Show();
            Application.DoEvents();
            Require(MiniExpand.LocalBounds(anchor, host.ClientSize) == new Rectangle(324, 4, 58, 27),
                "incorrect CSS mapping");
            foreach (string bad in new string[] {
                null, anchor + "x", anchor.Replace("324", "1"), anchor.Replace("382", "391"),
                anchor.Replace("324,4,382,31", "10,4,68,31"), anchor.Replace("196", "90"),
                anchor.Replace(",4,", ",-4,"), anchor.Replace(",4,382,31", ",22,382,49")
            })
            {
                Require(button.Place(anchor), "valid anchor");
                Require(!button.Place(bad) && !button.Visible, "stale button after rejected anchor");
            }
            var pass = new MousePass();
            foreach (bool pin in new bool[] { false, true })
            foreach (double scale in new double[] { .8, 1, 1.25, 1.5, 2 })
            foreach (double alpha in new double[] { 1, .30, .65, 1 })
            {
                host.TopMost = pin;
                host.ClientSize = new Size((int)Math.Round(390 * scale), (int)Math.Round(196 * scale));
                host.Opacity = alpha;
                Require(pass.Set(host.Handle, true, alpha), "pass-through");
                IntPtr foreground = GetForegroundWindow();
                Require(button.Place(anchor), "visible button");
                Application.DoEvents();
                Require(foreground == GetForegroundWindow(), "button stole focus");
                Require((GetWindowLongW(button.Handle, -20) & 0x08000020) == 0x08000000, "button style");
                var area = MiniExpand.LocalBounds(anchor, host.ClientSize);
                foreach (var location in new Point[] { new Point(20, 30), new Point(10, 10) })
                {
                    host.Location = location;
                    Application.DoEvents();
                    Require(button.Bounds == host.RectangleToScreen(area), "button did not follow host");
                    VerifyHits(button.Bounds, button.Handle, background.Handle);
                }
                button.Clear();
                Require(!button.Visible && pass.Set(host.Handle, false, alpha), "restore styles");
                var restored = host.PointToScreen(new Point(area.Left + 3, area.Top + 3));
                Require(WindowFromPoint(restored) == view.Handle, "stale overlay after expansion");
            }
            Require(actions == 0, "unexpected expansion without input");
        }
        CardScoresTest.Check();
        CheckEditor();
        Application.ExitThread();
    }

    public static int Main()
    {
        var desktop = CreateDesktop("mini-" + Guid.NewGuid().ToString("N"),
            IntPtr.Zero, IntPtr.Zero, 0, 0x1ff, IntPtr.Zero);
        if (desktop == IntPtr.Zero) return 2;
        Exception failure = null;
        var thread = new Thread(delegate()
        {
            try
            {
                Require(SetThreadDesktop(desktop), "could not isolate windows");
                Check();
            }
            catch (Exception e) { failure = e; }
        });
        thread.IsBackground = true;
        thread.SetApartmentState(ApartmentState.MTA);
        try
        {
            thread.Start();
            if (!thread.Join(12000)) return 3;
            if (failure == null) return 0;
            Console.Error.WriteLine(failure);
            return 1;
        }
        finally { CloseDesktop(desktop); }
    }
}
