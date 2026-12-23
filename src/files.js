// SFTP and xterm share the SSH session. File state, drafts and pending work belong to one tab.
const hasFileDraft=s=>!!s?.fileDoc&&s.fileDoc.draft!==s.fileDoc.text;
const visibleDoc=s=>s.fileDoc&&!!s.fileDoc.server===!!s.fileView.searchOpen;
const fileCollator=new Intl.Collator("zh-CN",{numeric:true,sensitivity:"base"});
const fileTime=n=>n?new Date(n*1000).toLocaleString("sv-SE"):"—";
function rememberFiles(s){
  if(s!==active()||!s.files)return;
  hideFileMenu();
  const input=$("fileText");
  if(visibleDoc(s)&&input){
    Object.assign(s.fileDoc,{scroll:input.scrollTop,left:input.scrollLeft,start:input.selectionStart,end:input.selectionEnd});
  }else if(!visibleDoc(s))s.fileView[s.fileView.searchOpen?"resultScroll":"scroll"]=$("table").scrollTop;
}
function openFiles(s,target,server=false){
  if(s!==active()||s.local||s.archived||s.state!=="ready"&&!hasFileDraft(s))return;
  const view=s.fileView;
  if(target&&s.fileDoc&&!s.fileDoc.server){
    if(s.busy)return toast("请等待当前文件操作完成。");
    return discardDoc(s,()=>openFiles(s,target));
  }
  rememberFiles(s);
  if(!s.files)view.fromAudit=!!s.auditOpen;
  view.searchOpen=server;
  if(server&&!view.scope)view.scope=view.loaded?s.path:"/";
  s.files=true;s.auditOpen=false;
  $("searchbox").hidden=true;
  redraw();resize();
  showFiles(s);
  if(!server&&(target||!view.loaded&&!s.busy))fileOp("list",target||s.path,"",s);
  if(server&&!visibleDoc(s))$("remoteQuery").focus();
}
function fileOp(action,path=active()?.path,name="",s=active(),extra={}){
  if(!s||s.busy||s.state!=="ready"||s.archived||s.local)return;
  if(s.fileDoc&&action==="preview")return discardDoc(s,()=>fileOp(action,path,name,s,extra));
  if(visibleDoc(s)&&!["saveText","download"].includes(action))return;
  if(action==="list"&&s.fileView.searchOpen){
    if(s.fileDoc&&!s.fileDoc.server)return discardDoc(s,()=>openFiles(s,path));
    return openFiles(s,path);
  }
  rememberFiles(s);
  s.busy=true;s.fileAction=action;s.filePath=path;
  s.fileServer=!!s.fileView.searchOpen;
  const result=s.fileView.result;
  const hit=action==="preview"&&s.fileServer&&result?.action==="content"&&result.items.find(x=>x.path===path);
  s.fileJump=hit?.line?{line:hit.line,query:result.query}:null;
  s.notice=({list:"正在读取目录…",preview:"正在读取预览…",saveText:"正在核对并保存…",upload:"正在上传…",download:"正在导出…"})[action]||"正在处理…";
  updateFileStatus(s);
  send("files",{id:s.id,action,path,name,...extra});
}
function fileResult(s,m){
  if(s.state!=="ready")return;
  const v=s.fileView;
  rememberFiles(s);
  if(m.type==="filePreview"){
    if(m.path!==s.filePath||!["preview","saveText"].includes(s.fileAction))return;
    const old=m.saved?s.fileDoc:null;
    const text=(m.text||"").replace(/\r\n?/g,"\n");
    s.fileDoc={...m,text,draft:text,server:s.fileServer,scroll:old?.scroll||0,left:old?.left||0,start:old?.start||0,end:old?.end||0};
    if(s.fileJump&&m.kind==="text")locateFileHit(s.fileDoc,s.fileJump);
    if(old?.find)s.fileDoc.find=old.find;
    if(m.saved){
      const row=s.items.find(f=>filePath(s,f)===m.path);
      if(row)Object.assign(row,{size:m.size,mtime:m.mtime});
      v.hash=null;
      if(v.result){v.result=null;v.resultScroll=0;}
    }
  }else if(m.items){
    if(s.path!==m.path)Object.assign(v,{filter:"",scroll:0,shown:200});
    v.loaded=true;v.hash=null;v.error="";
    s.items=m.items;s.path=m.path;
  }else if(m.type==="fileError"&&s.fileDoc&&s.fileAction==="saveText")s.fileDoc.error=m.message;
  s.busy=false;s.fileAction=null;s.notice=m.message||"";
  if(s===active()){
    showFiles(s);
    if(!s.local)renderDirectory(s);
    if(m.message)toast(s.title+" · "+m.message);
  }
}
function updateFileStatus(s){
  if(s!==active()||!s.files)return;
  const v=s.fileView;
  $("transfer").textContent=$("transfer").title=s.notice||"";
  $("path").disabled=s.busy;
  for(const id of ["up","root","reload","copyPath","upload","mkdir","inspectFolder"]){
    $(id).disabled=s.busy||!v.loaded&&!["root","reload"].includes(id)||id==="up"&&s.path==="/";
  }
  $("fileRows").inert=s.busy;
  $("pane").setAttribute("aria-busy",String(s.busy));
  $("upload").title="上传文件到 "+s.path;
  if(visibleDoc(s))updateEditor(s);
}
function showFiles(s){
  if(s!==active()||!s.files)return;
  hideFileMenu();
  const v=s.fileView,preview=!!visibleDoc(s);
  $("fileTitle").textContent=v.searchOpen?"搜索服务器":"远程文件";
  $("fileTitle").previousElementSibling.innerHTML=icon(v.searchOpen?"search":"folder");
  $("pane").classList.toggle("server-page",!!v.searchOpen);
  $("fileEndpoint").textContent=$("fileEndpoint").title=s.tab.title;
  $("hidefiles").lastElementChild.textContent=v.fromAudit?"返回分析":"返回终端";
  $("filePreview").hidden=!preview;
  $("pane").classList.toggle("has-doc",preview);
  editorSize.disconnect();
  $("filePreview").replaceChildren();
  $("fileRows").replaceChildren();
  $("path").value=s.path;$("fileSearch").value=v.filter;
  $("remoteQuery").value=v.query||"";
  $("searchMode").value=v.mode||"name";$("searchScope").value=v.scope??"/";
  $("serverSearch").hidden=!v.searchOpen;
  renderFileTask(s);
  if(preview)renderEditor(s);
  else renderFiles(s);
  updateFileStatus(s);
}
function filePath(s,f){return f.path||s.path.replace(/\/$/,"")+"/"+f.name;}
function renderFiles(s){
  const v=s.fileView,section=$("fileRows"),list=v.searchOpen?v.result?.items||[]:s.items;
  const order=v.searchOpen?(v.resultOrder??={sort:"name",direction:1}):v;
  const q=v.searchOpen?"":v.filter.trim().toLowerCase();
  const compare=(a,b)=>fileCollator.compare(a.name,b.name);
  const rows=list.filter(f=>!q||f.name.toLowerCase().includes(q)).sort((a,b)=>
    Number(b.dir)-Number(a.dir)||order.direction*(order.sort==="name"?compare(a,b):(a[order.sort]||0)-(b[order.sort]||0))||compare(a,b));
  for(const b of $("fileColumns").querySelectorAll("button")){
    b.querySelector("svg")?.remove();
    if(order.sort===b.dataset.sort)b.insertAdjacentHTML("beforeend",icon(order.direction===1?"up":"down",14));
  }
  $("fileCount").textContent=(v.searchOpen?"搜索结果　":"")+(q?num(rows.length)+" / ":"")+num(list.length)+" 项";
  section.replaceChildren();
  const fragment=document.createDocumentFragment();
  for(const f of rows.slice(0,v.searchOpen?rows.length:v.shown)){
    const path=filePath(s,f),row=el("div","file file-grid"+(f.dir?" folder":""));
    row.title=path;row.dataset.path=path;
    const enter=()=>fileOp(f.dir||f.link?"list":"preview",path,"",s);
    const file=btn(f.dir?"folder":"file",f.dir?"进入目录":f.link?"打开链接目录":"预览文件",enter);
    file.className="file-name";
    const caption=node("div","fill",el("span","",f.name+(f.link?" ↗":"")));
    if(v.searchOpen)caption.append(el("span","result-path",path+(f.line?"  ·  第 "+f.line+" 行":"")));
    if(f.snippet)caption.append(el("span","result-text",f.snippet));
    file.append(caption);
    const tools=el("div","row file-actions");
    if(!f.link&&(f.dir||/\.(?:sql(?:\.gz)?|db3?|sqlite3?|ibd|jar|war|json|lock|txt|php|py|rb|java|js|go|ts|xml|gradle|mod|toml)$/i.test(f.name))){
      tools.append(button("inspect","",()=>scanProject(s,path),"inspect-item",false,f.dir?"分析这个项目":"只读分析此文件"));
    }
    if(!f.link&&!f.dir)tools.append(btn("eye","预览并编辑",enter));
    if(!f.dir)tools.append(btn("download","导出到本机",()=>fileOp("download",path,"",s)));
    const other=btn("more","更多操作",()=>{
      const box=other.getBoundingClientRect();fileMenu(s,f,box.right-168,box.bottom);
    });
    tools.append(other);
    row.oncontextmenu=e=>{e.preventDefault();fileMenu(s,f,e.clientX,e.clientY);};
    row.ondblclick=e=>{if(!e.target.closest("button"))enter();};
    row.append(file,el("small","",f.dir?"目录":f.link?"链接":bytes(f.size)),
      el("code","file-mode",f.mode||"—"),el("time","",fileTime(f.mtime)),tools);
    fragment.append(row);
  }
  section.append(fragment);
  if(!v.searchOpen&&rows.length>v.shown)section.append(button("down","继续显示 "+num(Math.min(200,rows.length-v.shown))+" 项",()=>{
    v.scroll=$("table").scrollTop;v.shown+=200;renderFiles(s);
  },"more-files"));
  if(!rows.length&&(!s.busy||v.searchOpen))section.append(el("div","empty",v.searchOpen?(s.fileTask&&s.fileTask.action!=="hash"?"正在搜索服务器…":v.result?"本次搜索未找到匹配项":"输入目录和关键词，可递归搜索文件名或普通文本内容。"):q?"没有匹配项":v.loaded?"空目录":"无法读取目录，请刷新重试。"));
  $("table").scrollTop=(v.searchOpen?v.resultScroll:v.scroll)||0;
}
function hideFileMenu(){
  $("fileMenu").hidden=true;$("fileMenu").replaceChildren();
}
function fileMenu(s,f,x,y){
  if(s.busy||s!==active())return;
  const path=filePath(s,f),menu=$("fileMenu");
  hideFileMenu();
  const add=(i,text,fn,cls="",disabled=false)=>{
    const action=button(i,text,()=>{hideFileMenu();fn();},cls,disabled);
    action.setAttribute("role","menuitem");menu.append(action);
  };
  if(f.dir||f.link)add("folder","进入目录",()=>fileOp("list",path,"",s));
  else{
    add("eye","预览并编辑",()=>fileOp("preview",path,"",s));
    add("data","计算哈希值",()=>inspectRemote(s,"hash",path),"",!!s.fileTask);
    add("download","导出到本机…",()=>fileOp("download",path,"",s));
  }
  if(s.fileView.searchOpen)add("folder","打开所在目录",()=>fileOp("list",path.slice(0,path.lastIndexOf("/"))||"/","",s));
  add("copy","复制路径",()=>copyValue(path));
  if(!s.fileView.searchOpen)add("edit","重命名",()=>ask("重命名",path,"确定",name=>fileOp("rename",path,name,s),{initial:f.name}));
  if(!s.fileView.searchOpen)add("trash",f.dir?"删除空目录":"删除",()=>ask(f.dir?"删除空目录":"删除远程文件",
    "将永久删除 "+path+"，此操作无法撤销。","删除",()=>fileOp(f.dir?"rmdir":"delete",path,"",s),{danger:true}),"red");
  menu.hidden=false;
  menu.style.left=Math.max(5,Math.min(x,innerWidth-menu.offsetWidth-8))+"px";
  menu.style.top=Math.max(5,Math.min(y,innerHeight-menu.offsetHeight-8))+"px";
  menu.firstElementChild.focus({preventScroll:true});
}
document.addEventListener("pointerdown",e=>{if(!e.target.closest("#fileMenu"))hideFileMenu();},true);
window.addEventListener("blur",hideFileMenu);
$("table").addEventListener("scroll",hideFileMenu);
for(const b of $("fileColumns").querySelectorAll("button"))b.onclick=()=>{
  const s=active(),v=s.fileView;
  const order=v.searchOpen?v.resultOrder:v;
  order.direction=order.sort===b.dataset.sort?-order.direction:1;
  order.sort=b.dataset.sort;v[v.searchOpen?"resultScroll":"scroll"]=0;renderFiles(s);
};
$("fileSearch").oninput=e=>{
  const s=active();
  Object.assign(s.fileView,{filter:e.target.value,shown:200,scroll:0});
  renderFiles(s);
};
let inspectSequence=0;
function inspectRemote(s,action,path,query=""){
  if(s.fileTask||s.state!=="ready")return;
  const requestId=++inspectSequence;
  s.fileTask={requestId,action,path,message:action==="hash"?"正在计算文件哈希…":"正在搜索 "+path+" …"};
  Object.assign(s.fileView,{hash:null,error:""});
  if(action!=="hash"){
    Object.assign(s.fileView,{result:null,resultScroll:0});
    renderFiles(s);
  }
  s.notice="";
  renderFileTask(s);updateFileStatus(s);
  send("fileInspect",{id:s.id,requestId,action,path,query});
}
function fileInspectEvent(s,m){
  if(!s.fileTask||m.requestId!==s.fileTask.requestId||s.state!=="ready")return;
  const v=s.fileView,result=m.result;
  if(m.type==="fileInspectProgress")s.fileTask.message=m.message;
  else{
    const searching=s.fileTask.action!=="hash";
    s.fileTask=null;
    if(!result)v.error=m.message;
    else if(result.action==="hash")v.hash=result;
    else Object.assign(v,{result,resultScroll:0});
    if(searching&&s===active()&&s.files&&v.searchOpen&&!visibleDoc(s))renderFiles(s);
  }
  if(s===active()&&s.files)renderFileTask(s);
}
function renderFileTask(s){
  const v=s.fileView,task=s.fileTask,info=$("fileTask"),hash=$("hashResult"),h=v.hash;
  const text=task?.message||v.error||(v.searchOpen&&v.result?("“"+v.result.query+"” · "+v.result.path+"　"+v.result.message):"");
  info.hidden=!text;info.replaceChildren();
  if(text){
    const msg=el("span","fill",text);msg.title=text;
    if(task)info.append(adorn("refresh","spinner"));
    info.append(msg);
    if(task)info.append(button("x","停止",()=>send("fileInspectStop",{id:s.id,requestId:task.requestId})));
    else if(v.error)info.append(button("x","",()=>{v.error="";renderFileTask(s);},"",false,"关闭提示"));
  }
  hash.hidden=!h;hash.replaceChildren();
  if(h){
    const copy=[h.path,...Object.entries(h.hashes).map(([name,value])=>name+"  "+value)].join("\n");
    const path=el("span","fill ellipsis",h.path+" · "+bytes(h.size));path.title=h.path;
    hash.append(node("div","row",el("strong","","文件哈希"),path,button("copy","复制全部",()=>copyValue(copy)),
      button("x","",()=>{v.hash=null;renderFileTask(s);},"",false,"关闭哈希结果")));
    for(const [name,digest] of Object.entries(h.hashes))
      hash.append(node("div","row digest",el("span","",name),el("code","",digest),button("copy","",()=>copyValue(digest),"",false,"复制 "+name)));
    if(h.message)hash.append(desc(h.message));
  }
  $("runSearch").disabled=!!task;
}
$("searchServer").onclick=()=>openFiles(active(),null,true);
$("serverSearch").onsubmit=e=>{
  e.preventDefault();
  const s=active(),q=$("remoteQuery").value.trim();
  if(!q)return;
  const root=$("searchScope").value.trim().replace(/\/+$/,"")||"/";
  if(!root.startsWith("/"))return toast("请输入以 / 开头的目录。");
  const mode=$("searchMode").value;
  Object.assign(s.fileView,{scope:root,mode,query:q});
  $("searchScope").value=root;
  inspectRemote(s,mode,root,q);
};
$("remoteQuery").oninput=e=>active().fileView.query=e.target.value;
$("searchScope").oninput=e=>active().fileView.scope=e.target.value;
$("searchMode").onchange=e=>active().fileView.mode=e.target.value;
$("closeSearch").onclick=()=>{
  const s=active();
  if(s.fileTask?.action!=="hash"&&s.fileTask){
    send("fileInspectStop",{id:s.id,requestId:s.fileTask.requestId});s.fileTask=null;
  }
  Object.assign(s.fileView,{result:null,query:"",error:"",resultScroll:0,hash:null});
  showFiles(s);$("remoteQuery").focus();
};
