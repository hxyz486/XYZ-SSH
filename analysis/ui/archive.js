// The host resolves archive keys under the program directory. No report may supply filesystem paths.
const archivesPending=new Map(), archiveInfo=new WeakMap();
let archiveSequence=0;
function archiveAnalysis(s,r){
  const requestId="write-"+(++archiveSequence);
  const state={requestId,busy:true};
  archiveInfo.set(r,state);
  try{
    // Automatic snapshots contain only the current analysis. Manual excerpts stay in report export.
    const {resultId,...snapshot}=r;
    const payload=reportPayload({...s,audit:{...currentState(s),live:null}},r,[],"","");
    archivesPending.set(requestId,{r,s});
    send("archive",{id:s.id,requestId,report:{...snapshot,accountTables:payload.report.accountTables,server:payload.report.server},markdown:payload.markdown});
  }catch{
    archivesPending.delete(requestId);
    Object.assign(state,{busy:false,error:"无法生成本次归档，请重试或手动导出。"});
    toast(state.error,r);
  }
}
function renderSaveState(s){
  if(!s||s.local||s!==active())return;
  const r=reportOf(currentState(s)),state=r&&archiveInfo.get(r),panel=$("saveState");
  const retry=()=>{archiveAnalysis(s,r);renderSaveState(s);};
  const b=button(state?.error?"refresh":"folder",state?.error?"重试归档":state?.busy?"归档中…":state?.key?"打开本次归档":"分析数据",
    state?.error?retry:()=>send("archiveOpen",{key:state?.key||""}),"storage-button",!!state?.busy,state?.path||state?.error||"打开分析数据目录");
  panel.replaceChildren(b);
  if(state?.error)panel.append(el("div","save-error",state.error));
  else if(state?.key)panel.append(node("div","archive-saved",adorn("check"),s.archived?"本地只读副本":"分析已保存"));
}
function archiveBrowser(){
  const requestId="list-"+(++archiveSequence);
  dialog("分析历史",'<div class="row archive-tools"><input id="archiveSearch" type="search" aria-label="搜索分析历史" placeholder="搜索名称、主机、日期或分析目录" spellcheck="false"><button class="secondary" id="archiveFolder">打开目录</button></div><p id="archiveCount" class="note">正在读取分析数据…</p><div id="archiveList" aria-live="polite"></div>');
  $("archiveSearch").dataset.token=requestId;
  $("archiveFolder").prepend(adorn("folder"));
  $("archiveFolder").onclick=()=>send("archiveOpen");
  $("archiveSearch").focus();
  send("archiveList",{requestId});
}
function showArchiveList(m){
  const input=$("archiveSearch"),list=$("archiveList");
  if(input?.dataset.token!==m.requestId)return;
  $("archiveFolder").title=m.path;
  const entries=m.items.map(x=>({...x,date:new Date(x.timestamp).toLocaleString("sv-SE",{hour12:false}),modeName:x.mode==="quick"?"快速分析":"深入分析"}));
  function render(){
    const q=input.value.trim().toLowerCase(), filtered=entries.filter(x=>[x.name,x.host,x.port,x.root,x.date,x.modeName].join(" ").toLowerCase().includes(q));
    $("archiveCount").textContent=filtered.length+" 份归档 · 按保存时间倒序"+(m.skipped?" · "+m.skipped+" 份索引不可读":"");
    list.replaceChildren();
    if(!filtered.length)list.append(el("div","empty",q?"未找到匹配的归档。":"完成一次 SSH 分析后，结果会自动保存在这里。"));
    for(const x of filtered){
      const open=node("button","history-item",adorn("server"),
        node("div","fill",el("b","",x.name),el("div","history-source",sshAddress(x.host,x.port)+"　·　"+x.root)),
        node("div","history-time",el("span","",x.modeName),el("time","",x.date)),adorn("right"));
      open.title="查看 "+x.name+" 的离线分析结果";
      open.onclick=()=>{
        const requestId="read-"+(++archiveSequence);
        input.dataset.read=requestId;
        $("archiveCount").textContent="正在校验并读取…";
        send("archiveRead",{key:x.key,requestId});
      };
      list.append(node("div","row history-row",open,button("folder","",()=>send("archiveOpen",{key:x.key}),"",false,"打开这份归档的文件夹")));
    }
  }
  input.oninput=render;
  render();
}
function openArchive(m){
  if($("archiveSearch")?.dataset.read!==m.requestId)return;
  const existing=[...sessions.values()].find(x=>x.archived===m.key);
  if(existing){closeDialog();select(existing.id);return;}
  const r=m.report;
  if(!r?.server?.host||!["items","sites","warnings","databases","basicInfo"].every(k=>Array.isArray(r[k]))){
    $("archiveCount").textContent="归档数据不完整，无法回放。";return;
  }
  delete r.resultId;
  const id=++seq,title=r.name,profile={...r.server,name:title};
  const s={id,profile,title,local:false,archived:m.key,state:"exit",auditOpen:true,
    hostFingerprint:profile.hostFingerprint,hostAlgorithm:profile.hostAlgorithm,connectedAt:profile.connectedAt,
    box:el("div"),tab:el("div","tab offline-tab")};
  const a=currentState(s);
  a.history=[r];
  archiveInfo.set(r,{key:m.key,path:m.path});
  s.tab.append(adorn("history"),el("span","",title),btn("x","关闭归档",()=>requestClose(s)));
  s.tab.title=title+" · "+new Date(r.timestamp).toLocaleString();
  keyPress(s.tab,()=>select(id));
  s.tab.onclick=()=>select(id);
  closeDialog();
  sessions.set(id,s);$("tabs").append(s.tab);select(id);
}
function archiveEvent(m){
  if(m.type==="archiveList")return showArchiveList(m);
  if(m.type==="archiveRead")return openArchive(m);
  if(m.type==="archiveOpen")return;
  const job=archivesPending.get(m.requestId);
  archivesPending.delete(m.requestId);
  if(job){
    const {s,r}=job;
    if(m.type==="archived")clearToast(r);
    archiveInfo.set(r,m.type==="archived"?{key:m.key,path:m.path}:{error:m.message});
    if(s===active())renderSaveState(s);
  }
  if(m.type==="archiveError"){
    if(!job&&$("archiveCount"))$("archiveCount").textContent=m.message;
    else toast(job&&job.s!==active()?job.s.title+" · "+m.message:m.message,job?.r);
  }
}
