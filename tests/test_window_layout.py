"""Test layout in memory and native hit testing on a separate, inactive desktop."""

import os
import subprocess
from pathlib import Path

import pytest

from backend.paths import ROOT


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows PowerShell 的 C# 编译器")
def test_window_layout_in_memory(tmp_path):
    source = ROOT / "tools/windows/WindowLayout.cs"
    script = r"""
$ErrorActionPreference = 'Stop'
$source = [System.IO.File]::ReadAllText($env:TEST_LAYOUT_SOURCE)
$checks = @'
public static class LayoutCheck
{
    private static void Expect(bool result, string label)
    {
        if (!result) throw new InvalidOperationException(label);
    }
    public static void Test(string profile)
    {
        var layout = new AramMayhem.WindowLayout(profile, false);
        var screen = new Rectangle(0, 0, 2560, 1440);
        var work = new Rectangle(0, 0, 2560, 1400);
        Expect(layout.Saved().IsEmpty && layout.Percent == 100, "clean profile");
        Expect(layout.Handle("\"avoid-four-status\"") == "avoid-four-on", "opt out by preference");
        Expect(layout.Handle("\"avoid-four-off\"") == "avoid-four-off", "disable four-card move");
        Expect(!new AramMayhem.WindowLayout(profile, false).AvoidFour, "remember opt out");
        Expect(new AramMayhem.WindowLayout(profile, true).AvoidFour, "separate demo preference");
        Expect(layout.Handle("\"avoid-four-on-x\"") == null && !layout.AvoidFour, "exact commands only");
        Expect(layout.AutoMini && layout.Handle("\"auto-mini-status\"") == "auto-mini-on",
            "new and upgraded profiles default to compact on game entry");
        Expect(layout.Handle("\"auto-mini-off\"") == "auto-mini-off", "disable game entry");
        Expect(!new AramMayhem.WindowLayout(profile, false).AutoMini, "remember disabled");
        Expect(new AramMayhem.WindowLayout(profile, true).AutoMini, "separate profiles");
        Expect(layout.Handle("\"auto-mini-on-extra\"") == null && !layout.AutoMini, "no partial messages");
        Expect(layout.PassMouse && layout.Handle("\"mini-pass-status\"") == "mini-pass-on",
            "mouse pass-through on for upgrades and new installs");
        Expect(layout.Handle("\"mini-pass-off\"") == "mini-pass-off", "opt out");
        Expect(!new AramMayhem.WindowLayout(profile, false).PassMouse, "remember interactive mini");
        Expect(new AramMayhem.WindowLayout(profile, true).PassMouse, "demo is independent");
        Expect(layout.Handle("\"mini-pass-on-extra\"") == null && !layout.PassMouse, "strict commands");
        Expect(layout.Handle("\"mini-pass-on\"") == "mini-pass-on" && !layout.AutoMini,
            "mouse control is independent of auto mini");
        var entry = new AramMayhem.PanelMode();
        entry.Request("game-start", true, layout.AutoMini);
        Expect(!entry.Compact, "no automatic game entry when disabled");
        entry.Request("four-blocked", true, layout.AutoMini);
        Expect(entry.Message == "mini-auto", "four-card option remains independent");
        entry.Request("four-end", true, layout.AutoMini);
        Expect(!entry.Compact, "restore after temporary avoidance");
        entry.Request("game-end", true, layout.AutoMini);
        Expect(layout.Handle("\"auto-mini-on\"") == "auto-mini-on", "enable and save");
        Expect(new AramMayhem.WindowLayout(profile, false).AutoMini, "remember enabled");
        entry.Request("game-start", false, layout.AutoMini);
        Expect(entry.Message == "mini-on", "entry does not depend on four-card mode");
        entry.Request("four-blocked", true);
        Expect(entry.Compact && entry.SafeCorner, "custom compact can obstruct a card too");
        entry.Request("four-visible", true);
        Expect(entry.SafeCorner, "keep temporary corner through rerolls");
        entry.Request("four-end", true);
        Expect(!entry.SafeCorner, "release the saved position after the last card");
        Expect(entry.Message == "mini-on", "keep full-game mini after the offer");
        entry.Request("mini-off", true);
        entry.Request("game-start", true, layout.AutoMini);
        Expect(!entry.Compact, "repeated start cannot undo manual expansion");
        entry.Request("game-end", true);
        entry.Request("game-start", true, layout.AutoMini);
        Expect(entry.Compact, "next game opens in mini again");
        entry.Request("game-end", true);
        Expect(!entry.Compact, "leave mini on game end");
        var mode = new AramMayhem.PanelMode();
        mode.Request("four-blocked", layout.AvoidFour);
        Expect(!mode.Compact, "disabled");
        mode.Request("four-end", false);
        Expect(layout.Handle("\"avoid-four-on\"") == "avoid-four-on", "enable four-card move");
        mode.Request("four-visible", true);
        Expect(!mode.Compact, "already visible");
        mode.Request("four-blocked", true);
        Expect(mode.Message == "mini-auto", "temporarily make room");
        for (int i = 0; i < 3; i++) {
            mode.Request("four-visible", true);
            Expect(mode.Message == "mini-auto", "stay clear during reroll");
            mode.Request("four-blocked", true);
        }
        mode.Request("four-end", true);
        Expect(mode.Message == "mini-off", "restore after the row disappears");
        mode.Request("four-blocked", true);
        mode.Request("mini-off", true);
        mode.Request("four-visible", true);
        mode.Request("four-blocked", true);
        Expect(!mode.Compact, "manual expansion wins for this offer");
        mode.Request("four-end", true);
        mode.Request("four-blocked", true);
        Expect(mode.Message == "mini-auto", "next row can trigger again");
        mode.Request("four-end", true);
        mode.Request("mini-on", true);
        mode.Request("four-blocked", true);
        mode.Request("four-end", true);
        Expect(mode.Message == "mini-on", "keep a manually opened mini window");
        mode.Request("mini-off", true);
        mode.Request("arbitrary-command", true);
        Expect(!mode.Compact, "no unknown window commands");
        var first = AramMayhem.WindowLayout.MainBounds(layout.Saved(), screen, work, 1);
        Expect(first == new Rectangle(12, 0, 584, 900), "top-left");
        var side = new Rectangle(-1920, -100, 1920, 1040);
        var moved = new Rectangle(-1600, 130, 812, 715);
        layout.SaveMain(moved);
        var next = new AramMayhem.WindowLayout(profile, false);
        Expect(next.Saved() == moved, "preserve user size and negative origin");
        Expect(AramMayhem.WindowLayout.MainBounds(next.Saved(), side, side, 1.25) == moved,
            "restore second monitor");
        Expect(AramMayhem.WindowLayout.MainBounds(next.Saved(), screen, work, 1) == first,
            "unplugged display");
        var reduced = new Rectangle(68, 39, 960, 650);
        var clipped = AramMayhem.WindowLayout.MainBounds(
            new Rectangle(415, 40, 1100, 982), screen, reduced, 1.5);
        Expect(clipped == reduced, "clamp after resolution or taskbar change");
        Expect(new AramMayhem.WindowLayout(profile, true).Saved().IsEmpty, "separate demo");
        double zoom;
        var mini = layout.CompactBounds(screen, work, new Size(16, 39), 1, out zoom);
        Expect(mini.Width == 536 && mini.Right == 2560 && mini.Top == 0 && mini.Bottom < 316,
            "QHD readable and clear of the normal icon");
        var leftWindow = new Rectangle(19, 0, 570, 893);
        for (int i = 0; i < 4; i++) {
            var glyph = new Rectangle(435 + i*490, 317, 220, 197);
            Expect(leftWindow.IntersectsWith(glyph) == (i == 0), "occluded main window");
            Expect(!mini.IntersectsWith(glyph), "all four exposed");
        }
        layout.BeforeCompact = leftWindow;
        layout.SaveMain(mini);
        Expect(layout.Saved() == leftWindow, "automatic layout cannot replace main placement");
        layout.BeforeCompact = Rectangle.Empty;
        Expect(Math.Abs(zoom - 4.0 / 3) < 0.0001, "increase text scale");
        layout.BeforeCompact = moved;
        layout.SaveMain(mini);
        Expect(layout.Saved() == moved, "close from compact");
        layout.BeforeCompact = Rectangle.Empty;
        layout.SaveMain(Rectangle.Empty);
        Expect(layout.Saved() == moved, "ignore invalid restore rectangle");
        Expect(layout.Handle("\"mini-size-status\"") == "mini-size-100", "initial control status");
        Expect(layout.Handle("\"mini-size-save-130\"") == "mini-size-130", "save size");
        foreach (string v in new string[]{"75","151","123","-80","130.0","80/a","100\n","0100","999999999"})
            Expect(layout.Handle("\"mini-size-save-"+v+"\"") == null && layout.Percent == 130,
                "reject invalid percent");
        Expect(new AramMayhem.WindowLayout(profile, false).Percent == 130, "remember scale");
        Expect(new AramMayhem.WindowLayout(profile, true).Percent == 100, "independent demo scale");
        foreach (Rectangle r in new Rectangle[] {
            new Rectangle(0,0,1280,720), new Rectangle(-1920,-100,1920,1080),
            screen, new Rectangle(0,0,3440,1440), new Rectangle(0,0,3840,2160)})
        foreach (double dpi in new double[] {1, 1.25, 1.5, 2})
        {
            var chrome = new Size((int)(16*dpi), (int)(39*dpi));
            Rectangle area = new Rectangle(r.Left, r.Top + 40, r.Width - 42, r.Height - 40);
            int lastWidth = 0;
            foreach (int percent in new int[] {80, 100, 115, 130, 150})
            {
                layout.Handle("\"mini-size-save-"+percent+"\"");
                var box = layout.CompactBounds(r, area, chrome, dpi, out zoom);
                Expect(area.Contains(box) && box.Right == area.Right && box.Top == area.Top,
                    "honor work area");
                Expect(box.Width >= lastWidth && zoom > 0, "nondecreasing size");
                if (r.Height >= 1080) Expect(box.Width > lastWidth, "increase width and scale");
                lastWidth = box.Width;
                double w = (box.Width - chrome.Width)/(zoom*dpi);
                double h = (box.Height - chrome.Height)/(zoom*dpi);
                Expect(w >= 389.9 && w < 392 && h >= 99.9 && h < 198, "visible CSS layout");
            }
        }
        string config = Path.Combine(profile, "config");
        var custom = new Rectangle(-1620, -53, 638, 285);
        var chromeSize = new Size(16,39);
        Expect(layout.Mini.IsEmpty && layout.SaveMini(custom), "save a custom layout");
        next = new AramMayhem.WindowLayout(profile,false);
        Expect(next.Mini == custom && next.Percent == 100 && next.Saved() == moved,
            "separate main and mini rectangles survive restart");
        Expect(next.CompactBounds(side,side,chromeSize,1.25,out zoom) == custom,
            "exact dimensions on a negative monitor");
        Expect(next.CompactBounds(screen,work,chromeSize,1,out zoom) == mini,
            "missing display falls back to safe corner");
        Expect(next.Mini == custom, "fallback never overwrites manual bounds");
        Expect(next.CompactBounds(side,side,chromeSize,1,out zoom,true).Right == side.Right &&
            next.CompactBounds(side,side,chromeSize,1,out zoom) == custom,
            "temporary placement restores custom compact");
        Expect(new AramMayhem.WindowLayout(profile,true).Mini.IsEmpty, "independent demo bounds");
        Expect(next.Handle("\"mini-size-save-125\"") == "mini-size-125", "scale hand-sized mini");
        next = new AramMayhem.WindowLayout(profile,false);
        var bigger = next.CompactBounds(side,side,chromeSize,1.25,out zoom);
        Expect(bigger.Right == custom.Right && bigger.Top == custom.Top && bigger.Width > custom.Width &&
               bigger.Height > custom.Height && next.Percent == 125, "scale from top right after restart");
        next.Handle("\"mini-size-save-100\"");
        Expect(next.CompactBounds(side,side,chromeSize,1.25,out zoom) == custom, "no rounding drift");
        foreach (Rectangle box in new Rectangle[] {
            new Rectangle(9,12,407,140), new Rectangle(510,600,1600,182),
            new Rectangle(500,245,324,840), new Rectangle(-30,-20,4200,2800)})
        foreach (double dpi in new double[] {1,1.25,1.5,2,2.5})
        {
            var chrome = new Size((int)(16*dpi), (int)(39*dpi));
            next.SaveMini(box);
            var result = next.CompactBounds(screen,work,chrome,dpi,out zoom);
            Expect(work.Contains(result), "custom clamp to work area");
            Expect((result.Width-chrome.Width)/(zoom*dpi) >= 389.9 &&
                (result.Height-chrome.Height)/(zoom*dpi) >= 99.9, "minimum CSS viewport");
        }
        Expect(!next.SaveMini(Rectangle.Empty), "empty rectangle rejected");
        Expect(next.ResetMini(), "restore automatic placement");
        next = new AramMayhem.WindowLayout(profile,false);
        Expect(next.Mini.IsEmpty && next.Percent == 100 && next.Saved() == moved, "reset only mini");
        string miniFile = Path.Combine(config, "window-mini-bounds.local.txt");
        foreach (string bad in new string[] {"-1", "0,0,100,100", "120,120,12,120,100", "8,8,300,200,111",
            "-1,2,3,4,5,6", new String('7', 120)})
        {
            File.WriteAllText(miniFile, bad);
            Expect(new AramMayhem.WindowLayout(profile,false).Mini.IsEmpty, "malformed mini ignored");
        }
        File.Delete(miniFile);
        Directory.CreateDirectory(miniFile);
        Expect(!next.SaveMini(custom) && next.Mini == custom && next.Saved() == moved,
            "unwritable custom layout is session only");
        string boundsFile = Path.Combine(config, "window-bounds.local.txt");
        foreach (string bad in new string[] {"-1", "9,9,0,0", "0,0,xx,x", "2147483647,0,584,900",
            new String('7', 120)})
        {
            File.WriteAllText(boundsFile, bad);
            Expect(layout.Saved().IsEmpty, "malformed or oversized profile");
        }
        string sizeFile = Path.Combine(config, "window-mini-size.local.txt");
        File.WriteAllText(sizeFile, "-100");
        Expect(new AramMayhem.WindowLayout(profile, false).Percent == 100, "malformed size");
        File.Delete(sizeFile);
        Directory.CreateDirectory(sizeFile);
        Expect(layout.Handle("\"mini-size-save-105\"") == "mini-size-105-temporary",
            "no crash with read-only profile");
        string autoFile = Path.Combine(config, "window-auto-mini.local.txt");
        File.Delete(autoFile);
        Directory.CreateDirectory(autoFile);
        Expect(layout.Handle("\"auto-mini-off\"") == "auto-mini-off-temporary" && !layout.AutoMini,
            "unwritable game entry setting applies for this session");
    }
}
'@
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition ($source + [Environment]::NewLine + $checks)
[LayoutCheck]::Test($env:TEST_LAYOUT_HOME)
"""
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "TEST_LAYOUT_SOURCE": str(source), "TEST_LAYOUT_HOME": str(tmp_path)},
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
        check=True,
    )


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows")
def test_pass_through_native_styles_on_hidden_test_handle():
    # Never load the app, its WebView or game. No cursor movement or synthetic input.
    script = r"""
$ErrorActionPreference = 'Stop'
$source = [System.IO.File]::ReadAllText($env:TEST_PASS_SOURCE)
$checks = @'
public static class PassCheck {
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr CreateWindowEx(int ex, string cls, string text, int style, int x, int y,
        int w, int h, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
    [DllImport("user32.dll")] static extern bool DestroyWindow(IntPtr window);
    [DllImport("user32.dll")] static extern int GetWindowLongW(IntPtr window, int index);
    [DllImport("user32.dll")] static extern bool GetLayeredWindowAttributes(
        IntPtr window, out uint color, out byte alpha, out uint flags);
    public static void Test() {
        foreach (int start in new int[]{0x80,0x80080}) {
            var w = CreateWindowEx(start,"STATIC","",unchecked((int)0x80000000),0,0,1,1,
                IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);
            if (w == IntPtr.Zero) throw new Exception("test HWND");
            try {
                int before = GetWindowLongW(w,-20);
                var pass = new AramMayhem.MousePass();
                foreach (var opacity in new double[]{1,0.5,0.3,1}) {
                    byte alpha; uint color,flags;
                    if (!pass.Set(w,true,opacity) || !pass.Active ||
                        GetWindowLongW(w,-20)!=(before|0x80020) ||
                        !GetLayeredWindowAttributes(w,out color,out alpha,out flags) ||
                        (flags & 2)==0 || alpha!=(byte)Math.Round(opacity*255))
                        throw new Exception("pass-through/opacity");
                }
                if (!pass.Set(w,false,1) || pass.Active || GetWindowLongW(w,-20)!=before)
                    throw new Exception("restore style");
                if (!pass.Set(w,true,.75) || !pass.Set(w,false,.75) ||
                    GetWindowLongW(w,-20)!=(before|0x80000)) throw new Exception("restore opacity");
            } finally { DestroyWindow(w); }
        }
    }
}
'@
Add-Type -TypeDefinition ($source + [Environment]::NewLine + $checks)
[PassCheck]::Test()
"""
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "TEST_PASS_SOURCE": str(ROOT / "tools/windows/MousePass.cs")},
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
        check=True,
    )


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows")
def test_only_expand_button_receives_hits(tmp_path):
    """Compile only the overlay helpers. No game, application or input events."""
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    probe = tmp_path / "MiniExpandTest.exe"
    subprocess.run(
        [
            csc,
            "/nologo",
            "/warnaserror+",
            "/target:exe",
            "/r:System.Drawing.dll",
            "/r:System.Windows.Forms.dll",
            f"/out:{probe}",
            ROOT / "tools/windows/MousePass.cs",
            ROOT / "tools/windows/MiniExpand.cs",
            ROOT / "tools/windows/MiniLayoutEditor.cs",
            ROOT / "tools/windows/WindowLayout.cs",
            ROOT / "tools/windows/CardScores.cs",
            ROOT / "tests/windows/CardScoresTest.cs",
            ROOT / "tests/windows/MiniExpandTest.cs",
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
        check=True,
    )
    subprocess.run([probe], creationflags=subprocess.CREATE_NO_WINDOW, timeout=20, check=True)
