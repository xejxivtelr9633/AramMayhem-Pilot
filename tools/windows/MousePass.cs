using System;
using System.Runtime.InteropServices;

namespace AramMayhem
{
    // Operate only on the host's top-level HWND. HTTRANSPARENT alone cannot
    // route input to another process. A layered transparent window can.
    internal sealed class MousePass
    {
        private const int ExStyle = -20, Layered = 0x80000, Transparent = 0x20;
        private const int Mask = Layered | Transparent;
        private const uint Alpha = 2;
        private IntPtr applied;
        private int original;

        [DllImport("user32.dll", EntryPoint = "GetWindowLongW", SetLastError = true)]
        private static extern int GetStyle(IntPtr window, int index);
        [DllImport("user32.dll", EntryPoint = "SetWindowLongW", SetLastError = true)]
        private static extern int SetStyle(IntPtr window, int index, int style);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetLayeredWindowAttributes(IntPtr window, uint color, byte alpha, uint flags);

        internal bool Active { get { return applied != IntPtr.Zero; } }

        internal bool Set(IntPtr window, bool enabled, double opacity)
        {
            if (window == IntPtr.Zero) return false;
            if (window != applied) applied = IntPtr.Zero;
            if (!enabled && !Active) return true;
            int style = GetStyle(window, ExStyle);
            if (!Active) original = style & Mask;
            if (enabled)
            {
                // WinForms removes WS_EX_LAYERED at 100%. Always set an explicit
                // alpha, even for a completely opaque, mouse-transparent mini.
                SetStyle(window, ExStyle, style | Mask);
                byte alpha = (byte)Math.Round(opacity * 255);
                if ((GetStyle(window, ExStyle) & Mask) == Mask &&
                    SetLayeredWindowAttributes(window, 0, alpha, Alpha))
                {
                    applied = window;
                    return true;
                }
            }
            int restored = (GetStyle(window, ExStyle) & ~Mask) | original;
            if (opacity < 1) restored |= Layered;
            SetStyle(window, ExStyle, restored);
            if ((GetStyle(window, ExStyle) & Transparent) != (original & Transparent))
            {
                applied = window;
                return false;
            }
            applied = IntPtr.Zero;
            return !enabled;
        }
    }
}
