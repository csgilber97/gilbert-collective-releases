using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading.Tasks;
using System.Drawing;
using System.Windows.Forms;

static class Bootstrap {
    static string DefaultRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "StemStudio");
    static bool Valid(string root) {
        return File.Exists(Path.Combine(root,"StemStudio.exe")) &&
               File.Exists(Path.Combine(root,"runtime","python.exe")) &&
               File.Exists(Path.Combine(root,"source","app.py"));
    }
    static string Unpack() {
        string stage = Path.Combine(Path.GetTempPath(),"StemStudioUpdate-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        string zip=Path.Combine(stage,"payload.zip");
        using(var input=Assembly.GetExecutingAssembly().GetManifestResourceStream("StemUpdate.zip"))
        using(var fout=File.Create(zip)) input.CopyTo(fout);
        ZipFile.ExtractToDirectory(zip,stage); File.Delete(zip);
        if(!File.Exists(Path.Combine(stage,"release-manifest.json")) ||
           !File.Exists(Path.Combine(stage,"apply_update.py"))) throw new Exception("Update package incomplete.");
        return stage;
    }
    static void CheckClosed(string root) {
        string prefix=Path.GetFullPath(root).TrimEnd('\\')+"\\";
        foreach(string name in new[]{"StemStudio","python","pythonw","ffmpeg","ffplay"}) {
            foreach(Process p in Process.GetProcessesByName(name)) {
                using(p) {
                    string path=null;
                    try { path=p.MainModule.FileName; } catch {}
                    if(path!=null && path.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))
                        throw new Exception("Close all Stem Studio windows and finish any recording or extraction, then click Update again.");
                }
            }
        }
    }
    static void Install(string root, string log) {
        if(!Valid(root)) throw new Exception("Select your existing Stem Studio installation folder.");
        CheckClosed(root);
        string stage=Unpack();
        try {
            var pi=new ProcessStartInfo {
                FileName=Path.Combine(root,"runtime","python.exe"),
                Arguments="-B \""+Path.Combine(stage,"apply_update.py")+"\"",
                WorkingDirectory=stage, UseShellExecute=false, CreateNoWindow=true,
                RedirectStandardOutput=true, RedirectStandardError=true
            };
            pi.EnvironmentVariables.Remove("PYTHONHOME");
            pi.EnvironmentVariables.Remove("PYTHONPATH");
            pi.EnvironmentVariables["PYTHONNOUSERSITE"]="1";
            pi.EnvironmentVariables["PYTHONUNBUFFERED"]="1";
            using(var sw=new StreamWriter(log,false)) using(var p=new Process()) {
                p.StartInfo=pi;
                var gate=new object();
                p.OutputDataReceived+=(sender,e)=>{if(e.Data!=null)lock(gate){sw.WriteLine(e.Data);sw.Flush();}};
                p.ErrorDataReceived+=(sender,e)=>{if(e.Data!=null)lock(gate){sw.WriteLine(e.Data);sw.Flush();}};
                p.Start(); p.BeginOutputReadLine(); p.BeginErrorReadLine(); p.WaitForExit();
                if(p.ExitCode!=0) throw new Exception("Update didn't complete. Your previous application is retained. See the log:\n"+log);
            }
        } finally { try{Directory.Delete(stage,true);}catch{} }
    }
    [STAThread] static int Main(string[] args) {
        if(args.Length==1 && args[0]=="--verify-payload") {
            string stage=Unpack();
            Directory.Delete(stage,true);
            return 0;
        }
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        var form=new Form{Text="Stem Studio • One-time update",StartPosition=FormStartPosition.CenterScreen,ClientSize=new Size(510,225),FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,BackColor=Color.FromArgb(25,31,41),ForeColor=Color.White};
        var title=new Label{Text="Enable automatic in-app updates",Font=new Font("Segoe UI",16,FontStyle.Bold),AutoSize=true,Location=new Point(18,17)};
        var desc=new Label{Text="Close Stem Studio first. The update keeps your recordings, projects, AI models and existing CUDA installation.",Location=new Point(20,56),Size=new Size(470,48)};
        var path=new TextBox{Text=DefaultRoot,Location=new Point(20,110),Size=new Size(375,25)};
        var browse=new Button{Text="Browse",Location=new Point(403,108),Size=new Size(85,28)};
        var status=new Label{Text="Ready",Location=new Point(20,151),Size=new Size(335,55)};
        var update=new Button{Text="Update",Location=new Point(375,161),Size=new Size(113,40),BackColor=Color.FromArgb(56,206,137),ForeColor=Color.Black,FlatStyle=FlatStyle.Flat};
        form.Controls.AddRange(new Control[]{title,desc,path,browse,status,update});
        browse.Click+=(s,e)=>{using(var d=new FolderBrowserDialog()){d.SelectedPath=path.Text;if(d.ShowDialog(form)==DialogResult.OK)path.Text=d.SelectedPath;}};
        bool busy=false;
        form.FormClosing+=(s,e)=>{if(busy)e.Cancel=true;};
        update.Click+=async (s,e)=>{
            if(busy)return;
            string root=path.Text;
            busy=true;update.Enabled=false;browse.Enabled=false;path.ReadOnly=true;
            string dir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"StemStudio");
            Directory.CreateDirectory(dir);string log=Path.Combine(dir,"update.log");
            status.Text="Installing and checking the new workspace…";
            try {
                await Task.Run(()=>Install(root,log));
                status.Text="Update complete. Opening Stem Studio…";
                Process.Start(new ProcessStartInfo{FileName=Path.Combine(root,"StemStudio.exe"),WorkingDirectory=root,UseShellExecute=true});
                busy=false;form.Close();
            } catch(Exception ex){status.Text="Update not completed.";MessageBox.Show(form,ex.Message,"Stem Studio",MessageBoxButtons.OK,MessageBoxIcon.Warning);}
            finally{busy=false;update.Enabled=true;browse.Enabled=true;path.ReadOnly=false;}
        };
        Application.Run(form); return 0;
    }
}
