// All evidence-derived text enters the DOM through textContent.
const groups = [
  ["overview","基础信息","grid"],
  ["apps","应用栈","stack"],
  ["sites","网站","globe"],
  ["accounts","账号与角色","data"],
  ["db","数据库","data"],
  ["algorithms","算法","lock"],
  ["containers","容器","server"],
  ["flows","工作流","code"],
  ["compare","多机对照","panel"]
];
const num = n=>Number.isFinite(n)?n.toLocaleString("zh-CN"):"—";
const uniq = a=>[...new Set(a.filter(Boolean))];
const currentState = s=>s.audit??={tab:"overview",history:[],at:0,search:"",limit:60,dbIndex:0,tableIndex:0,tableFilter:"",running:false,excerpts:[],fileSequence:0,dbViews:new Map(),selectedSources:new WeakMap()};
const reportOf=a=>a.tab==="db"?databaseReport(a):baseReport(a);
function node(tag,cls,...children){
  const x=el(tag,cls);
  x.append(...children.filter(v=>v!==null&&v!==undefined&&v!==false));
  return x;
}
function button(i,t,fn,cls="",disable=false,hint=t) {
  const b=btn(i,hint,fn,t); b.className=cls;b.disabled=disable;return b;
}
const label=(msg,kind="")=>el("span","tag "+kind,msg);
const desc=t=>el("div","explain",t);
const title=t=>el("h2","",t);
const empty=(a,b)=>node("div","audit-empty",title(a),desc(b));
function adorn(i,cls=""){
  const x=el("i",cls);x.innerHTML=icon(i,18);return x;
}
function copyValue(text){
  send("copy",{data:text});toast("已复制");
}
function switchAudit(s,open=!s?.auditOpen,tab){
  if(!s||s.local||s.archived&&!open)return;
  if(s.files)rememberFiles(s);
  s.files=false;
  s.auditOpen=open;
  $("searchbox").hidden=true;
  if(tab)Object.assign(currentState(s),{tab,globalSearch:""});
  syncAudit(s);
  resize();
  if(!open){refreshComposer(s);s.term.focus();}
}
function auditSummary(s){
  const a=currentState(s),r=reportOf(a);
  if(a.running)return a.step||"正在分析…";
  if(a.error)return a.error;
  if(!r)return s.state==="ready"?"按需分析应用":"";
  let tags=uniq(r.items.filter(x=>x.kind==="框架").map(x=>x.title)).slice(0,3);
  const count=dbSources(a,r).length;
  return [tags.join(" · "),r.sites?.length ? r.sites.length+" 条站点配置":"",count?count+" 个数据源":"",r.warnings.length?"有 "+r.warnings.length+" 条提示":""].filter(Boolean).join("　") || "分析完成";
}
function renderDirectory(s){
  if(!s||s.local||s!==active())return;
  const a=currentState(s),r=baseReport(a),open=s.auditOpen,menu=document.querySelector(".audit-tabs");
  const count=(...kinds)=>r?.items?.filter(x=>kinds.includes(x.kind)).length;
  const values={overview:(r?.basicInfo?.length||0)+(r?.root==="/"?connectionFields(s,r).length:0),apps:count("系统","框架","组件","数据文件"),sites:r?.sites?.length,
    accounts:websiteMatches(a,r).length,
    db:dbSources(a,databaseReport(a)).length,algorithms:count("算法"),containers:r?.containers?.length,flows:count("工作流","媒体","关联"),
    compare:[...sessions.values()].filter(t=>!t.local&&t.state==="ready").length};
  const anchor=menu.scrollTop;
  const folders=$("analysisFolders");
  folders.replaceChildren();
  if($("analysisQuery").value!==(a.globalSearch||""))$("analysisQuery").value=a.globalSearch||"";
  $("terminalTab").classList.toggle("chosen",!open&&!s.files);
  for(const [id,server] of [["fileNav",false],["searchServer",true]]){
    const current=!open&&s.files&&!!s.fileView?.searchOpen===server;
    const draft=hasFileDraft(s)&&!!s.fileDoc.server===server;
    $(id).classList.toggle("chosen",!!current);
    $(id).setAttribute("aria-current",current?"page":"false");
    $(id).disabled=s.state!=="ready"&&!draft;
    $(id).classList.toggle("dirty",draft);
  }
  document.querySelector(".session-tools").hidden=!!s.archived;
  $("searchServer").hidden=!!s.archived;
  for(const [key,text,i] of groups){
    if(s.archived&&key==="compare")continue;
    const selected=open&&!a.globalSearch?.trim()&&a.tab===key;
    const b=button(i,"",()=>{
      Object.assign(a,{search:"",limit:60});switchAudit(s,true,key);
    },selected?"chosen":"",false,text);
    b.dataset.view=key;b.setAttribute("aria-current",selected?"page":"false");
    if(key==="accounts"){b.classList.add("site-child");b.title="网站 · 账号与角色";}
    b.append(el("span","",text));
    if(key==="sites"&&s.preview?.url&&s.preview.resultId===r?.resultId)b.append(el("i","dot"));
    if(values[key]&&(key!=="compare"||values[key]>1))b.append(el("small","",num(values[key])));
    folders.append(b);
    if(key==="overview"&&r?.basicInfo?.some(x=>x.group==="PVE 虚拟化")){
      const sub=button("stack","",()=>{
        a.search="";switchAudit(s,true,"overview");
        $("audit").querySelector('[data-group="PVE 虚拟化"]')?.scrollIntoView({block:"start"});
      },"pve-link",false,"基础信息 · PVE 虚拟化");
      sub.append(el("span","","PVE 虚拟化"));folders.append(sub);
    }
  }
  menu.scrollTop=anchor;
  renderSaveState(s);
}
function syncAudit(s){
  let valid=s&&!s.local,open=valid&&s.auditOpen;
  const button=$("analysis"),status=$("analysisStatus");
  button.hidden=!valid;
  status.hidden=!valid;
  $("work").classList.toggle("show-audit",!!open);
  $("work").classList.toggle("show-files",!!s?.files);
  $("pane").hidden=!s?.files;
  $("audit").hidden=!open;
  if(!valid){$("audit").replaceChildren();return;}
  const a=currentState(s);
  renderDirectory(s);
  status.title=status.textContent=auditSummary(s);
  button.innerHTML=icon(open?"term":"inspect")+(open?"返回终端":a.running?"分析中":"分析");
  button.disabled=s.state!=="ready"&&!a.history.length&&!a.excerpts.length;
  button.classList.toggle("active",!!open);
  button.classList.toggle("scanning",a.running);
  status.disabled=button.disabled;
  if(open)renderAudit(s);
  else $("audit").replaceChildren();
}
function auditEvent(s,m){
  if(s.state==="exit")return;
  const a=currentState(s);
  switch(m.type){
    case "dbWorkProgress":case "dbWorkDone":case "dbWorkError":
      return tableJobEvent(s,m);
    case "analysisStart":
      Object.assign(a,{running:true,step:"准备读取 "+m.root,error:""});break;
    case "analysisProgress":
      a.step=m.message;
      if(s===active()){
        $("analysisStatus").textContent=$("analysisStatus").title=m.message;
        if($("auditStep"))$("auditStep").textContent=m.message;
      }
      return;
    case "analysisResult":
      const r=m.report;
      archiveAnalysis(s,r);
      acceptReport(s,r);
      autoPreview(s,r);
      break;
    case "analysisStopped":
    case "analysisError":
      Object.assign(a,{running:false,scopedRequest:false,pendingCandidate:null,error:m.message||"已停止本次分析。"});break;
    case "dbError":
      if(m.closed)dropLiveSource(a);
      a.waiting=false;a.liveRequest=null;a.dbError=m.message;
      if(s===active())toast(m.message);break;
    case "dbCatalog":{
      saveDatabaseView(a);cancelFile(s);resetTables(a);
      Object.assign(a,{live:m.database,waiting:false,liveRequest:null});
      if(a.targetTable){
        const pos=m.database.tables.findIndex(t=>t.name===a.targetTable||
          m.database.engine==="PostgreSQL"&&t.name==="public."+a.targetTable);
        if(pos>=0)a.tableIndex=pos;
        else {
          a.tableIndex=-1;
          a.dbError="当前数据库没有可访问的同名表「"+a.targetTable+"」，请核对库名后选择表。";
        }
        a.targetTable="";
      }
      break;
    }
    case "dbClosed":
      dropLiveSource(a);Object.assign(a,{waiting:false,liveRequest:null,dbError:m.message||""});
      if(m.message&&s===active())toast(m.message);
      break;
    case "dbRows":
      if(!a.liveRequest||a.liveRequest.db!==a.live||a.liveRequest.index!==m.data.index)return;
      a.waiting=false;a.liveRequest=null;
      if(a.dbIndex===0&&a.tableIndex===m.data.index){a.rows=m.data;a.rowSearch="";}
      break;
    case "dbFileRows":
    case "dbFileError":
      if(!a.fileRequest || m.requestId!==a.fileRequest)return;
      a.fileRequest=null;
      if(m.type==="dbFileError"){a.dbError=m.message;}
      else if(a.tableIndex===m.data.index){a.rows=m.data;a.rowSearch="";}
      break;
  }
  if(s===active())syncAudit(s);
  else refreshComparison();
}
function requestScan(s,root="/",deep=false){
  if(!s||s.state!=="ready")return;
  const a=currentState(s);
  if(a.running){toast("当前分析尚未完成，可先停止。");return;}
  a.running=true;a.step="准备读取…";a.error="";a.scopedRequest=root!=="/";
  send("analyze",{id:s.id,root,deep});
  if(s===active())syncAudit(s);
}
function scanProject(s,path){
  if(currentState(s).running)return toast("当前分析尚未完成，可先停止。");
  switchAudit(s,true,s.auditOpen&&s.audit.tab==="db"?"db":"overview");
  requestScan(s,path,true);
}
function locate(s,path,directory=false){
  if(s.state!=="ready" || s.busy)return toast("文件通道暂时不可用。");
  const pathOnly=path.split("!/")[0].split(" ↔ ")[0].split(" · ")[0];
  const target=directory?pathOnly:pathOnly.slice(0,pathOnly.lastIndexOf("/"))||"/";
  openFiles(s,target);
}
function sourceLine(s,value,directory=false){
  if(!value)return null;
  const v=node("div","sourceLine",el("code","",value));
  v.firstChild.title=value;
  v.append(button("copy","",()=>copyValue(value),"mini",false,"复制路径"));
  if(value.startsWith("/") && s.state==="ready")
    v.append(button("folder","",()=>locate(s,value,directory),"mini",false,"在 SFTP 中定位"));
  return v;
}
function choose(options,current,fn,cls=""){
  const select=el("select",cls);
  for(const [i,v] of options.entries())select.add(new Option(v,String(i)));
  select.value=String(current);select.title=options[current]||"";
  select.onchange=()=>fn(+select.value);return select;
}
function filterField(placeholder,value,fn) {
  const input=el("input");
  input.placeholder=placeholder;input.value=value;input.spellcheck=false;
  input.oninput=()=>fn(input.value);
  input.setAttribute("aria-label",placeholder);
  return node("div","audit-search",adorn("search"),input);
}
function gotoTab(s,tab){
  Object.assign(currentState(s),{tab,search:"",limit:60});syncAudit(s);
}
function renderAudit(s){
  if(s!==active()||!s.auditOpen)return;
  const panel=$("audit"),a=currentState(s),r=reportOf(a),offline=s.state!=="ready";
  const previous=a.tab==="compare"&&panel.querySelector(".compare-scroll");
  renderDirectory(s);
  if(a.globalSearch?.trim())return renderAnalysisSearch(s,panel);
  const [key,caption,glyph]=groups.find(x=>x[0]===a.tab)||groups[0];
  const heading=node("div","audit-heading",adorn(glyph),title(key==="accounts"?"网站 · "+caption:caption),label(s.archived?"离线归档":offline?"已断开":"只读 SFTP",offline?"":"ok"));
  const main=node("div","audit-head",heading);
  if(a.history.length>1&&a.tab!=="compare")main.append(choose(a.history.map(v=>(v.mode==="quick"?"快速":"深入")+" · "+(v.root==="/"?"常用目录":v.root)),a.history.indexOf(r),i=>{
    selectReport(s,i);
  },"history"));
  main.append(el("span","fill"));
  if(a.tab==="compare")main.append(button("plus","添加服务器",()=>chooseServers(s),"primary"));
  else if(s.archived)main.append(button("folder","打开归档",()=>send("archiveOpen",{key:s.archived}),"secondary"));
  else if(a.running)main.append(button("x","停止",()=>send("stopAnalysis",{id:s.id}),"secondary"));
  else main.append(button("refresh","快速分析",()=>requestScan(s),"secondary",offline,"重新读取常用部署目录和网站配置"),
    button("inspect","深入分析",()=>requestScan(s,r?.root||s.profile.analysisRoot||"/",true),"primary",offline,"读取当前范围内的应用源码、归档和数据库样本，最多 192 MiB"));
  main.append(button("download",a.tab==="compare"?"当前服务器报告":reportLabel(a),()=>reportDialog(s,r),"secondary export",!r&&!a.excerpts.length&&!a.live,"查看摘录，导出 JSON 或 Markdown 报告"));
  const content=el("div","audit-content");
  panel.replaceChildren(main);
  if(a.running) {
    const step=el("span","",a.step);step.id="auditStep";
    panel.append(node("div","audit-progress",el("i","spinner"),step));
  } else if(a.error)panel.append(node("div","audit-notice",a.error));
  panel.append(content);
  if(a.tab==="db")return databases(s,content,r);
  if(a.tab==="accounts")return accountDirectory(s,r,content);
  if(a.tab==="compare"){
    const scroll=compareSessions(s,content);
    if(previous&&scroll)scroll.scrollTo(previous.scrollLeft,previous.scrollTop);
    return;
  }
  if(!r){
    if(a.running)content.append(empty("正在读取应用信息","可以切换到终端继续工作。分析完成后会自动归档。"));
    else content.append(empty("尚无分析结果","点击上方快速分析，或在 SFTP 文件面板选择项目目录。数据库也可以单独连接。"));
    return;
  }
  if(a.tab==="overview")return overview(s,content,r);
  if(a.tab==="containers")return containerView(s,content,r);
  const sets={apps:["系统","框架","组件","数据文件"],algorithms:["算法"],flows:["工作流","媒体","关联"]};
  const items=a.tab==="sites"?r.sites||[]:r.items.filter(x=>(sets[a.tab]||[]).includes(x.kind));
  const help={
    sites:"静态预览使用本机临时副本。原站地址由配置推断，动态服务、反向代理和域名解析需另行核对。",
    apps:"版本声明、依赖清单和安装目录分别标记，可回到 SFTP 复核。",
    algorithms:"按代码调用、依赖和常量归类。标记只提供线索，不能证明某条数据采用了该算法。",
    flows:"只统计可见节点和媒体文件，保留不同路径供交叉核对。",
  };
  const list=el("div","audit-list"),count=el("span","muted"),related=el("div","site-related");
  const redrawList=()=>{
    const term=a.search.trim().toLowerCase();
    const match=items.filter(x=>matchesAudit(x,term));
    count.textContent=num(match.length)+" 条";
    list.replaceChildren();
    if(a.tab==="sites"){
      related.replaceChildren();
      const addresses=siteAddresses(r).filter(x=>matchesAudit(x,term));
      if(addresses.length)related.append(fieldSection(s,"已记录的管理地址",addresses,false));
      renderAccountTables(s,r,related,term);
      if(!match.length&&related.childElementCount)return;
    }
    if(!match.length){
      list.append(empty(term?"没有匹配项":"本次分析未找到相关记录",term?"换一个名称或目录试试。":"可对项目目录执行深入分析。受权限、文件类型和范围限制，结果可能不完整。"));
      return;
    }
    for(const x of match.slice(0,a.limit))list.append(a.tab==="sites"?siteCard(s,x):finding(s,x));
    if(match.length>a.limit)list.append(button("down","继续显示",()=>{a.limit+=60;redrawList()},"secondary"));
  };
  content.append(node("div","audit-filter",filterField("筛选名称、路径或关键词",a.search,value=>{a.search=value;a.limit=60;redrawList()}),count));
  content.append(desc(help[a.tab]),list);
  if(a.tab==="sites")content.append(related);
  redrawList();
}
function finding(s,x){
  return node("div","finding",node("div","meta",label(x.kind,x.kind==="框架"?"blue":x.kind==="算法"?"violet":""),el("strong","",x.title),el("span","result",x.value),el("span","confidence",x.level)),desc(x.basis),sourceLine(s,x.path,x.kind==="组件" && x.value==="目录记录"));
}
function siteCard(s,x){
  const top=node("div","meta",adorn("globe"),el("strong","",x.name),el("span","muted",x.server),x.ports?label("配置端口 "+x.ports,"blue"):null,label(x.status,x.status==="入口可见"?"ok":"amber"));
  const card=node("div","site-card",top);
  if(x.entry||x.root)card.append(sourceLine(s,x.entry||x.root,!x.entry));
  if(x.dependency)card.append(el("div","site-deps",x.dependency));
  if(x.relation)card.append(desc(x.relation));
  card.append(node("div","advice",x.advice),node("div","config-source",el("span","","配置"),sourceLine(s,x.path)));
  const r=reportOf(currentState(s)),slot=el("div","preview-actions");
  renderSiteActions(slot,s,r,r.sites.indexOf(x));
  card.append(slot);
  return card;
}
function resetTables(a){
  Object.assign(a,{dbIndex:0,tableIndex:0,tableFilter:"",rowSearch:"",rows:null,fileRequest:null,dbError:"",dbScroll:null,previewStopped:false});
}
function cancelFile(s){
  const a=currentState(s);
  if(a.fileRequest&&s.state==="ready")send("dbFileCancel",{id:s.id});
  a.fileRequest=null;
}
function dbLogin(s,source=null,table=""){
  const pg=source?.engine.startsWith("PostgreSQL");
  const name=source&&!pg&&!/\.ibd$/i.test(source.path)?source.name:"";
  dialog("连接数据库",'<form id="dbForm" autocomplete="off"><p class="note" id="dbTarget"></p><div class="pair"><div class="fill"><label>引擎</label><select id="dbEngine"><option value="mysql">MySQL</option><option value="postgres">PostgreSQL</option></select></div><div style="width:108px"><label>端口</label><input type="number" min="1" max="65535" id="dbPort" value="3306" required></div></div><label>业务数据库</label><input id="dbName" maxlength="64" required><label>数据库用户名</label><input id="dbUser" required placeholder="建议使用只读账号" autocomplete="off"><label>数据库密码</label><input type="password" id="dbPassword" autocomplete="new-password"><p class="note">仅使用本次输入的数据库凭据。只读查询普通表，每页 50 行，姓名、电话、邮箱等按原文显示。认证字段仅列结构。数据库需允许本机连接，SSH 需允许端口转发。</p><div class="row foot"><button type="button" id="cancel">取消</button><button class="primary">只读连接</button></div></form>');
  $("dbTarget").textContent="通过当前 SSH 连接到 "+s.title+" 上的 127.0.0.1。"+(table?"连接成功后定位「"+table+"」。":"");
  $("dbName").value=name;
  $("dbEngine").onchange=()=>{$("dbPort").value=$("dbEngine").value==="mysql"?3306:5432;};
  if(pg){$("dbEngine").value="postgres";$("dbEngine").onchange();}
  $("dbForm").onsubmit=e=>{
    e.preventDefault();
    const a=currentState(s);
    const opt={id:s.id,engine:$("dbEngine").value,port:Number($("dbPort").value),database:$("dbName").value.trim(),user:$("dbUser").value.trim(),password:$("dbPassword").value};
    $("dbPassword").value="";
    closeDialog();
    saveDatabaseView(a);cancelFile(s);dropLiveSource(a);
    Object.assign(a,{waiting:true,liveRequest:null,targetTable:table,dbError:"",dbPort:opt.port});
    send("dbConnect",opt);
    opt.password="";
    renderAudit(s);
  };
  (name?$("dbUser"):$("dbName")).focus();
}
function refreshComparison(){
  const s=active();
  if(!s||s.local||s.archived)return;
  if(s.auditOpen&&currentState(s).tab==="compare")renderAudit(s);
  else renderDirectory(s);
}
function comparedServers(s){
  const scope=currentState(s).compareScope||"all";
  return [...sessions.values()].filter(t=>!t.local&&!t.archived&&t.state==="ready"&&
    (scope==="all"||(scope==="selection"?s.compareSet?.has(t.id):scope==="group:"+groupName(t.profile))));
}
function chooseServers(s){
  const members=comparedServers(s);
  home();
  manageConnections(true);
  for(const t of members)if(config.profiles.includes(t.profile))checkedProfiles.add(t.profile);
  renderHosts();
}
function comparisonData(t){
  const a=currentState(t),r=reportOf(a);
  const fields=r?.basicInfo||[];
  const values=name=>fields.filter(x=>x.title===name).map(x=>x.value);
  const rows=[
    ["主机名",values("主机名")],["操作系统",values("操作系统")],["内核版本",values("内核版本")],["系统时区",values("系统时区")],
    ["PVE 虚拟化",fields.filter(x=>x.group==="PVE 虚拟化"&&/集群|PVE 版本|节点名称|QEMU 虚拟机|LXC 容器|历史监控 VMID/.test(x.title)).map(x=>x.title+" · "+x.value)],
    ["虚拟机与容器配置",fields.filter(x=>x.group==="PVE 虚拟化"&&/^(QEMU|LXC) \d+$/.test(x.title)).map(x=>x.title+" · "+x.value)],
    ["网站",(r?.sites||[]).map(x=>x.name+(x.ports?" · "+x.ports:""))],
    ["静态首页标题",values("静态首页标题")],
    ["JumpServer 核心镜像",values("JumpServer 核心镜像版本")],
    ["应用框架",(r?.items||[]).filter(x=>x.kind==="框架").map(x=>x.title+" "+x.value)],
    ["数据库",(r?.databases||[]).map(x=>x.engine+" / "+x.name+(x.tables?.length?" · "+x.tables.length+" 张表":""))],
    ["跨机同名表",[]],
    ["容器",(r?.containers||[]).map(x=>x.name+" · "+x.image)],
    ["服务端口",fields.filter(x=>x.group==="服务端口").map(x=>x.title+" · "+x.value)],
    ["代理依赖",(r?.sites||[]).filter(x=>/代理|FastCGI|upstream/.test(x.dependency+x.relation)).map(x=>x.name+" → "+(x.dependency||x.relation))]
  ];
  return {
    name:t.title,group:groupName(t.profile),host:t.profile.host,port:t.profile.port||22,
    state:a.running?(r?"更新中，显示上次结果":"分析中"):a.error?(r?"更新失败，显示上次结果":"分析未完成"):r?"已分析":"待分析",
    timestamp:r?.timestamp||null,root:r?.root||null,mode:r?.mode||null,
    fields:Object.fromEntries(rows.map(([k,vals])=>[k,uniq(vals)]))
  };
}
// Only compare names in the selected reports. Keep row data out of exports.
function compareTableNames(targets,servers){
  const backups=[],physical=[];
  for(const [i,t] of targets.entries()){
    const r=reportOf(currentState(t)),folders=new Map();
    for(const db of r?.databases||[]){
      if(!["SQL 备份","InnoDB","MyISAM"].includes(db.engine)||!db.tables?.length)continue;
      const names=db.tables.map(row=>row.name).filter(Boolean);
      if(db.engine==="SQL 备份"){
        backups.push({i,name:db.name,names:new Set(names)});
      }else{
        const path=db.path||db.name;
        if(!folders.has(path))folders.set(path,{i,name:db.name,names:new Set()});
        for(const name of names)folders.get(path).names.add(name);
      }
    }
    physical.push(...folders.values());
  }
  let remaining=500000;
  for(const a of backups)for(const b of physical){
    const left=servers[a.i],right=servers[b.i];
    if(a.i===b.i||(left.host===right.host&&left.port===right.port))continue;
    if((remaining-=a.names.size)<0){
      for(const server of servers)server.fields["跨机同名表"].push("本次比较达到上限，部分组合未核对。可按分组缩小范围。");
      return;
    }
    let common=0;
    for(const name of a.names)if(b.names.has(name))common++;
    if(common<3)continue;
    const summary=common+" 张同名 · 仅备份 "+(a.names.size-common)+" 张 · 仅目录 "+(b.names.size-common)+" 张";
    left.fields["跨机同名表"].push(a.name+" ↔ "+right.name+" / "+b.name+" · "+summary);
    right.fields["跨机同名表"].push(b.name+" ↔ "+left.name+" / "+a.name+" · "+summary);
  }
}
const comparisonNote="按当前分析范围对照。跨机比较 SQL 备份与物理目录中已识别的表名，区分大小写，至少 3 张同名才列出。名称重合不能证明记录相同或服务相连。";
function exportComparison(s,servers){
  const exportedAt=new Date().toISOString();
  const report={format:"XYZ-SSH/compare/1",exportedAt,note:comparisonNote,servers};
  const lines=["# XYZ-SSH 多机对照","",comparisonNote,"","导出时间　"+exportedAt,""];
  for(const row of servers){
    lines.push("## "+markdownText(row.name),"",markdownText(row.group+" · "+sshAddress(row.host,row.port)+" · "+row.state),"");
    if(row.timestamp)lines.push(markdownText(row.timestamp+" · "+(row.mode==="quick"?"快速分析":"深入分析")+" · "+row.root),"");
    for(const [k,values] of Object.entries(row.fields)){
      if(values.length)lines.push("- "+k+"　"+values.map(markdownText).join("、"));
    }
    lines.push("");
  }
  send("export",{id:s.id,report,markdown:lines.join("\n")});
}
function compareSessions(s,content){
  const a=currentState(s),targets=comparedServers(s),servers=targets.map(comparisonData);
  compareTableNames(targets,servers);
  const choices=new Map([["all","全部已连接"]]);
  if(s.compareSet)choices.set("selection","本次勾选");
  for(const t of sessions.values())if(!t.local&&!t.archived&&t.profile){
    const group=groupName(t.profile);
    choices.set("group:"+group,group);
  }
  const scope=a.compareScope||"all";
  if(!choices.has(scope))choices.set(scope,scope.slice(6));
  const picker=el("select","compare-scope");
  picker.setAttribute("aria-label","选择对照范围");
  for(const [k,v] of choices)picker.add(new Option(v,k,false,k===scope));
  picker.onchange=()=>{a.compareScope=picker.value;renderAudit(s);};
  const addresses=servers.map(row=>sshAddress(row.host,row.port));
  const size=new Set(addresses).size;
  const count=label(targets.length+" 个会话 · "+size+" 个地址","ok");
  const save=button("download","导出对照",()=>exportComparison(s,servers),"secondary compare-export",!servers.length,"仅导出当前所列服务器的对照信息，不含手动摘录");
  content.append(node("div","compare-tools row",picker,count,el("span","fill"),save),desc(comparisonNote));
  if(size<2)content.append(node("div","audit-notice",targets.length>1?"当前会话使用同一地址和端口，请核对所选连接。":"可通过「添加服务器」选择其他 SSH 连接，或切换对照范围。"));
  if(!targets.length)return;
  const head=node("tr","",el("th","","分析项目")),body=el("tbody");
  const table=node("table","compare-grid",node("thead","",head),body);
  table.setAttribute("aria-label","服务器分析结果对照");
  table.style.minWidth=(110+targets.length*236)+"px";
  const shared=new Map();
  for(const [i,t] of targets.entries()){
    const row=servers[i];
    const view=button("arrow","查看",()=>{select(t.id);switchAudit(t,true,"overview");},"subtle",false,"查看 "+row.name+" 的基础信息");
    const th=node("th","",node("div","box-head",el("strong","",row.name),view),
      el("div","host-endpoint",addresses[i]),el("div","muted",row.group+" · "+row.state));
    th.scope="col";head.append(th);
  }
  const addRow=(key,vals)=>{
    const heading=el("th","",key);heading.scope="row";
    const tr=node("tr","",heading);
    for(const [i,entries] of vals.entries()){
      const cell=el("td");
      const append=(slot,x)=>slot.append(el("div","",x));
      if(!entries.length)cell.append(el("span","muted","—"));
      for(const x of entries.slice(0,4))append(cell,x);
      if(entries.length>4){
        const more=node("details","",el("summary","","另有 "+(entries.length-4)+" 项"));
        for(const x of entries.slice(4))append(more,x);
        cell.append(more);
      }
      tr.append(cell);
      if(key==="分析范围")continue;
      for(const v of entries){
        const k=key+" · "+v;
        if(!shared.has(k))shared.set(k,new Map());
        shared.get(k).set(addresses[i],servers[i].name);
      }
    }
    body.append(tr);
  };
  addRow("分析范围",servers.map(x=>x.timestamp?[(x.mode==="quick"?"快速":"深入")+" · "+(x.root==="/"?"常用目录":x.root),new Date(x.timestamp).toLocaleString("zh-CN",{hour12:false})]:[]));
  for(const key of Object.keys(servers[0].fields)){
    const vals=servers.map(x=>x.fields[key]);
    if(vals.some(items=>items.length))addRow(key,vals);
  }
  const scroll=node("div","compare-scroll",table);
  content.append(scroll);
  const matches=[...shared].filter(([,names])=>names.size>1);
  if(matches.length){
    const list=node("details","overview-box",el("summary","","多个地址中出现的相同记录 · "+num(matches.length)+" 项"));
    for(const [k,v] of matches)list.append(node("div","tech-line",el("span","",k),el("span","muted",[...v.values()].join("、"))));
    content.append(list);
  }
  return scroll;
}

select(0);
send("init");
