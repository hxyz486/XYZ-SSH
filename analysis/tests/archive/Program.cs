using System.Text.Json;
using System.Text.Json.Nodes;
using Xyz;

static void Check(bool ok,string name){
    if(!ok)throw new InvalidOperationException(name);
}
static void Reject(Action fn){
    try{fn();}
    catch(Exception ex) when(ex is InvalidDataException or IOException or UnauthorizedAccessException or JsonException){return;}
    throw new InvalidOperationException("Expected archive rejection.");
}
var temp=Directory.CreateTempSubdirectory("hxy-archive-tests-");
var options=new JsonSerializerOptions{WriteIndented=true};
var store=new ArchiveStore(temp.FullName,options);
var sample=JsonNode.Parse("""
    {"name":"中文站点","server":{"host":"127.0.0.1","port":8888},"mode":"quick",
     "timestamp":"2026-12-22T08:00:00Z","root":"/","collection":{"stages":[]},
     "basicInfo":[{"title":"系统版本","value":"测试"}]}
    """)!.AsObject();
const string markdown="# 中文\n\n测试\n";
try{
    Check(store.List().items.Count==0,"empty archive");
    var first=store.Save(sample,markdown);
    Check(first.key.StartsWith("中文站点_127.0.0.1_8888/"),"name");
    Check(store.OpenDirectory(first.key)==first.path && store.OpenDirectory("")==store.Root,"folder");
    Check(File.ReadAllText(Path.Combine(first.path,"report.md"))==markdown,"Markdown");
    Check(JsonNode.DeepEquals(JsonNode.Parse(File.ReadAllText(Path.Combine(first.path,"collection.json"))),sample["collection"]),"collection");
    Check(JsonNode.DeepEquals(store.Read(first.key).report,sample),"read");
    sample["mode"]="deep";
    var second=store.Save(sample,markdown);
    var (list,skipped)=store.List();
    Check(skipped==0 && list.Count==2 && list[0].key==second.key && list[1].mode=="quick","ordering");
    Check(first.path!=second.path,"collision");
    foreach(var bad in new[]{"../"+first.key,"./"+first.key,first.key+"/..",first.key.Replace('/','\\'),"A:/"+first.key.Split('/')[1],"../20261010_111111_000000","CON.txt/20261010_111111_000000"})
        Reject(()=>store.OpenDirectory(bad));
    foreach(var tricky in new[]{"../..\\file:stream","CON.test","LPT1.foo","...","😀*.?<>",new string('字',300)}){
        sample["name"]=tricky;
        sample["server"]!["host"]="::1";
        var record=store.Save(sample,markdown);
        Check(Path.GetDirectoryName(Path.GetDirectoryName(record.path))==store.Root,"inside root");
        Check(store.Read(record.key).report["name"]!.ToString()==tricky,"name preserved");
    }
    File.AppendAllText(Path.Combine(first.path,"analysis.json")," ");
    Reject(()=>store.Read(first.key));
    File.WriteAllText(Path.Combine(first.path,"index.json"),"{");
    var damaged=store.List();
    Check(damaged.skipped==1 && damaged.items.Count==7,"history resilient to damage");
    var broken=new ArchiveStore(temp.FullName,new JsonSerializerOptions{MaxDepth=1});
    Reject(()=>broken.Save(sample,markdown));
    Check(!Directory.EnumerateDirectories(store.Root,".pending-*",SearchOption.AllDirectories).Any(),"rollback");
    var blockedPath=Directory.CreateDirectory(Path.Combine(temp.FullName,"blocked"));
    var blocked=new ArchiveStore(blockedPath.FullName,options);
    File.WriteAllText(blocked.Root,"original");
    Reject(()=>blocked.Save(sample,markdown));
    Check(File.ReadAllText(blocked.Root)=="original","existing file preserved");
    var linkPath=Path.Combine(store.Root,"link");
    try{
        Directory.CreateSymbolicLink(linkPath,blockedPath.FullName);
        Reject(()=>store.OpenDirectory("link/20261010_111111_000000"));
        Check(store.List().skipped==2,"symlink excluded");
    }catch(UnauthorizedAccessException){Console.WriteLine("SKIP symlink creation denied");}
    catch(IOException ex) when((ex.HResult&0xffff)==1314){Console.WriteLine("SKIP symlink creation not enabled");}
    finally{if(Directory.Exists(linkPath))Directory.Delete(linkPath);}
    foreach(var good in new[]{"http://example.com/","https://example.com:444","http://[::1]:8000/","http://127.0.0.1:10001/"+new string('a',32)+"/"})
        Check(WebsiteAddress.Validate(good)!=null,"valid web address "+good);
    foreach(var bad in new[]{"file:///C:/test","javascript:alert(1)","http://user@host/","https://host:0/","http://host/test","http://host/?a","http://host/foo/../","http://host/#fragment","http://host/\\bad",@"http://host/"" & echo","https://other.host/"+new string('b',32)+"/"})
        Check(WebsiteAddress.Validate(bad)==null,"invalid web address "+bad);
    Console.WriteLine("PASS archive round trip, rollback, filtering, digest, invalid paths, URL allowlist");
}finally{
    // Only this test's own freshly-created, unique scratch directory.
    if(temp.Parent!.FullName.TrimEnd(Path.DirectorySeparatorChar)==Path.GetTempPath().TrimEnd(Path.DirectorySeparatorChar) &&
       temp.Name.StartsWith("hxy-archive-tests-"))temp.Delete(true);
}
