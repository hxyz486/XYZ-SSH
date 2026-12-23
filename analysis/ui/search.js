// Search only the selected session's analysis. Opening a table requests its preview.
const normalizeSearch=value=>String(value??"").normalize("NFKC").toLowerCase();
function searchText(x){
  if(!x||typeof x!=="object")return String(x??"");
  return Object.values(x).map(searchText).filter(Boolean).join(" · ");
}
function searchAnalysis(s,query){
  const a=currentState(s),r=baseReport(a),d=databaseReport(a);
  const terms=normalizeSearch(query).trim().split(/\s+/).filter(Boolean);
  const hits=[];
  const categories=new Map(groups.map(([key,caption])=>[key,caption]));
  const add=(tab,kind,name,summary,open,category=false)=>{
    const text=[categories.get(tab),kind,name,summary].join(" ");
    const key=normalizeSearch(text);
    if(!terms.every(t=>key.includes(t)))return;
    const title=normalizeSearch(name);
    const rank=(category?20:0)+(terms.includes(title)?10:terms.some(t=>title.includes(t))?6:terms.some(t=>normalizeSearch(kind).includes(t))?3:0);
    hits.push({tab,kind,name,summary,open,category,rank});
  };
  const go=(tab,filter="",mode=0)=>{
    a.search=filter;a.limit=60;
    if(tab==="containers")a.containerMode=mode;
    if(tab==="accounts")a.accountFilter="";
    switchAudit(s,true,tab);
  };
  for(const [key,caption] of groups)if(!s.archived||key!=="compare")
    add(key,"分析目录",caption,key==="accounts"?"网站 · 账号表匹配":"",()=>go(key),true);
  if(r){
    const facts=[...(r.basicInfo||[]),...(r.root==="/"?connectionFields(s,r):[])];
    for(const name of uniq(facts.map(x=>x.group))){
      add("overview",name==="PVE 虚拟化"?"分析目录":"分析种类",name,"",()=>go("overview",name),true);
    }
    add("overview","分析范围",r.mode==="quick"?"快速分析":"深入分析",
      searchText([r.root==="/"?"常用目录":r.root,r.timestamp,bytes(r.readBytes)]),()=>go("overview"));
    for(const fact of facts){
      const kind=fact.group+(fact.category==="accountAudit"?" · 登录事件复核":"");
      add("overview",kind,fact.title,searchText([fact.value,fact.status,fact.basis,fact.path]),()=>{
        go("overview",fact.title);
        const rows=[...$("audit").querySelectorAll(".fact-row")];
        const row=rows.find(x=>x.querySelector(".fact-title").textContent===fact.title&&x.querySelector(".fact-value").textContent===String(fact.value));
        if(row){row.querySelector("details").open=true;row.scrollIntoView({block:"center"});}
      });
    }
    const containers=r.containers||[],byPath=new Map(containers.map(c=>[c.path,c]));
    for(const x of r.items||[]){
      if(x.kind==="容器"&&byPath.has(x.path))continue;
      const tab=x.kind==="算法"?"algorithms":x.kind==="容器"?"containers":["工作流","媒体","关联"].includes(x.kind)?"flows":"apps";
      add(tab,x.kind,x.title,searchText([x.value,x.level,x.basis,x.path]),()=>go(tab,x.title));
    }
    for(const x of r.sites||[])add("sites","网站配置",x.name,searchText(x),()=>go("sites",x.name));
    if(containers.length){
      for(const [mode,name] of containerModes.entries())
        add("containers","分析种类",name,"",()=>go("containers","",mode),true);
    }
    for(const x of containers)add("containers","容器服务",x.name,searchText(x),()=>{
      const mount=x.mounts.some(m=>terms.some(k=>normalizeSearch(m).includes(k)));
      go("containers",x.name,mount?1:0);
    });
    for(const warning of r.warnings||[])add("overview","采集记录","读取提示",warning,()=>{
      go("overview");$("audit").querySelector(".warnings")?.scrollIntoView({block:"center"});
    });
    for(const x of r.collection?.stages||[])add("overview","采集记录",x.name,searchText([bytes(x.readBytes),x.folders+" 个目录"]),()=>{
      go("overview");const log=$("audit").querySelector(".collection-log");if(log){log.open=true;log.scrollIntoView({block:"nearest"});}
    });
  }
  for(const x of websiteMatches(a,r)){
    const kind="网站账号表匹配 · "+x.kind;
    add("accounts",kind,x.table,searchText([x.site,x.db.name,x.db.engine,x.status,x.basis,x.db.path]),()=>go("accounts",x.table));
  }
  const sources=dbSources(a,d);
  for(const [i,db] of sources.entries()){
    const scope=[db.engine,db.name,db.path].filter(Boolean).join(" · ");
    const view=a.dbIndex===i?null:a.dbViews.get(db);
    const models=new Map(classifySchema(db).map(row=>[row.index,row]));
    add("db","数据源",db.name,scope+" · "+(db.note||""),()=>focusTable(s,db,0));
    for(const [j,t] of db.tables.entries()){
      const model=models.get(j);
      const rows=a.dbIndex===i&&a.tableIndex===j?a.rows:view?.table===t.name?view.rows:null;
      const cols=uniq([...(t.cols||[]),...(t.hiddenCols||[]),...(rows?.allCols||rows?.cols||[])]);
      const info=[scope,t.path,tableCount(t)!=null?num(tableCount(t))+" 条":"",t.note,model?.basis,
        cols.length?"字段 "+cols.join(" · "):"",rows?.note,rows?.preview||t.preview];
      add("db",model?"网站账号 · "+model.kind:"数据表",t.name,searchText(info),()=>{
        if(!focusTable(s,db,j))return;
        const match=str=>terms.some(term=>normalizeSearch(str).includes(term));
        const field=[...$("audit").querySelectorAll(".db-columns .tagwrap code")].find(el=>match(el.textContent));
        if(field){
          field.closest("details").open=true;field.classList.add("found");
          field.scrollIntoView({block:"nearest"});
        }
        const cell=[...$("audit").querySelectorAll(".table-scroll td:not(.row-index)")].find(el=>match(el.textContent));
        if(cell){cell.classList.add("found");cell.scrollIntoView({block:"center",inline:"center"});}
      });
    }
  }
  return hits.sort((a,b)=>b.rank-a.rank);
}
function renderAnalysisSearch(s,panel){
  const a=currentState(s),query=a.globalSearch.trim(),hits=searchAnalysis(s,query);
  const terms=uniq(normalizeSearch(query).split(/\s+/)).sort((x,y)=>y.length-x.length);
  function highlight(element){
    const raw=element.textContent,key=normalizeSearch(raw);
    if(key.length!==raw.length)return element;
    const parts=[];
    let from=0;
    while(from<raw.length){
      let at=raw.length,size=0;
      for(const t of terms){
        const pos=key.indexOf(t,from);
        if(pos>=0&&pos<at){at=pos;size=t.length;}
      }
      if(!size)break;
      parts.push(raw.slice(from,at),el("mark","",raw.slice(at,at+size)));
      from=at+size;
    }
    if(parts.length)element.replaceChildren(...parts,raw.slice(from));
    return element;
  }
  const head=node("div","audit-head",node("div","audit-heading",adorn("search"),title("分析搜索"),label(num(hits.length)+" 项","ok")),
    el("span","muted ellipsis fill",s.title+" · 当前分析结果"),button("x","退出搜索",()=>clearAnalysisSearch(s),"secondary"));
  const content=el("div","audit-content search-results");
  panel.replaceChildren(head,content);
  if(!hits.length){content.append(empty("没有匹配的分析结果","可搜索目录名、分析种类、字段、内容或来源路径。多个关键词用空格分隔。"));return;}
  const keys=new Map(groups.map(([k,caption,glyph])=>[k,{caption,glyph}]));
  const selector=el("div","row result-filter"),rows=el("div","analysis-hits");
  content.append(selector,rows);
  const categories=new Map();
  for(const hit of hits)categories.set(hit.tab,(categories.get(hit.tab)||0)+1);
  let filter="",limit=60;
  function draw(){
    for(const b of selector.children)b.classList.toggle("active",b.dataset.key===filter);
    const visible=filter?hits.filter(h=>h.tab===filter):hits;
    rows.replaceChildren();
    for(const h of visible.slice(0,limit)){
      const {caption,glyph}=keys.get(h.tab);
      const line=node("div","row",label(caption,"blue"),highlight(el("span","muted",h.kind)),highlight(el("strong","ellipsis",String(h.name))));
      const details=node("div","fill",line);
      if(h.summary){
        const text=normalizeSearch(h.summary),term=terms.find(t=>text.includes(t));
        const begin=term?Math.max(0,text.indexOf(term)-35):0;
        details.append(highlight(el("div","hit-summary",(begin?"…":"")+h.summary.slice(begin,begin+220)+(begin+220<h.summary.length?"…":""))));
      }
      const item=node("button","analysis-hit",adorn(glyph),details,adorn("right"));
      item.title=caption+" · "+h.kind+" · "+h.name;
      item.onclick=h.open;
      rows.append(item);
    }
    if(visible.length>limit)rows.append(button("down","显示更多",()=>{limit+=60;draw();},"secondary"));
  }
  for(const [key,n] of [["",hits.length],...categories]){
    const tab=el("button","",(key?keys.get(key).caption:"全部")+" "+num(n));tab.dataset.key=key;
    tab.onclick=()=>{filter=key;limit=60;draw();};selector.append(tab);
  }
  draw();
}
function clearAnalysisSearch(s){
  const a=currentState(s);a.globalSearch="";
  $("analysisQuery").value="";syncAudit(s);
}
$("analysisQuery").oninput=e=>{
  if(e.isComposing)return;
  const s=active();if(!s||s.local)return;
  const a=currentState(s);
  a.globalSearch=$("analysisQuery").value;
  if(a.globalSearch.trim())switchAudit(s,true);else syncAudit(s);
};
$("analysisQuery").addEventListener("compositionend",e=>e.target.dispatchEvent(new Event("input")));
$("analysisQuery").onkeydown=e=>{
  if(!e.isComposing&&e.key==="Enter")$("audit").querySelector(".analysis-hit")?.click();
};
$("focusAnalysisSearch").onclick=()=>{
  if($("sidebar").classList.contains("compact"))sidebar(false);
  $("analysisQuery").focus();$("analysisQuery").select();
};
