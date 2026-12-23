using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace Xyz;

// Each snapshot is self-contained. The list reads the short index only, so a
// long history never requires deserializing the database samples from every scan.
sealed record ArchiveIndex(string key,string name,string host,int port,string timestamp,
    string mode,string root,string analysisSha256,string markdownSha256,string collectionSha256);

sealed class ArchiveStore {
    readonly JsonSerializerOptions options;
    public string Root { get; }
    public ArchiveStore(string app,JsonSerializerOptions options){
        Root=Path.GetFullPath(Path.Combine(app,"分析数据"));
        this.options=options;
    }

    static readonly Regex Invalid=new(@"[^\p{L}\p{M}\p{N} @()_.-]",RegexOptions.CultureInvariant);
    static readonly Regex Reserved=new(@"^(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|$)",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
    static readonly Regex Stamp=new(@"\A[0-9]{8}_[0-9]{6}_[0-9]{6}(?:_[a-f0-9]{8})?\z");
    static string SafeName(string value){
        var clean=Invalid.Replace(value,"_").Trim(' ','.');
        if(clean.Length>44)clean=clean[..44].TrimEnd(' ','.');
        if(clean==""||Reserved.IsMatch(clean))clean="_"+clean;
        // Avoid merging e.g. IPv6 names, or two hosts with a long common prefix.
        if(clean!=value)clean+="-"+Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value)))[..8];
        return clean;
    }

    static string DirectoryPath(string path,bool create=false){
        if(create)Directory.CreateDirectory(path);
        var attr=File.GetAttributes(path);
        if((attr&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=FileAttributes.Directory)
            throw new InvalidDataException("归档路径必须为本地目录，不能是链接。");
        return path;
    }
    static FileStream OpenFile(string directory,string name,long maxSize){
        var path=Path.Combine(directory,name);
        var info=new FileInfo(path);
        if(!info.Exists || (info.Attributes&FileAttributes.ReparsePoint)!=0 || info.Length>maxSize)
            throw new InvalidDataException("归档文件不存在、格式异常或为链接。");
        return File.OpenRead(path);
    }
    string Resolve(string key){
        var parts=key.Split('/');
        if(parts.Length!=2 || parts[0].Length is 0 or >120 || Invalid.IsMatch(parts[0]) ||
            parts[0].Trim(' ','.')!=parts[0] || Reserved.IsMatch(parts[0]) || !Stamp.IsMatch(parts[1]))
            throw new InvalidDataException("归档标识无效。");
        var server=DirectoryPath(Path.Combine(DirectoryPath(Root),parts[0]));
        return DirectoryPath(Path.Combine(server,parts[1]));
    }
    static string Digest(string directory,string name){
        using var input=OpenFile(directory,name,MaxReportBytes);
        return Convert.ToHexString(SHA256.HashData(input));
    }
    const int MaxReportBytes=256*1024*1024;
    void WriteJson(string directory,string name,object data){
        using var destination=new FileStream(Path.Combine(directory,name),FileMode.CreateNew,FileAccess.Write,FileShare.None);
        JsonSerializer.Serialize(destination,data,options);
    }

    public (string key,string path) Save(JsonObject report,string markdown){
        if(report["server"] is not JsonObject server || report["collection"] is not JsonObject collection ||
            string.IsNullOrWhiteSpace(markdown))throw new InvalidDataException("归档缺少分析结果或采集记录。");
        var host=server["host"]?.ToString()??"";
        var name=report["name"]?.ToString();
        if(string.IsNullOrWhiteSpace(name))name=host;
        var mode=report["mode"]?.ToString()??"";
        var root=report["root"]?.ToString()??"";
        var timestamp=report["timestamp"]?.ToString()??"";
        if(string.IsNullOrWhiteSpace(host) || !int.TryParse(server["port"]?.ToString(),out var port) ||
           port is <1 or >65535 || mode is not ("quick" or "deep") || root=="" || timestamp=="")
            throw new InvalidDataException("请检查归档的主机、端口和分析范围。");
        var folder=SafeName(name)+"_"+SafeName(host)+"_"+port.ToString(CultureInfo.InvariantCulture);
        var parent=DirectoryPath(Path.Combine(DirectoryPath(Root,true),folder),true);
        var stamp=DateTime.Now.ToString("yyyyMMdd_HHmmss_ffffff",CultureInfo.InvariantCulture);
        var temp=DirectoryPath(Path.Combine(parent,".pending-"+Guid.NewGuid().ToString("N")),true);
        bool published=false;
        try{
            WriteJson(temp,"analysis.json",report);
            WriteJson(temp,"collection.json",collection);
            using(var output=new FileStream(Path.Combine(temp,"report.md"),FileMode.CreateNew,FileAccess.Write,FileShare.None))
            using(var writer=new StreamWriter(output,new UTF8Encoding(false)))writer.Write(markdown);
            if(Directory.Exists(Path.Combine(parent,stamp)))stamp+="_"+Guid.NewGuid().ToString("N")[..8];
            var key=folder+"/"+stamp;
            var index=new ArchiveIndex(key,name,host,port,timestamp,mode,root,
                Digest(temp,"analysis.json"),Digest(temp,"report.md"),Digest(temp,"collection.json"));
            WriteJson(temp,"index.json",index);
            var path=Path.Combine(parent,stamp);
            // Readers see the whole snapshot or none of it. Never replace another scan.
            Directory.Move(temp,path);
            published=true;
            return (key,path);
        }finally{
            if(!published){
                try{
                    DirectoryPath(temp);
                    foreach(var f in new[]{"analysis.json","report.md","collection.json","index.json"})
                        File.Delete(Path.Combine(temp,f));
                    Directory.Delete(temp);
                }catch(IOException){}catch(UnauthorizedAccessException){}
            }
        }
    }
    static ArchiveIndex Index(string directory,string key){
        using var file=OpenFile(directory,"index.json",1024*1024);
        var item=JsonSerializer.Deserialize<ArchiveIndex>(file);
        if(item==null || item.key!=key || string.IsNullOrEmpty(item.host) || string.IsNullOrEmpty(item.timestamp)
            || item.port is <1 or >65535 || item.mode is not ("quick" or "deep") || item.analysisSha256?.Length!=64)
            throw new InvalidDataException("归档索引格式无效。");
        return item;
    }
    public string OpenDirectory(string key){
        if(key=="")return DirectoryPath(Root,true);
        var path=Resolve(key);
        Index(path,key);
        return path;
    }
    public (JsonObject report,string path) Read(string key){
        var path=Resolve(key);
        var index=Index(path,key);
        using var input=OpenFile(path,"analysis.json",MaxReportBytes);
        if(Convert.ToHexString(SHA256.HashData(input))!=index.analysisSha256)
            throw new InvalidDataException("分析数据与归档时的校验值不同，请核对原文件。");
        input.Position=0;
        var report=JsonNode.Parse(input) as JsonObject??throw new InvalidDataException("分析数据格式无效。");
        return (report,path);
    }
    public (List<ArchiveIndex> items,int skipped) List(){
        var items=new List<ArchiveIndex>();
        int skipped=0;
        if(!Directory.Exists(Root))return (items,skipped);
        foreach(var server in Directory.EnumerateDirectories(DirectoryPath(Root))){
            try{
                foreach(var dir in Directory.EnumerateDirectories(DirectoryPath(server))){
                    var stamp=Path.GetFileName(dir);
                    if(!Stamp.IsMatch(stamp))continue;
                    var key=Path.GetFileName(server)+"/"+stamp;
                    try{items.Add(Index(Resolve(key),key));}
                    catch(Exception ex) when(ex is IOException or UnauthorizedAccessException or InvalidDataException or JsonException){skipped++;}
                }
            }catch(Exception ex) when(ex is IOException or UnauthorizedAccessException or InvalidDataException){skipped++;}
        }
        return (items.OrderByDescending(x=>x.key[(x.key.LastIndexOf('/')+1)..],StringComparer.Ordinal).ToList(),skipped);
    }
}

static class WebsiteAddress {
    // The only supported destinations are site roots and the temporary local
    // preview. ShellExecute receives a canonical absolute URL, never a command.
    public static string? Validate(string url){
        if(url.Length is 0 or >2048 || !Uri.TryCreate(url,UriKind.Absolute,out var uri)
            || !uri.IsWellFormedOriginalString() || uri.Scheme is not ("http" or "https")
            || uri.Port is <1 or >65535 || uri.HostNameType is not (UriHostNameType.Dns or UriHostNameType.IPv4 or UriHostNameType.IPv6)
            || uri.UserInfo!="" || uri.Query!="" || uri.Fragment!="" || url.Contains('@'))return null;
        if(Regex.IsMatch(url,@"\Ahttps?://(?:[\p{L}\p{M}\p{N}._-]+|\[[a-fA-F0-9:.]+\])(?::[0-9]{1,5})?/?\z",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant)
           || Regex.IsMatch(url,@"\Ahttp://127\.0\.0\.1:[0-9]{1,5}/[0-9a-f]{32}/\z"))
            return uri.AbsoluteUri;
        return null;
    }
}
