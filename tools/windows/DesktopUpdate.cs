using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace AramMayhem
{
    // The native window is the only entry point. Never expose an install/shutdown HTTP API.
    internal sealed class DesktopUpdate
    {
        private readonly int port;
        private readonly Action<string> send;
        private readonly Action close;
        private readonly CancellationToken lifetime;
        private Process worker;
        private TaskCompletionSource<bool> decision;
        private bool cancelling, requested, committed;
        private string state = "idle", prefix = "";

        internal DesktopUpdate(int port, Action<string> send, Action close, CancellationToken lifetime)
        {
            this.port = port;
            this.send = send;
            this.close = close;
            this.lifetime = lifetime;
            lifetime.Register(Cancel);
        }

        private void Publish(string next)
        {
            state = next;
            if (lifetime.IsCancellationRequested) return;
            try { send("upgrade:" + prefix + state); }
            catch (InvalidOperationException) { Cancel(); }
            catch (System.Runtime.InteropServices.COMException) { Cancel(); }
        }

        private void Cancel()
        {
            if (worker == null || committed || cancelling) return;
            cancelling = true;
            if (decision != null) decision.TrySetResult(false);
            try { worker.StandardInput.Close(); }
            catch (IOException) { }
            catch (InvalidOperationException) { }
        }

        private bool Write(byte command)
        {
            try
            {
                var input = worker.StandardInput.BaseStream;
                input.WriteByte(command);
                input.Flush();
                return true;
            }
            catch (IOException) { return false; }
            catch (InvalidOperationException) { return false; }
        }

        internal bool Handle(string message)
        {
            if (!message.StartsWith("\"upgrade-", StringComparison.Ordinal)) return false;
            if (message == "\"upgrade-status\"") Publish(state);
            else if (message == "\"upgrade-cancel\"")
            {
                if (worker != null && !requested && !committed)
                {
                    Publish("cancelling");
                    Cancel();
                }
            }
            else if (message == "\"upgrade-install\"")
            {
                if (worker != null && !cancelling && !requested &&
                    (state == "ready" || state == "blocked"))
                {
                    requested = Write((byte)'I');
                    if (requested)
                    {
                        Publish("preparing");
                        if (decision != null) decision.TrySetResult(true);
                    }
                    else Cancel();
                }
            }
            else if (worker == null)
            {
                Match m = Regex.Match(message,
                    "\\A\"upgrade-(github|proxy):([0-9]{1,5}\\.[0-9]{1,5}\\.[0-9]{1,5})\"\\z");
                if (m.Success) Run(m.Groups[1].Value, m.Groups[2].Value);
            }
            return true;
        }

        private async void Run(string source, string version)
        {
            prefix = version + ":" + source + ":";
            cancelling = requested = committed = false;
            string failure = "error:worker";
            using (var process = new Process())
            {
                worker = process;
                try
                {
                    Publish("checking");
                    if (cancelling) return;
                    var start = new ProcessStartInfo {
                        FileName = Path.Combine(RuntimeFiles.Root, "runtime", "python.exe"),
                        Arguments = "-B -X utf8 -m backend.upgrade_worker " + version + " " + source +
                            " " + port.ToString(CultureInfo.InvariantCulture) +
                            " " + Program.Port.ToString(CultureInfo.InvariantCulture),
                        WorkingDirectory = RuntimeFiles.Root,
                        UseShellExecute = false, CreateNoWindow = true,
                        RedirectStandardInput = true, RedirectStandardOutput = true,
                        RedirectStandardError = true, StandardOutputEncoding = new UTF8Encoding(false)
                    };
                    start.EnvironmentVariables["ARAM_MAYHEM_UPDATE_HOST"] =
                        System.Windows.Forms.Application.ExecutablePath;
                    process.StartInfo = start;
                    process.ErrorDataReceived += delegate { };
                    if (!process.Start()) return;
                    process.BeginErrorReadLine();
                    while (true)
                    {
                        var line = process.StandardOutput.ReadLineAsync();
                        // Do not time out a user's decision, only a worker that stops responding.
                        if (state == "ready" || state == "blocked")
                        {
                            decision = new TaskCompletionSource<bool>();
                            if (!requested && !cancelling) await Task.WhenAny(line, decision.Task);
                            decision = null;
                        }
                        if (!line.IsCompleted &&
                            await Task.WhenAny(line, Task.Delay(cancelling ? 5000 : 45000)) != line)
                        {
                            failure = "error:timeout";
                            break;
                        }
                        string frame = await line;
                        if (frame == null || cancelling || lifetime.IsCancellationRequested) break;
                        if (frame == "handoff")
                        {
                            if (!requested || !Write((byte)'Y')) break;
                            committed = true;
                            close();
                            return;
                        }
                        if (Regex.IsMatch(frame, @"\Aerror:[a-z]{1,24}\z"))
                        {
                            failure = frame;
                            break;
                        }
                        if (!Regex.IsMatch(frame,
                            @"\A(progress:[0-9]{1,9}:[0-9]{1,9}|verifying|ready|preparing|blocked)\z"))
                            break;
                        if (frame == "blocked") requested = false;
                        Publish(frame);
                    }
                }
                catch (Exception) { failure = "error:worker"; }
                finally
                {
                    bool stopped = cancelling;
                    Cancel();
                    worker = null;
                    if (!committed) Publish(stopped ? "cancelled" : failure);
                }
            }
        }
    }
}
