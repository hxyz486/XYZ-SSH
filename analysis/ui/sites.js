// A matching directory identifies a candidate deployment, not the runtime
// handling of any account. Never infer a relationship just from a file name.
function algorithmOrigin(path,sites){
  const file=String(path||"").split("!/")[0];
  const names=[];
  if(file.startsWith("/")&&!file.split("/").includes("..")){
    for(const site of sites){
      const root=String(site.root||"").replace(/\/+$/,"");
      if(root.startsWith("/")&&file.startsWith(root+"/")&&site.name)names.push(site.name);
    }
  }
  const matches=uniq(names);
  return matches.length===1?"位于 "+matches[0]+" 的站点目录":
    matches.length?"多个站点目录匹配，归属待核对":"当前分析范围内，站点归属待核对";
}
function siteEvidence(s,r,matches){
  const sections=[];
  const events=(r?.basicInfo||[]).filter(x=>x.category==="accountAudit"&&
    matches(["登录事件复核",x.title,x.value,x.basis,x.path,x.status].join(" ")));
  if(events.length){
    const section=fieldSection(s,"登录事件复核",events,false);
    section.querySelector(".fact-grid").before(desc("每项来自同一日志或同一审计表。相同名称或编号不足以确认账号归属。"));
    sections.push(section);
  }
  const algorithms=[];
  for(const x of r?.items||[]){
    if(x.kind!=="算法")continue;
    const origin=algorithmOrigin(x.path,r.sites||[]);
    const use=x.level==="依赖"&&x.title==="bcrypt"?"口令散列依赖 · 版本 "+x.value:x.value;
    if(matches(["算法依据",origin,x.title,x.level,use,x.basis,x.path].join(" ")))
      algorithms.push({...x,value:use,basis:[origin,x.basis].filter(Boolean).join("　·　")});
  }
  if(algorithms.length){
    const heading=node("div","box-head",node("div","meta",adorn("lock"),el("strong","","算法依据")),label(num(algorithms.length)+" 项","violet"));
    const section=node("section","overview-box site-algorithms",heading,
      desc("口令散列用于校验，不能直接还原原文。代码标记、类常量和依赖只能作为线索，具体字段的处理方式仍需核对。"));
    section.dataset.group="算法依据";
    const list=el("div","audit-list");
    let count=0;
    function add(){
      for(const item of algorithms.slice(count,count+5))list.append(finding(s,item));
      count+=5;
      more.hidden=count>=algorithms.length;
    }
    const more=button("down","显示更多依据",add,"secondary");
    section.append(list,more);add();
    sections.push(section);
  }
  return sections;
}
function requestPreview(s,r,index){
  if(s.state!=="ready"||!r.resultId||!r.sites[index]?.staticPreview)return;
  s.preview={index,resultId:r.resultId,pending:true};
  send("sitePreview",{id:s.id,resultId:r.resultId,index});
  refreshPreview(s);
}
function autoPreview(s,r){
  if(s.triedPreview||s.preview||!r.resultId||s.state!=="ready")return;
  const matches=r.sites.map((x,i)=>({x,i})).filter(({x})=>x.staticPreview&&!/\/index\.nginx-debian\.html$|^\/www\/server\/nginx\/html\//i.test(x.entry));
  if(matches.length!==1)return;
  s.triedPreview=true;
  requestPreview(s,r,matches[0].i);
}
function previewEvent(s,m){
  if(s.state!=="ready")return;
  if(m.type==="siteServiceResult"){
    if(s.serviceOperation?.resultId!==m.resultId||s.serviceOperation?.index!==m.index)return;
    s.serviceOperation=m;
    const panel=$("serviceDetails");
    if(panel?.dataset.request===s.id+"/"+m.resultId+"/"+m.index)drawService(s);
    else if(s===active())toast(m.message);
    refreshPreview(s);return;
  }
  if(m.type==="siteStopped")s.preview=null;
  else if(s.preview?.resultId===m.resultId&&s.preview?.index===m.index){
    s.preview=m;
    if(m.type==="siteReady"&&s===active()&&currentState(s).tab!=="sites")toast("网站已在本机搭建静态预览，点击「网站」打开。");
  }else return;
  refreshPreview(s);
}
function refreshPreview(s){
  if(s!==active())return;
  const a=currentState(s),r=reportOf(a);
  renderDirectory(s);
  if(!s.auditOpen||a.tab!=="sites"||!r)return;
  for(const slot of $("audit").querySelectorAll(".preview-actions")){
    renderSiteActions(slot,s,r,+slot.dataset.index);
  }
}
function renderSiteActions(slot,s,r,index){
  const x=r.sites[index],p=s.preview;
  slot.dataset.index=String(index);
  slot.replaceChildren();
  if(s.archived||s.state!=="ready"){
    for(const url of x.webUrls||[])slot.append(el("code","",url));
    return;
  }
  const match=p?.resultId===r.resultId&&p?.index===index;
  const stop=()=>send("siteStop",{id:s.id});
  if(match&&p.pending)slot.append(label("正在搭建静态预览…","blue"),button("x","取消",stop));
  else if(match&&p.url){
    const open=button("open","打开静态预览",()=>send("openUrl",{url:p.url}),"primary",false,p.url);
    slot.append(open,button("x","停止",stop,"secondary"),
      label("首页可访问 · "+p.assets+" 个资源"+(p.skipped?" · 跳过 "+p.skipped+" 项":""),"ok"));
  }else if(x.staticPreview&&r.resultId){
    if(match&&p.message)slot.append(el("span","save-error",p.message));
    slot.append(button("globe",p?.url?"切换到此站预览":"搭建静态预览",()=>requestPreview(s,r,index),"secondary",!!p?.pending));
  }
  if(x.service&&r.resultId){
    slot.append(button("server","副本服务",()=>serviceDialog(s,r,index),"secondary",!!s.serviceOperation?.busy,"核对服务状态，在工作副本上启动已有服务"));
    const op=s.serviceOperation;
    if(op?.resultId===r.resultId&&op.index===index&&op.state==="running")slot.append(label("服务运行中 · 页面待核对","ok"));
  }
  for(const url of x.webUrls||[]){
    const access=button("open",url,()=>send("openUrl",{url}),"web-address",false,"在浏览器打开配置地址，服务状态未验证");
    slot.append(access);
  }
  if(index===0&&r.sites.length>1&&!currentState(s).search?.trim()&&
    (websiteMatches(currentState(s),r).length||r.basicInfo?.some(item=>item.category==="accountAudit")||
      r.items?.some(item=>item.kind==="算法"))){
    slot.append(button("down","查看账号与分析依据",()=>{
      $("audit").querySelector(".site-related")?.scrollIntoView({block:"start"});
    },"subtle",false,"跳转到本次分析的账号、登录事件与算法依据"));
  }
  if(x.staticPreview)slot.append(el("small","site-hint","仅本机可见 · 禁用脚本、表单和外部资源 · 闲置 15 分钟自动停止"));
  else if(x.webUrls?.length)slot.append(el("small","site-hint","原站地址来自配置，需对应服务正在运行。"));
}
function serviceDialog(s,r,index){
  const site=r.sites[index], service=site.service;
  dialog("副本站点服务",'<div id="serviceDetails"></div><div id="serviceStatus" role="status"></div><div class="auto-check"><label><input type="checkbox" id="confirmCopy">我确认当前服务器是可修改的隔离副本</label></div><div class="row foot"><button id="cancel">关闭</button><button id="serviceCheck" class="secondary">查询状态</button><button id="serviceStart" class="primary" disabled>启动服务</button></div>');
  const panel=$("serviceDetails");
  panel.dataset.request=s.id+"/"+r.resultId+"/"+index;
  panel.append(el("strong","",site.name+" · "+service.name),el("p","",s.tab.title),
    el("div","note","状态查询"),el("code","",service.check),el("div","note","仅在服务已停止且确认后执行"),el("code","",service.start),
    el("p","service-warning","启动会执行副本内已有的程序，可能写入日志、对外监听并影响同一服务下的其他站点。请核对网络隔离和运行权限。关闭窗口不会停止该服务。"));
  function submit(action){
    if(s!==active()||s.state!=="ready"||s.serviceOperation?.busy||!currentState(s).history.includes(r))return;
    const start=action==="start";
    if(start&&(!$("confirmCopy").checked||s.serviceOperation?.state!=="stopped"))return;
    s.serviceOperation={index,resultId:r.resultId,busy:true,message:start?"正在启动并复核状态…":"查询中…"};
    send("siteService",{id:s.id,resultId:r.resultId,index,action,confirmedCopy:start});
    drawService(s);
  }
  $("confirmCopy").onchange=()=>drawService(s);
  $("serviceCheck").onclick=()=>submit("status");
  $("serviceStart").onclick=()=>submit("start");
  submit("status");
}
function drawService(s){
  const op=s.serviceOperation;
  if(!$("serviceStatus")||!op)return;
  $("serviceStatus").textContent=op.message;
  $("serviceCheck").disabled=!!op.busy;
  $("confirmCopy").disabled=op.state!=="stopped";
  $("serviceStart").disabled=op.state!=="stopped"||!$("confirmCopy").checked;
}
