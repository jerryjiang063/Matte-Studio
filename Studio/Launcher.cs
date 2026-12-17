using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using System.Text;

class StudioStart {
    [STAThread]
    public static int Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory;
        try {
            string app=Path.Combine(root,@"Studio\main.py");
            string python=Path.Combine(root,@".venv\Scripts\pythonw.exe");
            if (!File.Exists(app) || !File.Exists(python))
                throw new FileNotFoundException("Run setup.cmd first. Keep MatteStudio.exe beside the Studio directory.");
            var options=new StringBuilder("-B -s -E -X utf8 \""+app+"\"");
            foreach(string arg in args) {
                string item=Path.GetFullPath(arg);
                if (File.Exists(item) || Directory.Exists(item)) options.Append(" \""+item.TrimEnd('\\')+"\"");
            }
            var start=new ProcessStartInfo(python,options.ToString());
            start.WorkingDirectory=root;
            start.UseShellExecute=false;
            start.CreateNoWindow=true;
            start.EnvironmentVariables.Remove("QT_PLUGIN_PATH");
            start.EnvironmentVariables.Remove("QT_QPA_PLATFORM_PLUGIN_PATH");
            using(var p=Process.Start(start)) {
                p.WaitForExit();
                if(p.ExitCode!=0) throw new Exception("Matte Studio exited unexpectedly. Check studio.log in the runtime logs directory.");
            }
            return 0;
        } catch(Exception e) {
            MessageBox.Show(e.Message,"Matte Studio",MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
