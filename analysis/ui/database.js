// Only request a source already identified by the current backend report.
function dbSources(a,r){
  const list=[...(r?.databases||[])];
  const seen=new Set(list.map(d=>d.path));
  for(const item of r?.items||[]){
    if(item.kind!=="数据文件" || !item.path?.startsWith("/") || seen.has(item.path))continue;
    seen.add(item.path);
    list.push({candidate:true,engine:item.value,name:item.title,path:item.path,tables:[]});
  }
  if(a.live)list.unshift(a.live);
  return list;
}
function previewMode(s,db,t,r){
  if(!t||!db)return "";
  const a=currentState(s),cols=t.cols||[];
  const readable=cols.some(c=>!t.hiddenCols?.includes(c)&&!t.unavailableCols?.includes(c));
  if(db===a.live)return readable?"live":"";
  if(!r?.resultId||!r.databases.includes(db))return "";
  if(t.physicalPreview)return "physical";
  return ["SQLite","SQL 备份"].includes(db.engine)&&db.sourceSha256&&(!cols.length||readable)?"file":"";
}
function fetchPage(s,db,index,page,refresh=false,redraw=true,digest=null){
  const a=currentState(s),r=reportOf(a);
  if(s.state!=="ready"||a.waiting||a.fileRequest||!Number.isSafeInteger(page)||page<0)return;
  const mode=previewMode(s,db,db.tables[index],r);
  if(!mode||db===a.live&&a.dbJob?.db===db)return;
  if(refresh){workView(db).hit=null;workView(db).cards.delete(index);workView(db).cardErrors.delete(index);}
  a.dbError="";a.previewStopped=false;
  if(db===a.live){
    a.liveRequest={db,index};
    a.waiting=true;send("dbPage",{id:s.id,index,page});
  }else{
    a.fileRequest=++a.fileSequence;
    send("dbFilePage",{id:s.id,resultId:r.resultId,source:r.databases.indexOf(db),index,page,
                       refresh,requestId:a.fileRequest,digest:refresh?undefined:digest||a.rows?.sourceSha256});
  }
  if(redraw)renderAudit(s);
}
function showRecord(s,t,entry,fields){
  dialog(t.name+" · 第 "+num(entry.position)+" 条",'<div id="recordView"></div><div class="row foot"><button id="cancel">关闭</button><button class="primary" id="copyRecord">复制记录</button></div>');
  $("recordView").dataset.session=String(s.id);
  for(const col of fields){
    const value=entry.values[col]===null?"NULL（数据库空值）":entry.values[col]??"—";
    $("recordView").append(node("div","record-line",el("code","",col),el("span","",value),
      button("copy","",()=>copyValue(String(value)),"mini",false,"复制此项")));
  }
  $("copyRecord").onclick=()=>copyValue(JSON.stringify(entry.values,null,2));
}
const recordStates=new WeakMap();
const checkedCounts=new WeakMap();
const tableCount=t=>checkedCounts.get(t)??(t.countUnknown?null:t.rows);
const requestedFiles=new WeakMap();
function previewCandidate(s,r,db){
  if(r?.mode!=="quick"||!r.resultId||s.state!=="ready"||!db.candidate)return;
  if(!requestedFiles.has(r))requestedFiles.set(r,new Set());
  const requested=requestedFiles.get(r);
  if(requested.has(db.path))return;
  queueMicrotask(()=>{
    const a=currentState(s);
    if(requested.has(db.path)||s!==active()||!s.auditOpen||s.state!=="ready"||a.running||a.waiting||
       a.tab!=="db"||a.globalSearch?.trim()||reportOf(a)!==r||dbSources(a,r)[a.dbIndex]?.path!==db.path)return;
    requested.add(db.path);
    a.pendingCandidate=db.path;
    requestScan(s,db.path,true);
  });
}
function recordTable(s,db,t,rows,detail){
  const a=currentState(s);
  const fields=rows.cols?.length?rows.cols:uniq(rows.preview.flatMap(row=>Object.keys(row)));
  const offset=(rows.page||0)*(rows.pageSize||50);
  const entries=rows.preview.map((row,i)=>({position:offset+i+1,values:Object.fromEntries(
    fields.filter(k=>Object.hasOwn(row,k)).map(k=>[k,row[k]]))}));
  const heads=node("tr","",el("th","row-index","序号"),...fields.map(f=>el("th","",f)));
  const body=el("tbody"),scroll=node("div","table-scroll",node("table","",node("thead","",heads),body));
  const pageKey=rows===a.rows?rows:t;
  let state=recordStates.get(pageKey);
  if(!state||state.term!==(a.rowSearch||"")){
    state={term:a.rowSearch||"",selected:new Set(),top:0,left:0};recordStates.set(pageKey,state);
  }
  const info=el("span","muted"),selected=state.selected;
  let visible=[];
  const add=button("plus","加入报告",()=>{
    const picked=selected.size?visible.filter(e=>selected.has(e.position)):visible;
    if(picked.length)appendExcerpt(s,db,t,rows,fields,picked);
  },"secondary add-rows");
  const status=()=>{
    info.textContent=selected.size?"选中 "+num(selected.size)+" 条":num(visible.length)+" / "+num(entries.length)+" 条";
    add.disabled=!visible.length;
    add.title=selected.size?"加入勾选的记录":"加入本页筛选后的全部记录";
    add.lastChild.textContent=selected.size?"加入所选":"加入报告";
  };
  const fill=()=>{
    const term=(a.rowSearch||"").trim().toLowerCase();
    if(state.term!==(a.rowSearch||"")){
      state.term=a.rowSearch||"";state.top=state.left=0;selected.clear();
    }
    body.replaceChildren();
    visible=entries.filter(e=>!term||Object.values(e.values).some(v=>String(v).toLowerCase().includes(term)));
    for(const e of visible){
      const cb=el("input");cb.type="checkbox";cb.setAttribute("aria-label","选择第 "+e.position+" 条");
      cb.checked=selected.has(e.position);
      cb.onchange=()=>{if(cb.checked)selected.add(e.position);else selected.delete(e.position);status();};
      const b=el("button","",num(e.position));b.title="查看整条记录";b.onclick=()=>showRecord(s,t,e,fields);
      const row=node("tr","",node("td","row-index",node("div","row",cb,b)));
      for(const f of fields){
        const v=e.values[f]===null?"NULL":e.values[f]??"—";
        const cell=el("td","",v);
        if(e.values[f]===null){cell.style.fontStyle="italic";cell.style.color="var(--dim)";}
        cell.title="点击查看整条记录";
        cell.onclick=()=>{if(!window.getSelection()?.toString())showRecord(s,t,e,fields);};
        if(v==="已遮蔽"||String(v).endsWith("…（已截断）"))cell.classList.add("limited");
        const hit=workView(db).hit;
        if(hit?.index===a.tableIndex&&hit.position===e.position&&hit.column===f&&rows===a.rows){
          if(String(v).includes(hit.text.replace(/^…|…$/g,""))){
            cell.classList.add("found");
            if(hit.scroll!==false)queueMicrotask(()=>{
              if(cell.isConnected){
                cell.scrollIntoView({block:"center",inline:"center"});hit.scroll=false;
              }
            });
          }else if(hit.scroll!==false){
            hit.scroll=false;toast("记录顺序或内容已变化，请重新搜索核对。");
          }
        }
        row.append(cell);
      }
      body.append(row);
    }
    scroll.scrollTo(state.left,state.top);status();
  };
  const search=filterField("筛选本页记录",a.rowSearch||"",v=>{a.rowSearch=v;fill();});
  detail.append(node("div","row row-tools",search,info,el("span","fill"),add),scroll);
  fill();
  scroll.onscroll=()=>{if(scroll.isConnected){state.left=scroll.scrollLeft;state.top=scroll.scrollTop;}};
  detail.append(desc("点击记录查看各字段。勾选后可加入所选记录，未勾选时加入当前筛选结果。"));
}
function pageControls(s,db,t,rows,mode,busy){
  const a=currentState(s),online=db===a.live,page=rows?.page??0;
  const line=node("div","page-controls",el("strong","",!mode?"数据样本":"业务记录"),el("span","fill"));
  const load=(p,refresh=false)=>fetchPage(s,db,a.tableIndex,p,refresh);
  if(!mode)return line;
  if(rows){
    const max=rows.maxPages||db.maxPages||1000000;
    line.append(button("up","上一页",()=>load(page-1),"secondary",busy||page===0),
      el("span","muted","第 "+(page+1)+" 页"+(!online&&rows.maxPages?" / "+num(max):"")),
      button("down","下一页",()=>load(page+1),"secondary",busy||!rows.more));
    if(page>0||rows.more){
      const jump=el("input","jump-page");
      Object.assign(jump,{type:"number",min:"1",max:String(max),value:String(page+1),disabled:busy});
      jump.setAttribute("aria-label","跳至页码");
      const go=()=>{
        const n=jump.valueAsNumber;
        if(!Number.isSafeInteger(n)||n<1||n>max)return toast("请输入 1 至 "+num(max)+" 之间的页码。");
        load(n-1);
      };
      jump.onkeydown=e=>{if(e.key==="Enter")go();};
      line.append(node("div","row jump",jump,button("arrow","",go,"secondary",busy,"跳转到指定页")));
    }
  }
  const caption=a.waiting||a.fileRequest?"读取中…":a.dbError?"重试":rows?"刷新":"读取记录";
  line.append(button("refresh",caption,()=>load(page,true),rows?"secondary":"primary",busy,
    online?"通过 SSH 读取本页业务字段":"重新读取源文件并核对 SHA-256"));
  if(rows?.cols?.length)addExport(s,db,line,busy||!!a.dbJob);
  return line;
}
function databases(s,content,r){
  const a=currentState(s),dbs=dbSources(a,r);
  if(a.dbIndex>0&&a.dbIndex>=dbs.length)resetTables(a);
  const db=dbs[a.dbIndex],online=db&&db===a.live,offline=s.state!=="ready";
  const selected=db?.tables[a.tableIndex],v=db&&workView(db);
  if(selected&&a.rows?.index===a.tableIndex){
    if(Number.isSafeInteger(a.rows.totalRows))checkedCounts.set(selected,a.rows.totalRows);
    else if(a.rows.cols?.length&&a.rows.page===0){
      if(!a.rows.more)checkedCounts.set(selected,a.rows.preview.length);
      else if(online)checkedCounts.delete(selected);
    }
  }
  if(db&&v.hide&&selected&&tableCount(selected)===0){
    const next=db.tables.findIndex(t=>tableCount(t)!==0&&[t.name,...t.cols].some(x=>x.toLowerCase().includes(a.tableFilter.trim().toLowerCase())));
    changeTable(s,next);
  }
  const table=db?.tables[a.tableIndex],mode=previewMode(s,db,table,r);
  // Only the visible table requests its first page. Mark in flight before rendering
  // controls, so switching tabs, cancellation and errors never trigger retry loops.
  if(mode&&!offline&&!a.rows&&!a.dbError&&!a.previewStopped&&!a.waiting&&!a.fileRequest)
    fetchPage(s,db,a.tableIndex,0,false,false);
  const waiting=!!(a.waiting||a.fileRequest||online&&a.dbJob?.db===db),connecting=a.waiting&&!a.liveRequest;
  const physical=db&&!online&&(["InnoDB","MyISAM"].includes(db.engine)||db.engine.startsWith("PostgreSQL"));
  const login=()=>dbLogin(s,physical?db:null,physical?table?.name:"");
  content.classList.add("db-content");
  const bar=el("div","db-top");
  if(db){
    const menu=choose(dbs.map(x=>(x===a.live?"在线 · ":"")+x.engine+"  /  "+x.name+(x.candidate?"  · 待读取":x.tables.length?"  ("+num(x.tables.length)+")":"  · 未确认表结构")),a.dbIndex,i=>{
      saveDatabaseView(a);cancelFile(s);restoreDatabaseView(a,i);renderAudit(s);
    });
    menu.disabled=!!connecting;menu.setAttribute("aria-label","选择数据源");
    bar.append(menu);
  }else bar.append(el("strong","","数据库查看器"));
  bar.append(el("span","fill"));
  if(waiting)bar.append(node("span","meta",el("i","spinner"),"读取中…"));
  if(a.fileRequest)bar.append(button("x","取消读取",()=>{cancelFile(s);a.previewStopped=true;renderAudit(s);},"secondary"));
  else if(a.live)bar.append(button("x","断开数据库",()=>send("dbClose",{id:s.id}),"secondary"));
  else bar.append(button("data","连接数据库",()=>dbLogin(s,physical?db:null),"primary",waiting||offline));
  content.append(bar);
  if(a.dbError)content.append(el("div","audit-notice",a.dbError));
  if(!db){
    content.append(empty("通过 SSH 查看数据库","可使用数据库账号只读连接 MySQL 或 PostgreSQL，也可在 SFTP 中选择 SQLite、SQL、SQL.GZ 或表空间文件分析。"));
    return;
  }
  if(db.candidate){
    previewCandidate(s,r,db);
    content.append(node("div","overview-box",title(db.name),sourceLine(s,db.path),
      desc(offline?"归档只包含文件名。请在 SSH 会话中读取该文件。":a.pendingCandidate===db.path?
        "正在读取所选文件的表结构，完成后将预览第一张表。":"仅识别到文件名。读取后可以核对表结构和业务记录。"),
      button("inspect","读取文件",()=>scanProject(s,db.path),"primary rescan",a.running||offline)));
    return;
  }
  if(db.tables.length)searchBar(s,content,r,db,mode);
  const side=el("div","table-index"),detail=el("div","table-detail"),list=el("div","db-names");
  const count=el("div","db-count");
  const listTables=()=>{
    const v=a.tableFilter.toLowerCase().trim();
    list.replaceChildren();
    for(const [i,t] of db.tables.entries()){
      if(workView(db).hide&&tableCount(t)===0)continue;
      if(v&&![t.name,...t.cols].some(x=>x.toLowerCase().includes(v)))continue;
      const b=node("button",i===a.tableIndex?"selected":"",adorn("grid"),el("span","",t.name),el("small","",num(tableCount(t))));
      b.disabled=!!connecting;b.title=t.name;
      b.onclick=()=>{
        if(a.tableIndex===i)return;
        workView(db).hit=null;
        changeTable(s,i,{names:list.scrollTop});
        renderAudit(s);
      };
      list.append(b);
    }
    count.textContent=num(list.children.length)+" / "+num(db.tables.length)+" 张表";
    if(!list.children.length)list.append(desc(workView(db).hide&&!v?"没有可显示的表，可取消隐藏空表。":"无匹配项"));
  };
  const showTable=()=>{
    const t=db.tables[a.tableIndex],file=["SQLite","SQL 备份"].includes(db.engine);
    detail.replaceChildren();detail.scrollTop=0;
    let directory;
    if(physical&&db.path?.startsWith("/")&&!/\.ibd$/i.test(db.path)){
      const target=db.path.replace(/\/base\/\d+$/,"");
      const openDir=button("inspect",db.tables.length?"重新分析数据目录":"分析数据目录",()=>scanProject(s,target),"secondary",a.running||offline,
        "读取物理文件进行统计，活跃数据库请优先使用只读连接");
      directory=node("div","db-files",sourceLine(s,db.path,true),openDir);
    }
    if(!t){
      if(directory)detail.append(directory);
      detail.append(desc(db.tables.length?"选择左侧数据表以预览记录。":db.note||"没有可浏览的普通表。"));return;
    }
    const rows=a.rows,hash=rows?.sourceSha256||t.sourceSha256||db.sourceSha256;
    const model=classifySchema(db).find(x=>x.index===a.tableIndex);
    const meta=node("div","meta",adorn("data"),title(t.name),label(online?"在线 · 只读":physical?"物理文件":"文件快照",online?"ok":"blue"),
      tableCount(t)!=null?label(num(tableCount(t))+" 条","amber"):null,model?label(model.kind,"blue"):null);
    if(physical&&!offline&&!a.live)meta.append(el("span","fill"),button("data","只读连接并定位此表",login,"subtle",!!connecting));
    detail.append(meta);
    if(rows?.samplePath||t.path||file)detail.append(sourceLine(s,rows?.samplePath||t.path||db.path));
    const hidden=uniq([...(t.hiddenCols||[]),...(rows?.hiddenCols||[])]),unsupported=uniq([...(t.unavailableCols||[]),...(rows?.unavailableCols||[])]);
    const cols=uniq([...(t.cols||[]),...(rows?.allCols||rows?.cols||[]),...hidden]);
    if(cols.length||hash||model||t.note||hidden.length){
      const info=node("details","db-columns",node("summary","",[
        cols.length?"字段 "+cols.length:"表信息",hidden.length?hidden.length+" 个字段仅列结构":"",hash?"源文件 SHA-256":"",model?"匹配依据":""
      ].filter(Boolean).join("　·　")),
        node("div","tagwrap",...cols.map(x=>el("code",hidden.includes(x)?"limited":"",x))));
      if(hidden.length)info.append(el("div","db-excluded","认证或配置字段仅列结构　"+hidden.join("、")));
      if(unsupported.length)info.append(desc("二进制或特殊类型仅列结构　"+unsupported.join("、")));
      if(model)info.append(node("div","role-hint",desc(model.basis+" · "+model.status+"，实际权限待核对。")));
      if(t.note)info.append(el("div","db-note",t.note));
      if(hash)info.append(sourceLine(s,hash));
      info.open=cols.length<=10&&!rows&&!hash&&!mode;detail.append(info);
    }
    detail.append(pageControls(s,db,t,rows,offline?"":mode,waiting));
    if(rows?.note)detail.append(desc(rows.note));
    if(rows?.limitReached)detail.append(desc("已达到本次分页上限。"));
    if(rows?.preview?.length)recordTable(s,db,t,rows,detail);
    else if(rows)detail.append(desc(rows.page>0?"本页没有记录。":rows.empty||rows.cols?.length?
      db.engine==="SQL 备份"?"此备份中未找到该表的记录。":"本次读取未找到记录。":
      "无法生成记录预览，请核对上方说明。"));
    else if(t.preview?.length){
      detail.append(desc(waiting?"正在读取完整页，先显示分析时的样本。":"以下为分析时的样本。"));
      recordTable(s,db,t,{preview:t.preview,readAt:r?.timestamp,sourceSha256:hash},detail);
    }else if(offline)detail.append(desc(s.archived?"这份归档未包含该表样本。请打开 SSH 连接读取业务记录。":"SSH 已断开，重新连接后可读取业务记录。"));
    else if(a.previewStopped)detail.append(desc("已取消读取，可点击「读取记录」继续。"));
    else if(mode&&waiting)detail.append(desc(mode==="physical"?"正在核对物理表，读取业务记录…":"正在读取第一页业务记录…"));
    else if(tableCount(t)===0)detail.append(desc("本次分析未发现记录。"));
    else if(!a.dbError)detail.append(desc(physical?"当前文件只提供结构或统计。可通过只读连接查看业务记录。":"当前仅列出表结构或统计。"));
    if(directory)detail.append(directory);
    if(db.note)detail.append(desc(db.note));
    if(!online&&(t.path||db.path)&&(db.engine==="InnoDB"||file)){
      detail.append(button("inspect","重新分析文件",()=>scanProject(s,t.path||db.path),"secondary rescan",a.running||offline||waiting));
    }
  };
  side.append(filterField("搜索表或字段",a.tableFilter,v=>{a.tableFilter=v;listTables();}),
    node("div","db-index-tools",count,db.tables.length?emptyButton(s,db,r):null),list);
  content.append(node("div","db-split",side,detail));
  listTables();showTable();
  const scroll=a.dbScroll??={};
  if(scroll.names!=null)list.scrollTop=scroll.names;
  else list.querySelector(".selected")?.scrollIntoView({block:"nearest"});
  detail.scrollTop=scroll.detail||0;
  list.onscroll=()=>{if(list.isConnected&&a.dbScroll)a.dbScroll.names=list.scrollTop;};
  detail.onscroll=()=>{if(detail.isConnected&&a.dbScroll)a.dbScroll.detail=detail.scrollTop;};
}
