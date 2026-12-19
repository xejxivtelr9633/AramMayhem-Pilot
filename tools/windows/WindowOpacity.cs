using System;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;

namespace AramMayhem
{
    // The WebView can supply only a bounded percentage, never a path.
    internal sealed class WindowOpacity
    {
        private readonly string file;
        private static readonly Regex Command = new Regex(
            @"\A""opacity-(preview|save)-(100|[3-9][0-9])""\z", RegexOptions.CultureInvariant);

        internal WindowOpacity(string profile, bool demo)
        {
            file = Path.Combine(profile, "config", demo ? "demo-opacity.local.txt" : "window-opacity.local.txt");
        }

        private int Read()
        {
            int value;
            try
            {
                if (File.Exists(file) && new FileInfo(file).Length <= 16 &&
                    Int32.TryParse(File.ReadAllText(file).Trim(), NumberStyles.None,
                        CultureInfo.InvariantCulture, out value) && value >= 30 && value <= 100)
                    return value;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            return 100;
        }

        private bool Save(int value)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                File.WriteAllText(file, value.ToString(CultureInfo.InvariantCulture));
                return true;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        internal string Handle(string json, Action<double> apply)
        {
            if (String.IsNullOrEmpty(json) || json.Length > 32) return null;
            bool save = false, preview = false;
            int value;
            if (json == "\"opacity-status\"") value = Read();
            else
            {
                Match match = Command.Match(json);
                if (!match.Success) return null;
                value = Int32.Parse(match.Groups[2].Value, CultureInfo.InvariantCulture);
                preview = match.Groups[1].Value == "preview";
                save = !preview;
            }
            try { apply(value / 100.0); }
            catch (System.ComponentModel.Win32Exception) { return "opacity-unavailable"; }
            catch (NotSupportedException) { return "opacity-unavailable"; }
            if (preview) return null;
            return "opacity-" + value.ToString(CultureInfo.InvariantCulture) +
                (save && !Save(value) ? "-temporary" : "");
        }
    }
}
