"""Exercise only the C# preference class in memory. No Form, WebView or app startup."""

import os
import subprocess

import pytest

from backend.paths import ROOT


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows PowerShell 的 C# 编译器")
def test_window_opacity_persistence_and_validation(tmp_path):
    source = ROOT / "tools/windows/WindowOpacity.cs"
    script = r"""
$ErrorActionPreference = 'Stop'
$source = [System.IO.File]::ReadAllText($env:TEST_OPACITY_SOURCE)
$checks = @'
public static class OpacityCheck
{
    private static double value;
    private static void Apply(double input) { value = input; }
    private static void Expect(bool result)
    {
        if (!result) throw new InvalidOperationException("Unexpected opacity result.");
    }
    public static void Test(string profile)
    {
        var window = new AramMayhem.WindowOpacity(profile, false);
        Expect(window.Handle("\"opacity-status\"", Apply) == "opacity-100" && value == 1.0);
        window.Handle("\"opacity-preview-30\"", Apply);
        Expect(value == 0.3);
        Expect(window.Handle("\"opacity-status\"", Apply) == "opacity-100");
        Expect(window.Handle("\"opacity-save-65\"", Apply) == "opacity-65" && value == 0.65);
        foreach (string invalid in new string[]{"0","1","29","101","9999","10.2","-30","50/abc","00","70\n"})
        {
            Expect(window.Handle("\"opacity-save-"+invalid+"\"", Apply) == null && value == 0.65);
        }
        var demo = new AramMayhem.WindowOpacity(profile, true);
        Expect(demo.Handle("\"opacity-status\"", Apply) == "opacity-100" && value == 1.0);
        var reopened = new AramMayhem.WindowOpacity(profile, false);
        Expect(reopened.Handle("\"opacity-status\"", Apply) == "opacity-65" && value == 0.65);
        string file = Path.Combine(profile, "config", "window-opacity.local.txt");
        File.WriteAllText(file,"0");
        Expect(reopened.Handle("\"opacity-status\"", Apply) == "opacity-100" && value == 1.0);
        File.Delete(file);
        Directory.CreateDirectory(file);
        Expect(window.Handle("\"opacity-save-31\"", Apply) == "opacity-31-temporary" && value == 0.31);
        Expect(window.Handle("\"opacity-save-65\"", delegate(double v) {
            throw new NotSupportedException();
        }) == "opacity-unavailable");
    }
}
'@
Add-Type -TypeDefinition ($source + [Environment]::NewLine + $checks)
[OpacityCheck]::Test($env:TEST_OPACITY_HOME)
"""
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "TEST_OPACITY_SOURCE": str(source), "TEST_OPACITY_HOME": str(tmp_path)},
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
        check=True,
    )
