using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Xyz;

partial class MainWindow {
    // A pending login holds only a temporary DPAPI blob. Nothing is committed until SSH ready.
    readonly Dictionary<string,(string Binding,byte[] Protected)> pendingPasswords=new();
    static IEnumerable<JsonObject> Profiles(JsonObject data)=>
        data["profiles"]?.AsArray().OfType<JsonObject>()??Enumerable.Empty<JsonObject>();
    // Stable DPAPI entropy for existing profiles. Keep this identifier across product renames.
    static string Binding(JsonObject p)=>JsonSerializer.Serialize(new[]{
        "HXY-SSH/v1",Field(p,"profileId"),Field(p,"host"),Field(p,"port"),Field(p,"user")
    });
    static bool CanRemember(JsonObject p)=>Field(p,"rememberPassword")=="true"
        && Field(p,"profileId")!="" && Field(p,"rdp")!="true" && Field(p,"key")=="";
    static bool Stored(JsonObject p)=>CanRemember(p) && Field(p,"protectedPassword")!="" && Field(p,"passwordHostKey")!="";
    JsonObject PublicConfig(){
        // Project is an allowlist. Neither the encrypted data nor its host pin goes to WebView.
        var view=Project(config);
        foreach(var (p,visible) in Profiles(config).Zip(Profiles(view)))visible["hasPassword"]=Stored(p);
        return view;
    }
    void RetainPasswords(JsonObject previous,JsonObject next){
        var allowed=Profiles(next).Where(CanRemember).ToDictionary(Binding);
        foreach(var p in Profiles(previous).Where(Stored)){
            if(!allowed.TryGetValue(Binding(p),out var dest))continue;
            dest["protectedPassword"]=Field(p,"protectedPassword");
            dest["passwordHostKey"]=Field(p,"passwordHostKey");
        }
        foreach(var (id,item) in pendingPasswords.ToArray())
            if(!allowed.ContainsKey(item.Binding))pendingPasswords.Remove(id);
    }
    static byte[] Seal(byte[] plain,string scope){
        try{return ProtectedData.Protect(plain,Utf.GetBytes(scope),DataProtectionScope.CurrentUser);}
        finally{CryptographicOperations.ZeroMemory(plain);}
    }
    static byte[] Unseal(byte[] blob,string scope)=>
        ProtectedData.Unprotect(blob,Utf.GetBytes(scope),DataProtectionScope.CurrentUser);
    bool PreparePassword(JsonObject m){
        m.Remove("savedHostKey");
        if(Field(m,"shell")!="ssh"||m["profile"] is not JsonObject input || Field(input,"key")!="")return true;
        var id=Field(m,"id");
        var binding=Binding(input);
        var profile=Profiles(config).FirstOrDefault(p=>CanRemember(p)&&Binding(p)==binding);
        var password=Field(m,"password");
        if(password.Length>0){
            if(profile!=null&&!settingsBroken){
                try{pendingPasswords[id]=(binding,Seal(Utf.GetBytes(password),binding));}
                catch(CryptographicException){Toast("Windows 无法保护密码，本次仅登录。");}
            }
            return true;
        }
        if(Field(input,"hasPassword")!="true")return true;
        if(profile!=null&&Stored(profile)){
            try{
                var pin=Field(profile,"passwordHostKey");
                var bytes=Unseal(Convert.FromBase64String(Field(profile,"protectedPassword")),binding+pin);
                try{m["password"]=Utf.GetString(bytes);}
                finally{CryptographicOperations.ZeroMemory(bytes);}
                m["savedHostKey"]=pin;
                return true;
            }catch(Exception ex) when(ex is CryptographicException or FormatException){}
        }
        Send(new {type="exit",id=m["id"],message="无法使用已保存的密码，请重新输入并连接。"});
        return false;
    }
    void FinishPassword(string data){
        // Ignore terminal output and potentially large analysis events.
        if(data.Length>2048)return;
        try{
            using var doc=JsonDocument.Parse(data);
            var evt=doc.RootElement;
            var type=evt.GetProperty("type").GetString();
            if(type is not ("ready" or "exit")||!pendingPasswords.Remove(evt.GetProperty("id").ToString(),out var pending)
                ||type!="ready"||!evt.TryGetProperty("hostFingerprint",out var fingerprint))return;
            var pin=fingerprint.GetString();
            if(string.IsNullOrEmpty(pin))return;
            var next=config.DeepClone().AsObject();
            var p=Profiles(next).FirstOrDefault(x=>CanRemember(x)&&Binding(x)==pending.Binding);
            if(p==null||settingsBroken)return;
            var blob=Seal(Unseal(pending.Protected,pending.Binding),pending.Binding+pin);
            p["protectedPassword"]=Convert.ToBase64String(blob);
            p["passwordHostKey"]=pin;
            WriteLocal(SettingsPath,next.ToJsonString(Pretty));
            config=next;
            Send(new {type="passwordSaved",profileId=Field(p,"profileId"),host=Field(p,"host"),
                      port=p["port"],user=Field(p,"user")});
        }catch(Exception){Toast("SSH 已登录，密码未保存。请检查 Windows 用户与本机配置目录权限。");}
    }
}
