using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Diagnostics;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Threading.Channels;

namespace Xyz;
static class Program {
    [STAThread]
    static void Main() {
        ApplicationConfiguration.Initialize();
#if NATIVE_TEST
        const string mutexPrefix = @"Local\XYZ-SSH-Test-";
#else
        const string mutexPrefix = @"Local\XYZ-SSH-";
#endif
        using var mutex = new Mutex(true, mutexPrefix + Environment.UserName, out bool primary);
        if (!primary) {
            MessageBox.Show("XYZ-SSH 已打开，请切换到现有窗口。", "XYZ-SSH");
            return;
        }
        Application.Run(new MainWindow());
    }
}

partial class MainWindow : Form {
    readonly WebView2 web = new() { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.FromArgb(244,243,241) };
    static readonly string App = AppContext.BaseDirectory;
#if NATIVE_TEST
    static readonly string Local = Environment.GetEnvironmentVariable("HXY_TEST_HOME")??throw new InvalidOperationException();
#else
    static readonly string Local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
#endif
    static readonly string Home = Path.Combine(Local,"XYZ-SSH");
    static readonly string SettingsPath = Path.Combine(Home,"config.json");
    static readonly UTF8Encoding Utf = new(false);
    static readonly JsonSerializerOptions Pretty = new() { WriteIndented=true,Encoder=System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
    readonly Channel<string> commands = Channel.CreateUnbounded<string>(new UnboundedChannelOptions { SingleReader=true, SingleWriter=true });
    Process? worker;
    bool quitting, ready, workerDead, settingsBroken;
    JsonObject config = new();
    static Stream Resource(string name) => Assembly.GetExecutingAssembly().GetManifestResourceStream(name)!;
    public MainWindow() {
        Text="XYZ-SSH "+Application.ProductVersion.Split('+')[0];
        Icon=new Icon(Resource("app.ico"));
        StartPosition=FormStartPosition.CenterScreen;
#if NATIVE_TEST
        ShowInTaskbar=false;Opacity=0;
#endif
        var display=Screen.PrimaryScreen!.WorkingArea;
        int Scaled(int pixels,int max)=>Math.Min((int)Math.Round(pixels*DeviceDpi/96.0),max);
        MinimumSize=new Size(Scaled(740,display.Width),Scaled(510,display.Height));
        Size=new Size(Scaled(1360,display.Width),Scaled(840,display.Height));
        Controls.Add(web);
        Shown+=async (_,_)=>await Boot();
        FormClosing+=(_,e)=>{
            if(!ready || quitting || e.CloseReason!=CloseReason.UserClosing)return;
            e.Cancel=true;
            _=web.CoreWebView2.ExecuteScriptAsync("window.xyzClose()");
        };
        FormClosed+=(_,_)=>{
            quitting=true;
            pendingPasswords.Clear();
            commands.Writer.TryComplete();
            try {
                if(worker!=null && !worker.HasExited){
                    worker.StandardInput.Close();
                    if(!worker.WaitForExit(1800))worker.Kill(true);
                }
            }catch(Exception){}
            worker?.Dispose();
        };
    }
    async Task Boot() {
        try {
            Directory.CreateDirectory(Home);
            LoadSettings();
            Launch();
            var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Home,"WebView"));
            await web.EnsureCoreWebView2Async(env);
            var c=web.CoreWebView2;
            c.Settings.AreDevToolsEnabled=false;
            c.Settings.AreDefaultContextMenusEnabled=false;
            c.Settings.IsPasswordAutosaveEnabled=false;
            c.Settings.IsGeneralAutofillEnabled=false;
            c.Settings.AreHostObjectsAllowed=false;
            c.Settings.IsZoomControlEnabled=false;
            c.Settings.IsStatusBarEnabled=false;
            c.Settings.AreBrowserAcceleratorKeysEnabled=false;
            c.Settings.IsBuiltInErrorPageEnabled=false;
            bool firstNavigation=true;
            c.NavigationStarting+=(_,e)=>{ 
                if(!firstNavigation || e.IsUserInitiated || e.IsRedirected)e.Cancel=true;
                firstNavigation=false;
            };
#if NATIVE_TEST
            void Log(string line)=>File.AppendAllText(Path.Combine(Local,"trace.txt"),line+"\n");
            c.NavigationStarting+=(_,e)=>Log("navigation "+e.Uri[..Math.Min(28,e.Uri.Length)]+" cancel "+e.Cancel);
            c.NavigationCompleted+=async(_,e)=>Log("loaded "+e.IsSuccess+" "+e.WebErrorStatus+" "+await c.ExecuteScriptAsync("[location.protocol,document.title,typeof window.receive,typeof window.ipc,document.querySelectorAll('.entry').length]"));
            c.WebMessageReceived+=(_,e)=>Log("message "+e.Source[..Math.Min(28,e.Source.Length)]);
#endif
            c.NewWindowRequested+=(_,e)=>e.Handled=true;
            c.PermissionRequested+=(_,e)=>e.State=CoreWebView2PermissionState.Deny;
            c.DownloadStarting+=(_,e)=>e.Cancel=true;
            c.WebMessageReceived+=(_,e)=>{
                if(e.Source!="about:blank")return;
                JsonObject? msg=null;
                try{
                    msg=JsonNode.Parse(e.WebMessageAsJson)?.AsObject();
                    if(msg!=null)Receive(msg);
                }catch(Exception){
                    if(msg?["op"]?.ToString()=="files")Send(new {type="fileError", id=msg["id"], message="文件操作未完成。"});
                    else if(msg?["op"]?.ToString()=="dbWork")Send(new {type="dbWorkError",id=msg["id"],requestId=msg["requestId"],message="数据库操作未完成，请检查保存路径和权限。"});
                    else Toast("操作失败，请核对路径和本机读写权限。");
                }
            };
            c.ProcessFailed+=(_,e)=>{
                if(e.ProcessFailedKind==CoreWebView2ProcessFailedKind.RenderProcessExited || e.ProcessFailedKind==CoreWebView2ProcessFailedKind.BrowserProcessExited){
                    ready=false;MessageBox.Show(this,"界面进程已退出，请重新打开 XYZ-SSH。",Text);Close();
                }
            };
            using var html=new StreamReader(Resource("ui.html"),Utf);
            c.NavigateToString(await html.ReadToEndAsync());
        }catch(Exception ex){
            MessageBox.Show(this,"启动失败，请确认程序文件完整，并检查 WebView2 运行库。\n"+ex.GetType().Name,Text,MessageBoxButtons.OK,MessageBoxIcon.Error);
            Close();
        }
    }
    void Launch() {
        var exe=Path.Combine(App,"XYZ-Core","XYZ-Core.exe");
        var info=new ProcessStartInfo(exe){
            WorkingDirectory=Path.GetDirectoryName(exe)!, UseShellExecute=false,
            RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true,
            CreateNoWindow=true, StandardInputEncoding=Utf, StandardOutputEncoding=Utf, StandardErrorEncoding=Utf
        };
        var p=worker=Process.Start(info)??throw new Exception();
        p.StandardInput.AutoFlush=true;
        p.BeginErrorReadLine();
        _=Task.Run(async ()=>{
            try{
                await foreach(var cmd in commands.Reader.ReadAllAsync())await p.StandardInput.WriteLineAsync(cmd);
            }catch(Exception){}
        });
        _=ReadMessages(p);
    }
    async Task ReadMessages(Process p) {
        try {
            while(await p.StandardOutput.ReadLineAsync() is string data){
                if(quitting)return;
                if(ready && data.Length>1){
                    if(pendingPasswords.Count>0)FinishPassword(data);
                    web.CoreWebView2.PostWebMessageAsJson(data);
                }
            }
        }catch(Exception){}
        if(!quitting){
            pendingPasswords.Clear();
            workerDead=true;
            if(ready)Send(new {type="offline"});
        }
    }
    void Send(object value)=>web.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(value));
    void Toast(string message)=>Send(new {type="toast",message});
    void Sync()=>Send(new {type="config",config=PublicConfig()});
    static string Field(JsonObject o,string k)=>o[k]?.ToString()??"";
    static JsonObject Project(JsonObject input) {
        var profiles=new JsonArray();
        var seen=new HashSet<string>();
        foreach(var n in input["profiles"]?.AsArray()??new JsonArray()) {
            if(n is not JsonObject p || string.IsNullOrWhiteSpace(Field(p,"host"))) continue;
            var record=new JsonObject();
            foreach(string key in new[]{"host","user","name","key","group"})record[key]=Field(p,key);
            record["port"]=int.TryParse(Field(p,"port"),out int v) && v>0 && v<=65535?v:22;
            record["rdp"]=Field(p,"rdp")=="true";
            if(!record["rdp"]!.GetValue<bool>()){
                var id=Field(p,"profileId");
                if(!Guid.TryParseExact(id,"N",out _)||!seen.Add(id))id=Guid.NewGuid().ToString("N");
                record["profileId"]=id;
                record["rememberPassword"]=Field(p,"rememberPassword")!="false";
            }
            record["autoAnalyze"]=Field(p,"autoAnalyze")!="false";
            record["deepAnalyze"]=Field(p,"deepAnalyze")=="true";
            record["analysisRoot"]=Field(p,"analysisRoot");
            profiles.Add(record);
        }
        var snips=new JsonArray();
        foreach(var n in input["snippets"]?.AsArray()??new JsonArray()){
            if(n is JsonObject item){
                var command=Field(item,"command");
                if(string.IsNullOrWhiteSpace(command))continue;
                snips.Add(new JsonObject {
                    ["title"]=Field(item,"title"), ["category"]=Field(item,"category"), ["command"]=command
                });
            }else if(n is JsonValue value && value.TryGetValue<string>(out var command))snips.Add(command);
        }
        var theme=Field(input,"theme");
        return new JsonObject {
            ["profiles"]=profiles,["snippets"]=snips,
            ["shortcutVersion"]=int.TryParse(Field(input,"shortcutVersion"),out var sv)?sv:0,
            ["terminalVersion"]=int.TryParse(Field(input,"terminalVersion"),out var tv)?tv:0,
            ["font"]=int.TryParse(Field(input,"font"),out int f)?Math.Clamp(f,10,32):15,
            ["theme"]=theme is "night" or "black" or "light" or "ocean"?theme:"light"
        };
    }
    static void WriteLocal(string dest,string content){
        string tmp=Path.Combine(Path.GetDirectoryName(dest)!,".xyz-"+Guid.NewGuid()+".tmp");
        try{ File.WriteAllText(tmp,content,Utf);File.Move(tmp,dest,true); }
        finally{ if(File.Exists(tmp))File.Delete(tmp); }
    }
    static void SaveReport(JsonObject message,string destination){
        var ext=Path.GetExtension(destination).ToLowerInvariant();
        if(ext is not (".md" or ".json"))throw new ArgumentException("报告格式错误");
        var content=ext==".md"?Field(message,"markdown"):message["report"]!.ToJsonString(Pretty);
        if(content.Length==0)throw new InvalidDataException();
        WriteLocal(destination,content);
    }
    void LoadSettings() {
        try {
            var disk=File.Exists(SettingsPath)?JsonNode.Parse(File.ReadAllText(SettingsPath,Utf))!.AsObject():new JsonObject();
            config=Project(disk);
            RetainPasswords(disk,config);
            if(!File.Exists(SettingsPath))SaveSettings();
        }catch(Exception){
            settingsBroken=true;
            config=Project(new JsonObject());
        }
    }
    void SaveSettings(){
        if(settingsBroken){Toast("原配置读取失败，已保留文件，本次改动仅在当前窗口有效。");return;}
        WriteLocal(SettingsPath,config.ToJsonString(Pretty));
    }
    void Receive(JsonObject m) {
        string op=Field(m,"op");
        if(!ready && op!="init")return;
        switch(op) {
            case "init":
                ready=true;Sync();
                if(workerDead)Send(new {type="offline"});
                if(settingsBroken)Toast("无法读取连接配置，未覆盖原文件。");
                OnUiReady();
                return;
            case "save":
                var next=Project(m["config"]!.AsObject());
                RetainPasswords(config,next);
                config=next;
                SaveSettings();return;
            case "quit":_=QuitAfterArchives();return;
            case "copy":
                var text=Field(m,"data");
                if(text.Length>0)Clipboard.SetText(text);
                return;
            case "paste":Send(new {type="paste",id=m["id"],message=Clipboard.GetText()});return;
            case "pickKey":
                using(var dialog=new OpenFileDialog{Title="选择私钥",Filter="私钥文件|*.*"}){
                    if(dialog.ShowDialog(this)==DialogResult.OK)Send(new {type="key",message=dialog.FileName});
                }
                return;
            case "archive":case "archiveRead":case "archiveList":case "archiveOpen":
                archiveTail=ProcessArchive(m,archiveTail);return;
            case "openUrl":OpenWebsite(Field(m,"url"));return;
            case "desktop":
                var host=Field(m,"host");
                if(!Regex.IsMatch(host,@"^[a-zA-Z0-9_\p{L}][a-zA-Z0-9_\p{L}.:-]{0,252}$") && !System.Net.IPAddress.TryParse(host,out _))return;
                if(!int.TryParse(Field(m,"port"),out int port) || port<1 || port>65535)return;
                if(host.Contains(':'))host="["+host+"]";
                Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"mstsc.exe")){UseShellExecute=false,ArgumentList={$"/v:{host}:{port}"}});
                return;
            case "export":
                var comparison=m["report"]?["format"]?.ToString() is "XYZ-SSH/compare/1" or "HXY-SSH/compare/1";
