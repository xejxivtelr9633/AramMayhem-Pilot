using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace AramMayhem
{
    internal sealed class PilotServer
    {
        private readonly Process child = new Process();
        private readonly TaskCompletionSource<string> ready = new TaskCompletionSource<string>();
        private bool started;
        internal event Action Stopped;
        internal event Action<string> ScoreLine;

        internal async Task<string> StartAsync(bool demo, int port, IntPtr panel, CancellationToken token)
        {
            string arguments = "-B -X utf8 -m backend.main --desktop";
            if (demo) arguments += " --mock";
            if (port != 0) arguments += " --port " + port.ToString(CultureInfo.InvariantCulture);
            var info = new ProcessStartInfo
            {
                FileName = Path.Combine(RuntimeFiles.Root, "runtime", "python.exe"),
                Arguments = arguments,
                WorkingDirectory = RuntimeFiles.Root,
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false)
            };
            info.EnvironmentVariables["ARAM_MAYHEM_HOME"] = RuntimeFiles.Profile;
            info.EnvironmentVariables["ARAM_MAYHEM_DATA"] = DataSetup.Folder;
            info.EnvironmentVariables["ARAM_MAYHEM_PANEL_HWND"] =
                panel.ToInt64().ToString(CultureInfo.InvariantCulture);
            child.StartInfo = info;
            child.EnableRaisingEvents = true;
            child.OutputDataReceived += delegate(object sender, DataReceivedEventArgs args)
            {
                const string scores = "PILOT_SCORES ";
                if (!demo && args.Data != null && args.Data.StartsWith(scores, StringComparison.Ordinal))
                {
                    var callback = ScoreLine;
                    if (callback != null) callback(args.Data.Substring(scores.Length));
                    return;
                }
                const string prefix = "PILOT_READY ";
                if (args.Data == null || !args.Data.StartsWith(prefix, StringComparison.Ordinal)) return;
                int actual;
                if (Int32.TryParse(args.Data.Substring(prefix.Length), out actual) &&
                    actual >= 1024 && actual <= 65535 && (port == 0 || actual == port))
                    ready.TrySetResult("http://127.0.0.1:" + actual.ToString(CultureInfo.InvariantCulture) + "/");
            };
            // Drain without forwarding provider responses, local paths or tokens.
            child.ErrorDataReceived += delegate { };
            child.Exited += delegate
            {
                ready.TrySetResult(null);
                Action handler = Stopped;
                if (handler != null) handler();
            };
            token.ThrowIfCancellationRequested();
            started = child.Start();
            if (!started) throw new InvalidOperationException();
            child.BeginOutputReadLine();
            child.BeginErrorReadLine();
            Task winner = await Task.WhenAny(ready.Task, Task.Delay(45000, token));
            token.ThrowIfCancellationRequested();
            if (winner != ready.Task) throw new TimeoutException();
            if (ready.Task.Result == null) throw new InvalidOperationException();
            return ready.Task.Result;
        }

        internal void Close()
        {
            if (!started) { child.Dispose(); return; }
            try
            {
                // EOF lets uvicorn close WebSockets, workers and any active data refresh.
                if (!child.HasExited)
                {
                    try { child.StandardInput.Close(); }
                    catch (IOException) { }
                    if (!child.WaitForExit(7000) && !child.HasExited)
                        child.Kill();
                }
            }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
            finally { child.Dispose(); }
        }
    }
}
