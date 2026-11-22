using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(root, "start-all.ps1");
        string logs = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            @"TamanKeetScouting\logs");
        try
        {
            if (!File.Exists(script))
                throw new FileNotFoundException("Falta start-all.ps1 junto al ejecutable.");

            var start = new ProcessStartInfo
            {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\"" +
                            (Array.IndexOf(args, "--no-browser") >= 0 ? " -NoBrowser" : ""),
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            using (var process = Process.Start(start))
            {
                process.WaitForExit();
                if (process.ExitCode != 0)
                    throw new InvalidOperationException("El inicio de los servicios falló. Registros: " + logs);
            }
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Iniciar Scouting", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
