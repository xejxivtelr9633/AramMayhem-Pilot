using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using AramMayhem;

// Called only inside MiniExpandTest's isolated, non-interactive desktop.
internal static class CardScoresTest
{
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point p);
    [DllImport("user32.dll")] static extern int GetWindowLongW(IntPtr handle, int index);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();

    static void Require(bool ok, string detail)
    {
        if (!ok) throw new Exception(detail);
    }

    static int Count()
    {
        int n = 0;
        foreach (Form f in Application.OpenForms)
            if (f is ScoreWindow && f.Visible) n++;
        return n;
    }

    static void CheckPaint(CardScore data, IntPtr background)
    {
        using (var view = new ScoreWindow())
        {
            var before = GetForegroundWindow();
            view.Place(data);
            Application.DoEvents();
            Require(view.Visible && view.Bounds == data.Box, "label position");
            Require(GetForegroundWindow() == before, "unexpected activation");
            const int flags = 0x080800A0;
            Require((GetWindowLongW(view.Handle, -20) & flags) == flags, "overlay styles");
            for (int x = 0; x < data.Box.Width; x += 7)
            for (int y = 0; y < data.Box.Height; y += 4)
            {
                var p = new Point(data.Box.X + x, data.Box.Y + y);
                Require(WindowFromPoint(p) == background, "label intercepted input at " + p);
            }
            using (var b = new Bitmap(data.Box.Width, data.Box.Height))
            {
                view.DrawToBitmap(b, view.ClientRectangle);
                int[] ink = new int[4];
                for (int y = 3; y < b.Height - 3; y++)
                for (int x = 3; x < b.Width - 3; x++)
                    if (b.GetPixel(x, y).G > 150)
                        ink[(x < b.Width * .46 ? 0 : 1) + (y < b.Height * .414 ? 0 : 2)]++;
                foreach (int value in ink) Require(value >= 10, "missing label or value");
                if (Environment.GetEnvironmentVariable("PILOT_COMPONENT_SHOTS") == "1")
                    b.Save(Path.Combine(".build", "score-" + b.Width + "-" + data.Flags + ".png"),
                        ImageFormat.Png);
            }
        }
    }

    internal static void Check()
    {
        IntPtr target;
        string valid = "1 0,-1600,-350,235,51,0,0,0 3,-805,-350,235,51,100,1000,7";
        var parsed = CardScore.Parse(valid, out target);
        Require(CardScore.Parse("1 0,620,816,341,66,83,549,1 2,1601,816,340,53,73,537,0", out target) != null,
            "aligned inner rails or shortened row rejected");
        Require(target.ToInt64() == 1 && parsed[0].RateText == "0.0%" &&
            parsed[1] == null && parsed[2] == null && parsed[3].RateText == "100.0%" &&
            parsed[3].Best && parsed[3].RateLabel == "全体胜率 · 小样本", "wire format");
        foreach (string bad in new[] { null, "-", "", "1", valid + ",x", valid + " extra",
            valid.Replace("3,-805", "0,-805"), valid.Replace("3,-805", "3,-1550"),
            valid.Replace("3,-805", "4,-805"), valid.Replace("100,1000", "101,1000"),
            valid.Replace("1000,7", "1001,7"), valid.Replace("1000,7", "-1,7"),
            valid.Replace("235,51", "9999,51"), valid.Replace("235,51", "235,1"),
            valid.Replace("-1600", "-2147483648"), new string('1', 400) })
            Require(CardScore.Parse(bad, out target) == null, "invalid payload accepted");

        using (var game = new Form())
        using (var host = new Form())
        {
            host.StartPosition = game.StartPosition = FormStartPosition.Manual;
            game.FormBorderStyle = host.FormBorderStyle = FormBorderStyle.None;
            game.ShowInTaskbar = host.ShowInTaskbar = false;
            game.Bounds = new Rectangle(0, 0, 980, 550);
            host.Bounds = new Rectangle(10, 20, 130, 68);
            game.Show();
            host.Show();
            Application.DoEvents();
            foreach (int h in new[] { 26, 28, 34, 51, 53, 66, 68, 102 })
            foreach (int f in new[] { 0, 1, 2, 6, 7 })
            {
                var item = new CardScore { Flags = f, Value = f == 1 ? 86 : 73,
                    Rate = f == 0 ? -1 : f == 7 ? 1000 : 547,
                    Box = new Rectangle(180, 130, h == 53 ? 340 : h == 66 ? 341 : (int)Math.Round(h * 4.62), h) };
                CheckPaint(item, game.Handle);
                if (f == 0) Require(item.RateText == "暂无", "missing data");
            }
            // There is no system foreground on a non-interactive desktop.
            // Substitute that one query. Geometry, hit tests and timers are native.
            IntPtr active = game.Handle;
            const string row = " 0,30,280,180,39,70,532,0 1,240,280,180,39,78,584,1" +
                " 2,450,280,180,39,45,-1,0 3,660,280,180,39,60,500,2";
            string message = game.Handle.ToString() + row;
            using (var scores = new CardScores(host, delegate { return active; }))
            {
                scores.Receive(message, Environment.TickCount);
                Require(Count() == 4, "four visible labels");
                active = host.Handle;
                scores.Receive(message.Replace(" 1,240,280,180,39,78,584,1", ""), Environment.TickCount);
                Require(Count() == 3, "only the rolling slot disappears");
                scores.Receive("-", Environment.TickCount);
                Require(Count() == 0, "selection closed");
                scores.Receive(message, Environment.TickCount - 1800);
                Require(Count() == 0, "expired queued result");
                scores.Receive(message.Replace("3,660", "3,930"), Environment.TickCount);
                Require(Count() == 0, "out of game bounds");
                scores.Receive(message, Environment.TickCount);
                Require(Count() == 4, "reopen");
                active = IntPtr.Zero;
                Thread.Sleep(130);
                Application.DoEvents();
                Require(Count() == 0, "foreground lost");
                active = game.Handle;
                scores.Receive(message, Environment.TickCount - 1080);
                Thread.Sleep(170);
                Application.DoEvents();
                Require(Count() == 0, "heartbeat timeout");
                scores.Receive(message, Environment.TickCount);
            }
            Require(Count() == 0, "orphan label on shutdown");
        }
    }
}
