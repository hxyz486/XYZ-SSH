// Values collected from a host are rendered as text, including file paths.
function matchesAudit(item,term){
  return !term||Object.values(item).some(value=>String(value).toLowerCase().includes(term));
}
function sshAddress(host,port){
  return (host?.includes(":")&&!host.startsWith("[")?"["+host+"]":host)+":"+(port||22);
}
function connectionFields(s,r){
  const peer=r.sshPeer, host=s.profile.host,port=s.profile.port||22;
  if(!host)return [];
  const address=sshAddress(host,port);
  const actual=peer?sshAddress(peer.host,peer.port):address;
  return [{group:"系统与连接",title:"SSH 连接",value:actual,status:"本次连接",path:"",
    basis:"登录目标 "+address+"。"+(peer?"对端地址来自已建立的 SSH 连接。":"地址来自本次连接设置。")+"经过端口转发时，服务端配置可能不同。"}];
}
function evidenceRow(s,x){
  const tone={"实时":"ok","本次连接":"ok","已核实":"ok","启用链接":"ok","待复核":"amber","未确认启用":"amber","启动日志":"blue","历史日志":"blue","文件统计":"blue"}[x.status]||"";
  const head=node("summary","",adorn("right"),el("span","fact-title",x.title),el("span","fact-value",x.value),label(x.status,tone));
  head.title="展开查看依据和来源";
  const copy=button("copy","",()=>copyValue(x.value),"mini copy-fact",false,"复制"+x.title);
  copy.setAttribute("aria-label",copy.title);
  const basis=node("div","fact-basis",desc(x.basis));
  // Multi-source results retain independent SFTP locations for verification.
  for(const part of x.path.split(" ↔ "))if(part)basis.append(sourceLine(s,part,part==="/etc/systemd/system"));
  return node("div","fact-row",node("details","",head,basis),copy);
}
function fieldSection(s,name,rows,expand){
  const iconName={"系统与连接":"server","服务端口":"pulse","PVE 虚拟化":"stack","数据库与业务":"data","网站与应用":"globe","文件与存储":"folder","工作台":"code","日志与活动":"book"}[name]||"list";
  const head=node("div","box-head",node("div","meta",adorn(iconName),el("strong","",name)),el("span","muted",num(rows.length)+" 项"));
  const grid=el("div","fact-grid");
  const card=node("section","overview-box facts",head,grid);
  card.dataset.group=name;
  for(const x of rows){
    const row=evidenceRow(s,x);
    row.querySelector("details").open=expand;
    grid.append(row);
  }
  return card;
}
function stackOverview(s,r){
  const of=k=>r.items.filter(x=>x.kind===k);
  const features=node("div","overview-box",node("div","box-head",node("div","meta",adorn("stack"),el("strong","","应用与数据")),button("right","应用栈",()=>gotoTab(s,"apps"),"subtle")));
  for(const [title,group,v] of [
    ["框架","apps",of("框架").map(x=>x.title+" "+x.value)],
    ["组件","apps",of("组件").map(x=>x.title)],
    ["容器","containers",of("容器").map(x=>x.title)],
    ["数据源","db",r.databases.map(x=>x.engine+" · "+x.name).concat(of("数据文件").map(x=>x.title))],
    ["算法","algorithms",of("算法").map(x=>x.title)],
    ["工作流","flows",of("工作流").map(x=>x.title)]
  ]){
    const values=uniq(v);
    if(!values.length)continue;
    const line=node("div","tech-line",el("span","muted",title));
    const tags=el("div","tagwrap");
    for(const value of values.slice(0,9)){
      const b=el("button","chip",value);b.onclick=()=>gotoTab(s,group);tags.append(b);
    }
    if(values.length>9)tags.append(el("span","muted","+"+(values.length-9)));
    line.append(tags);features.append(line);
  }
  if(features.children.length===1)features.append(desc("未读取到应用清单，可从文件面板选择部署目录。"));
  const web=node("div","overview-box",node("div","box-head",node("div","meta",adorn("globe"),el("strong","","网站入口")),button("right","全部站点",()=>gotoTab(s,"sites"),"subtle")));
  for(const x of (r.sites||[]).slice(0,6)){
    const b=node("button","overview-link",el("span","",x.name+(x.ports?" · "+x.ports:"")),label(x.status,x.status==="入口可见"?"ok":"amber"));
    b.onclick=()=>{gotoTab(s,"sites");const field=$("audit").querySelector(".audit-search input");field.value=x.name;field.dispatchEvent(new Event("input"));};
    web.append(b);
  }
  if(!r.sites?.length)web.append(desc("当前范围内没有读到站点配置。"));
  return node("div","stack-overview",features,web);
}
function collectionLog(r){
  const c=r.collection;
  const caption=node("summary","",adorn("right"),el("span","","采集记录"),el("span","muted",c.stages.length+" 个阶段"));
  const box=node("details","collection-log",caption,
    desc("读取 "+bytes(r.readBytes)+" / "+bytes(c.readLimit)+"　·　目录 "+num(r.folders)+" / "+num(c.folderLimit)+"　·　受限 "+num(c.errors)+" 项"));
  const steps=el("div","stage-list");
  for(const x of c.stages){
    const details=[bytes(x.readBytes),num(x.folders)+" 个目录",x.elapsed+" 秒"];
    if(x.errors)details.push("受限 "+x.errors+" 项");
    if(x.warnings)details.push(x.warnings+" 条提示");
    steps.append(node("div","stage-line",el("span","",x.name),el("span","muted",details.join("　·　"))));
  }
  box.append(steps,desc("按分析阶段统计读取量。未展开的目录、超出限制或无权限读取的文件可能没有结果。"));
  return box;
}
function siteAddresses(r){
  // Reuse attributed observations already present in the report. A previous
  // request is not evidence that an endpoint still works on this machine.
  const allowed=new Set(["后台登录地址","网站后台登录地址","管理入口","管理地址","后台地址"]);
  return (r.basicInfo||[]).filter(f=>{
    if(f.group!=="网站与应用"||!allowed.has(f.title)||!f.path||typeof f.value!=="string")return false;
    try{
      const u=new URL(f.value);
      return ["http:","https:"].includes(u.protocol)&&!u.username&&!u.password&&!u.search&&!u.hash;
    }catch{return false;}
  });
}
function siteBrief(s,r){
  const a=currentState(s),sites=r.sites||[],addresses=siteAddresses(r);
  const events=(r.basicInfo||[]).filter(x=>x.category==="accountAudit");
  if(!sites.length&&!addresses.length&&!events.length)return null;
  const models=websiteMatches(a,r).filter(x=>tableCount(x.db.tables[x.index])!==0).slice(0,3);
  const box=node("section","overview-box web-summary",
    node("div","box-head",node("div","meta",adorn("globe"),el("strong","","网站与登录记录"),
      events.length?label(num(events.length)+" 项登录事件待复核","amber"):null),
      node("div","meta",models.length||events.length?button("data","账号与角色",()=>{a.accountFilter="";gotoTab(s,"accounts");},"subtle"):null,
        button("right","网站详情",()=>gotoTab(s,"sites"),"subtle"))));
  for(const x of sites.slice(0,3)){
    const row=node("div","summary-site",el("strong","",x.name),label(x.server||"站点配置","blue"));
    for(const url of (x.webUrls||[]).slice(0,2))
      row.append(node("div","summary-link",el("code","",url),button("copy","",()=>copyValue(url),"mini",false,"复制网站地址")));
    if(!x.webUrls?.length)row.append(el("span","muted",x.ports?"配置端口 "+x.ports:"未确认对外地址"));
    row.append(el("span","fill"),el("span","muted",x.status||"配置记录"));
    box.append(row);
  }
  if(sites.length>3)box.append(desc("另有 "+num(sites.length-3)+" 条站点配置，可在网站详情查看。"));
  for(const f of addresses.slice(0,4))box.append(evidenceRow(s,f));
  for(const f of events.slice(0,2))box.append(evidenceRow(s,f));
  const samples=accountSamples(s,models);
  for(const x of samples){
    const values=x.rows.slice(0,3).map(row=>[row.name,row.role,row.admin,row.state].filter(Boolean).join(" · "));
    const line=node("div","summary-accounts",el("b","",x.db.name+" / "+x.table),el("span","muted",x.site));
    if(values.length)line.append(el("div","",values.join("　｜　")));
    line.append(desc(x.rows.length?"业务账号样本 · 实际权限待核对":x.note));
    box.append(line);
  }
  if(!models.length&&sites.length)box.append(desc("本次没有可展示的业务账号。独立数据库服务器需要分别连接。"));
  box.append(el("div","muted",(addresses.length?"展开管理地址可查看原始记录。":"本次未读到有来源的管理地址。")+
    (r.mode==="quick"&&!addresses.length?"深入分析可核对更多历史记录。":"")+
    "站点配置和历史记录不能证明当前可访问。"));
  return box;
}
function overview(s,content,r){
  const a=currentState(s),sites=r.sites||[],info=r.basicInfo||[];
  const fields=[...info];
  const hostname=info.find(x=>x.title==="主机名")?.value;
  const peer=connectionFields(s,r);
  if(r.root==="/")fields.splice(Math.min(2,fields.length),0,...peer);
  const date=new Date(r.timestamp).toLocaleString("zh-CN",{hour12:false});
  content.append(node("div","audit-summary",node("div","intro",adorn("server"),el("strong","",hostname||s.title),
    el("span","host-endpoint",sshAddress(s.profile.host,s.profile.port)),label(r.mode==="quick"?"快速分析":"深入分析")),el("span","muted",date)));
  const detail=[r.root==="/"?"常用部署目录":r.root,num(r.folders)+" 个目录","读取 "+bytes(r.readBytes),(r.elapsed??"—")+" 秒"];
  if(r.containers?.length)detail.push(num(r.containers.length)+" 个容器");
  content.append(node("div","scan-detail",el("span","",detail.join("　·　")),r.collection?collectionLog(r):null));
  const metrics=el("div","audit-metrics");
  const count=k=>uniq(r.items.filter(x=>x.kind===k).map(x=>x.title)).length;
  for(const [t,i,k,n,c] of [["框架","stack","apps",count("框架"),"blue"],["站点配置","globe","sites",sites.length,"ok"],["数据源","data","db",dbSources(a,r).length,"amber"],["算法标记","lock","algorithms",count("算法"),"violet"]]){
    const tile=node("button","metric-tile "+c,adorn(i),el("span","",t),el("strong","",num(n)),adorn("right","chev"));
    tile.onclick=()=>gotoTab(s,k);metrics.append(tile);
  }
  content.append(metrics);
  const web=siteBrief(s,r);
  if(web)content.append(web);
  if(r.warnings.length){
    const d=node("details","warnings",node("summary","","读取提示 · "+r.warnings.length+" 条"),...r.warnings.map(x=>desc(x)));
    d.open=true;content.append(d);
  }
  const sections=el("div","overview-sections"),numRows=el("span","muted");
  let expanded=false;
  const toggle=button("down","展开依据",()=>{
    expanded=!expanded;
    for(const row of sections.querySelectorAll(".fact-row details"))row.open=expanded;
    toggle.replaceChildren(adorn(expanded?"up":"down"),expanded?"收起依据":"展开依据");
  },"show-sources");
  function redraw(){
    const term=a.search.trim().toLowerCase(),rows=fields.filter(x=>matchesAudit(x,term));
    sections.replaceChildren();
    numRows.textContent=num(rows.length)+" 项";
    toggle.disabled=!rows.length;
    const groups=uniq(rows.map(x=>x.group));
    if(!rows.length&&term){sections.append(empty("没有匹配的基础信息","可按字段、值、来源文件或核对依据搜索。"));return;}
    let inserted=false;
    for(const group of groups){
      const card=fieldSection(s,group,rows.filter(x=>x.group===group),expanded);
      if(!term&&group==="服务端口"){
        sections.append(node("div","overview-lower",card,stackOverview(s,r)));
        inserted=true;
      }else sections.append(card);
    }
    if(!term&&!inserted)sections.append(stackOverview(s,r));
    if(!term&&r.root!=="/")sections.prepend(desc("当前只分析所选文件或目录。可切换到整机分析结果查看系统信息。"));
  }
  if(fields.length){
    const field=filterField("筛选基础信息、端口或来源路径",a.search,v=>{a.search=v;redraw();});
    content.append(node("div","audit-filter overview-filter",field,numRows,el("span","fill"),toggle));
  }
  content.append(sections);redraw();
  content.append(desc(r.mode==="quick"?"配置和历史日志仅反映各自记录的状态。深入分析可核对更多源码、业务数据和日志。":"仅显示本次读取到的信息。配置端口未验证可达性，物理文件统计请结合数据库快照核对。"));
}