#if NATIVE_TEST
                var name=comparison?"comparison":"evidence";
                SaveReport(m,Path.Combine(Local,name+".json"));
                SaveReport(m,Path.Combine(Local,name+".md"));
#else
                using(var dlg=new SaveFileDialog{Title=comparison?"保存多机对照":"保存当前 SSH 分析报告",Filter="分析报告 (*.json)|*.json|Markdown 报告 (*.md)|*.md",FileName=(comparison?"XYZ-SSH-多机对照-":"XYZ-SSH-")+DateTime.Now.ToString("yyyyMMdd-HHmmss"),AddExtension=true}){
                    if(dlg.ShowDialog(this)!=DialogResult.OK)return;
                    var ext=Path.GetExtension(dlg.FileName).ToLowerInvariant();
                    if(ext is not (".md" or ".json")){Toast("请选择 .md 或 .json 文件。");return;}
                    SaveReport(m,dlg.FileName);
                    Toast("已保存本次分析报告。");
                }
#endif
                return;
            case "dbWork":
                m.Remove("localPath");
                if(Field(m,"action")=="export"){
                    var json=Field(m,"format")=="json";
                    var ext=json?".json":".csv";
#if NATIVE_TEST
                    m["localPath"]=Path.Combine(Local,"records"+ext);
#else
                    var stem=Regex.Replace(Field(m,"label"),@"[^\p{L}\p{N}_-]","_");
                    if(stem.Length>56)stem=stem[..56];
                    using var dlg=new SaveFileDialog{
                        Title="导出数据表到新文件",Filter=json?"JSON 文件 (*.json)|*.json":"CSV 文件 (*.csv)|*.csv",
                        FileName="XYZ-SSH-"+stem+"-"+DateTime.Now.ToString("yyyyMMdd-HHmmss"),
                        DefaultExt=ext[1..],AddExtension=true,OverwritePrompt=false,RestoreDirectory=true
                    };
                    if(dlg.ShowDialog(this)!=DialogResult.OK){
                        Send(new {type="dbWorkError",id=m["id"],requestId=m["requestId"],message="已取消导出。"});
                        return;
                    }
                    if(!Path.GetExtension(dlg.FileName).Equals(ext,StringComparison.OrdinalIgnoreCase)
                        ||File.Exists(dlg.FileName)||dlg.FileName.AsSpan(2).Contains(':')){
                        Send(new {type="dbWorkError",id=m["id"],requestId=m["requestId"],message="请选择尚不存在的 "+ext+" 文件。"});
                        return;
                    }
                    m["localPath"]=dlg.FileName;
#endif
                }
                break;
            case "files":
                m.Remove("localPath");
                var action=Field(m,"action");
                if(action is "upload" or "download") {
                    var leaf=Path.GetFileName(Field(m,"path"));
                    if(string.IsNullOrWhiteSpace(leaf)||leaf.IndexOfAny(Path.GetInvalidFileNameChars())>=0 || leaf.Length>160)leaf="download.bin";
                    using FileDialog picker=action=="upload"?new OpenFileDialog{Title="上传文件"}:new SaveFileDialog{Title="下载到新文件",FileName=leaf,OverwritePrompt=false};
                    if(picker.ShowDialog(this)!=DialogResult.OK){Send(new {type="fileError",id=m["id"],message="已取消。"});return;}
                    m["localPath"]=picker.FileName;
                }
                break;
            case "fileInspect":case "fileInspectStop":
            case "resize":case "input":case "ack":case "trust":case "stats":
            case "analyze":case "stopAnalysis":case "dbConnect":case "dbClose":case "dbPage":
            case "dbWorkStop":case "dbFilePage":case "dbFileCancel":case "sitePreview":case "siteStop":case "siteService":break;
            case "start":
                if(!workerDead && !PreparePassword(m))return;
                break;
            case "close":pendingPasswords.Remove(Field(m,"id"));break;
            default:return;
        }
        if(workerDead){Send(new {type="offline"});return;}
        commands.Writer.TryWrite(m.ToJsonString());
    }
    partial void OnUiReady();
}
