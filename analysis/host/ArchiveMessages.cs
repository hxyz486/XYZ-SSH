using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Xyz;
partial class MainWindow {
#if NATIVE_TEST
    ArchiveStore Archives => new(Local,Pretty);
#else
    ArchiveStore Archives => new(App,Pretty);
#endif
    Task archiveTail=Task.CompletedTask;
    async Task QuitAfterArchives(){
        if(quitting)return;
        quitting=true;
        await archiveTail;
        if(!IsDisposed)Close();
    }
    static void ShowExternal(string path){
#if NATIVE_TEST
        File.WriteAllText(Path.Combine(Local,"last-open.txt"),path,Utf);
#else
        Process.Start(new ProcessStartInfo(path){UseShellExecute=true,Verb="open"});
#endif
    }
    void OpenWebsite(string input){
        var url=WebsiteAddress.Validate(input);
        if(url==null){Toast("只能打开 HTTP 或 HTTPS 站点根地址和本机临时预览。");return;}
        try{ShowExternal(url);}
        catch(Exception){Toast("无法打开网页，请检查系统默认浏览器。");}
    }
    // Keep saves, lists and reads in UI order without blocking the SSH terminal.
    // Normal exit waits for pending writes even if their session has closed.
    async Task ProcessArchive(JsonObject message,Task previous){
        await previous;
        var op=Field(message,"op");
        var requestId=Field(message,"requestId");
        var id=message["id"];
        var key=Field(message,"key");
        try{
            object Run(){
                var store=Archives;
                switch(op){
                    case "archive":{
                        var data=message["report"] as JsonObject??throw new InvalidDataException("缺少本次分析数据。");
                        var entry=store.Save(data,Field(message,"markdown"));
                        return new {type="archived",requestId,id,entry.key,entry.path};
                    }
                    case "archiveRead":{
                        var entry=store.Read(key);
                        return new {type=op,requestId,id,key,entry.report,entry.path};
                    }
                    case "archiveList":{
                        var result=store.List();
                        return new {type=op,requestId,id,result.items,result.skipped,path=store.Root};
                    }
                    case "archiveOpen":{
                        var path=store.OpenDirectory(key);
                        ShowExternal(path);
                        return new {type=op,requestId,id,key,path};
                    }
                    default:throw new InvalidOperationException();
                }
            }
            var json=await Task.Run(()=>JsonSerializer.Serialize(Run()));
            if(!IsDisposed && ready)web.CoreWebView2.PostWebMessageAsJson(json);
        }catch(Exception ex){
            string detail=ex switch{
                InvalidDataException=>ex.Message,
                UnauthorizedAccessException=>"请检查软件目录下“分析数据”的读写权限。",
                JsonException=>"文件格式异常，请核对原文件。",
                FileNotFoundException or DirectoryNotFoundException=>"文件或目录不存在，请刷新历史记录。",
                _=>"请检查“分析数据”目录、磁盘剩余空间及文件占用情况。"
            };
            var error=(op=="archive"?"分析结果未能自动保存。":"访问分析数据失败。")+detail;
            if(!IsDisposed && ready)Send(new {type="archiveError",requestId,id,key,op,message=error});
        }
    }
}
