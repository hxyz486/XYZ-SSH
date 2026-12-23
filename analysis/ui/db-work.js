// One job per SSH session. Data-source objects are scoped to one immutable
// report or one live connection, even when two servers have identical names.
const workViews=new WeakMap();
function workView(db){
  if(!workViews.has(db))workViews.set(db,{
    query:"",regex:false,allTables:false,hide:false,cards:new Map(),cardErrors:new Map(),
    format:"csv",message:"",error:"",result:null,hit:null,expanded:true
  });
  return workViews.get(db);
}
function startTableJob(s,db,report,action,options={}){
  const a=currentState(s),v=workView(db);
  const live=db===a.live;
  if(s.state!=="ready"||a.dbJob||a.waiting||a.fileRequest)return false;
  const scope=live?{live:true,connectionId:db.connectionId}:
    {resultId:report?.resultId,source:report?.databases?.indexOf(db)??-1};
  if(!live&&(!scope.resultId||scope.source<0))return false;
  const requestId=++a.fileSequence;
  a.dbJob={db,requestId,action,options,scanned:0,count:0};
  if(action!=="cards"){
    v.message=v.error="";
    if(action==="search"){v.result=null;v.hit=null;}
  }
  send("dbWork",{id:s.id,requestId,action,...scope,...options});
  return true;
}
function getAccountCards(s,db,indices,report){
  const a=currentState(s),v=workView(db);
  const missing=indices.filter(i=>!v.cards.has(i)&&!v.cardErrors.has(i)).slice(0,6);
  if(missing.length&&!a.dbJob&&!a.running&&!a.waiting&&!a.fileRequest)
    startTableJob(s,db,report,"cards",{indices:missing});
  return {loading:!!missing.length,error:indices.map(i=>v.cardErrors.get(i)).find(Boolean)||"",
          cards:indices.map(i=>v.cards.get(i)).filter(Boolean)};
}
function workStatus(job){
  const title={search:"搜索中",empty:"核对空表",export:"导出中",cards:"读取账号样本"}[job.action];
  return (job.stopping?"正在取消":title)+" · "+job.db.name+
    (job.scanned?"　已读 "+num(job.scanned)+" 条　"+(job.action==="export"?"已写入 ":"命中 ")+num(job.count)+" 条":"");
}
function tableJobEvent(s,m){
  const a=currentState(s),job=a.dbJob;
  if(!job||job.requestId!==m.requestId)return;
  const {db,action,options}=job,v=workView(db);
  if(m.type==="dbWorkProgress"){
    Object.assign(job,{scanned:m.scanned,count:m.count});
    if(s===active()&&$("dbWorkProgress"))$("dbWorkProgress").textContent=workStatus(job);
    return;
  }
  a.dbJob=null;
  const data=m.result;
  if(action==="cards"){
    for(const index of options.indices){
      const card=data?.cards?.find(c=>c.index===index);
      if(card)v.cards.set(index,card);
      else v.cardErrors.set(index,m.message||"此表的记录未能可靠读取。");
    }
  }else if(!data){
    v.error=m.message||"数据库操作未完成。";
    if(s===active()&&a.tab!=="db")toast(v.error);
  }else if(action==="search"||action==="empty"){
    if(action==="empty"&&db===a.live){
      for(const t of db.tables)checkedCounts.delete(t);
    }
    for(const i of data.empty||[])if(db.tables[i])checkedCounts.set(db.tables[i],0);
    if(action==="search"){
      v.result={...data,options};v.expanded=true;
    }else{
      v.message="已确认 "+num(db.tables.filter(t=>tableCount(t)===0).length)+" 张空表。无法判断的表仍会显示。";
    }
  }else if(action==="export"){
    v.message="已导出 "+db.tables[options.index].name+" · "+num(data.count)+" 条 · "+num(data.columns)+" 列 · "+options.format.toUpperCase();
    if(s===active())toast(v.message);
  }
  if(s!==active()||!s.auditOpen||a.globalSearch?.trim())return;
  if(action==="cards"&&!["overview","accounts","sites","db"].includes(a.tab))return;
  // Preserve typing, selection and scroll when an automatic summary arrives.
  const old=$("audit").querySelector(".audit-content"),top=old?.scrollTop;
  const input=old?.contains(document.activeElement)&&document.activeElement.matches(".audit-search input")?document.activeElement:null;
  const selection=input?[input.selectionStart,input.selectionEnd]:null;
  renderAudit(s);
  const next=$("audit").querySelector(".audit-content");
  if(top&&action==="cards"&&next)next.scrollTop=top;
  if(input){
    const replacement=[...next?.querySelectorAll(".audit-search input")||[]].find(x=>x.placeholder===input.placeholder);
    if(replacement){replacement.focus({preventScroll:true});replacement.setSelectionRange(...selection);}
  }
}
function jobNotice(s,container,v){
  const a=currentState(s),job=a.dbJob;
  if(job){
    const step=el("span","",workStatus(job));step.id="dbWorkProgress";
    const stop=button("x","取消任务",()=>{
      job.stopping=true;stop.disabled=true;step.textContent=workStatus(job);
      send("dbWorkStop",{id:s.id,requestId:job.requestId});
    },"mini",!!job.stopping);
    container.append(node("div","row db-feedback",el("i","spinner"),step,el("span","fill"),stop));
  }else if(v.error||v.message){
    const box=node("div","row db-feedback"+(v.error?" problem":""),el("span","fill",v.error||v.message),
      button("x","",()=>{v.message=v.error="";box.remove();},"mini",false,"关闭消息"));
    box.setAttribute("role","status");container.append(box);
  }
}
function changeTable(s,index,scroll=null){
  const a=currentState(s);
  if(a.fileRequest)cancelFile(s);
  Object.assign(a,{tableIndex:index,rows:null,rowSearch:"",dbError:"",previewStopped:false,dbScroll:scroll});
}
function locateHit(s,db,hit){
  const a=currentState(s),v=workView(db);
  if(a.dbJob||a.waiting||a.fileRequest)return;
  a.tableFilter="";
  v.hit=hit;v.expanded=false;v.message=v.error="";
  if(tableCount(db.tables[hit.index])===0)v.hide=false;
  changeTable(s,hit.index);
  fetchPage(s,db,hit.index,Math.floor((hit.position-1)/(db.pageSize||50)),false,true,hit.digest);
}
function searchBar(s,content,r,db,mode){
  const a=currentState(s),v=workView(db),result=v.result;
  const online=s.state==="ready",busy=!!(a.waiting||a.fileRequest||a.dbJob);
  const search=filterField("搜索记录内容",v.query,q=>{v.query=q;});
  const input=search.querySelector("input");
  input.maxLength=320;input.disabled=!online;
  const regex=el("button","db-regex","正则");
  const scope=choose(["当前表","当前库"],v.allTables?1:0,i=>{v.allTables=i===1;apply();});
  scope.setAttribute("aria-label","记录搜索范围");
  const execute=(previous=null)=>{
    const options=previous||{query:v.query,regex:v.regex,allTables:v.allTables,index:a.tableIndex,
      digest:a.rows?.sourceSha256};
    if(!options.query.trim()){input.focus();return toast("请输入搜索内容。");}
    if(startTableJob(s,db,r,"search",options))renderAudit(s);
  };
  const go=button("search","搜索",()=>execute(),"primary db-find");
  const clear=button("x","",()=>{
    v.result=v.hit=null;v.message=v.error=v.query="";renderAudit(s);
  },"mini",busy,"清除搜索");
  function apply(){
    regex.setAttribute("aria-pressed",String(v.regex));
    regex.title=v.regex?"正在使用正则表达式，点击切换为普通文本":"正在使用普通文本，点击切换为正则表达式";
    input.placeholder=v.regex?"正则表达式，如 ^订单[0-9]+$":"搜索记录内容，按 Enter 搜索";
    search.classList.toggle("use-regex",v.regex);
    const canRead=v.allTables?db.tables.some(t=>previewMode(s,db,t,r)):!!mode;
    go.disabled=busy||!online||!canRead;
    go.title=!online?"请先连接 SSH":!canRead?"当前范围只有结构，选择可读表或连接数据库":
      "按记录搜索可读业务字段，忽略大小写";
  }
  regex.onclick=()=>{v.regex=!v.regex;apply();input.focus();};
  input.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();go.click();}};
  search.append(regex,clear);
  apply();
  content.append(node("div","db-search-line",scope,search,go));
  jobNotice(s,content,v);
  if(!result)return;
  const {options,hits,count,scanned,skipped,tables,offset=0}=result;
  const labelText=(options.allTables?"当前库":db.tables[options.index].name)+" · "+(options.regex?"正则":"文本")+"「"+options.query+"」";
  const head=node("summary","",el("strong","","命中 "+num(count)+" 条"),
    el("span","db-query-caption",labelText),el("span","muted","已读 "+num(scanned)+" 条 · "+num(tables)+" 张表"+
    (skipped?" · 跳过 "+num(skipped)+" 张":"")));
  head.title=labelText;
  const list=el("div","hit-list");
  const box=node("details","db-results",head,list);
  box.open=v.expanded;
  box.ontoggle=()=>{if(box.isConnected)v.expanded=box.open;};
  const end=offset+hits.length;
  if(offset||count>end){
    const to=n=>execute({...options,offset:n});
    list.append(node("div","row hit-pages",el("span","muted",num(offset+1)+" – "+num(end)+" / "+num(count)),
      button("up","上一组",()=>to(Math.max(0,offset-200)),"secondary",busy||!online||!offset),
      button("down","下一组",()=>to(end),"secondary",busy||!online||count<=end),
      desc("换组时重新搜索。在线数据可能变化。")));
  }
  for(const hit of hits){
    const key=db.tables[hit.index].name+" · "+hit.column;
    const b=node("button","db-hit",el("strong","",key),el("span","muted","第 "+num(hit.position)+" 条"),el("code","",hit.text));
    b.title=key+"　"+hit.text;b.disabled=busy||!online;
    b.onclick=()=>locateHit(s,db,hit);
    list.append(b);
  }
  if(!hits.length)list.append(desc(tables?"已读取的业务记录中没有匹配项。":"没有可完整读取的表。请检查格式、只读权限和数据源。"));
  if(skipped)list.append(desc("跳过仅有结构或读取不完整的表。"+
    (result.skippedIndices||[]).slice(0,8).map(i=>db.tables[i]?.name).join("、")+(skipped>8?" 等":"")));
  content.append(box);
}
function addExport(s,db,line,disabled){
  const a=currentState(s),v=workView(db),index=a.tableIndex,r=databaseReport(a);
  const format=choose(["CSV","JSON"],v.format==="json"?1:0,i=>v.format=i?"json":"csv","db-format");
  format.setAttribute("aria-label","导出格式");
  const run=filtered=>{
    const opts={index,format:v.format,label:db.tables[index].name,filtered,digest:a.rows?.sourceSha256};
    if(filtered)Object.assign(opts,{query:v.result.options.query,regex:v.result.options.regex});
    if(startTableJob(s,db,r,"export",opts))renderAudit(s);
  };
  line.append(format,button("download","导出整表",()=>run(false),"secondary export-table",disabled,
    "保存当前表全部可读取的业务记录，不受翻页或本页筛选影响"));
  if(v.result?.perTable?.[index]>0)
    line.append(button("download","导出匹配",()=>run(true),"secondary export-matches",disabled,
      "重新搜索本表，导出所有符合「"+v.result.options.query+"」的记录"));
}
function emptyButton(s,db,r){
  const a=currentState(s),v=workView(db);
  const b=el("button","hide-empty","隐藏空表");
  b.setAttribute("aria-pressed",String(v.hide));
  b.prepend(adorn("check"));
  b.title="仅隐藏已确认 0 条记录的表。未知行数和解析失败的表保留。";
  b.disabled=!v.hide&&!!(a.waiting||a.fileRequest||a.dbJob);
  b.onclick=()=>{
    v.hide=!v.hide;
    if(v.hide&&db===a.live&&s.state==="ready")startTableJob(s,db,r,"empty");
    renderAudit(s);
  };
  return b;
}
