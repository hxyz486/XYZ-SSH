// Classify data models from metadata only. A role marker is not evidence of a specific user's permissions.
function schemaWord(name){
  return String(name||"").normalize("NFKC").replace(/([a-z\d])([A-Z])/g,"$1_$2").toLowerCase().replace(/[^\p{L}\d]+/gu,"_").replace(/^_|_$/g,"");
}
function siteAffinity(db,sites){
  const norm=x=>schemaWord(String(x||"").toLowerCase());
  const name=norm(String(db.name||"").replace(/\.(sql(\.gz)?|db3?|sqlite3?)$/i,"").replace(/[_-]\d{8}[_-]\d{6}$/,""));
  const scores=new Map();
  let best=0;
  for(const site of sites){
    if(!site.name)continue;
    const path=db.path||"",root=String(site.root||"").replace(/\/+$/,"");
    const key=norm(site.name),dir=norm(root.split("/").pop());
    const hostStem=String(site.name).replace(/\.[a-z]{2,24}$/i,"");
    const domain=hostStem!==site.name&&name.length>=7&&name===norm(hostStem)
      &&hostStem.includes(".")&&root.split("/").some(x=>norm(x)===key);
    const packaged=key.length>=4&&!/^(?:admin|default|public|server|demo|test|data|localhost|html|site|mysql|database|postgresql)$/.test(key)
      &&root.split("/").some(x=>norm(x)===key)&&path.split("/").some(x=>norm(x)===key);
    const [score,hit]=root.startsWith("/")&&path.startsWith(root+"/")?[4,"文件在站点目录内"]:
      name&&name===key?[3,"库名与站点名对应"]:
      name&&name===dir&&!/^(public|html|www|web|app|dist|data)$/.test(dir)?[2,"库名与网站目录名对应"]:
      domain?[2,"库名对应站点域名前缀，网站目录与域名一致，待核对"]:
      packaged?[1,"站点名与两侧部署路径中的目录名一致，待核对"]:[0,""];
    if(score>best){best=score;scores.clear();}
    if(score&&score===best)scores.set(site.name,hit);
  }
  if(scores.size===1){
    const [[site,why]]=scores;
    return site+" · "+why;
  }
  return scores.size?"存在多个匹配站点，归属待核对":"站点归属待核对";
}
const schemaCache=new WeakMap();
function classifySchema(db){
  if(schemaCache.has(db))return schemaCache.get(db);
  const tables=db.tables||[],candidates=[],joins=new Map();
  const fields=t=>new Set((t.cols||[]).map(schemaWord));
  const match=(names,pattern)=>[...names].filter(x=>pattern.test(x));
  for(const t of tables){
    const key=schemaWord(t.name);
    if(!/(?:^|_)(?:users?|members?|accounts?)_(?:roles?|groups?)$/.test(key))continue;
    const cols=fields(t);
    if(match(cols,/^(?:user|member|account)_?id$/).length&&match(cols,/^(?:role|group)_?id$/).length)
      joins.set(key.replace(/_(?:roles?|groups?)$/,"").replace(/s$/,""),t.name);
  }
  for(const [index,t] of tables.entries()){
    const name=schemaWord(t.name),cols=fields(t);
    if(!name||/(^|_)(?:logs?|events?|history|orders?|roles?|grants?|permission[s]?|sessions?|tokens?|passwords?|credentials?|audit|mapping|maps?|relations?|activity|actions?|backup|archives?|deleted|temp|cache|links?|sync|invites?|messages?|notifications?|preferences?|reports?|settings?|keys?|statistics|stats|transactions?|payments?|profiles?|groups?)($|_)/.test(name))continue;
    const admin=/(^|_)(?:admins?|administrators?|managers?|operators?|staff|后台管理员|管理员)(?:_?(?:users?|members?|accounts?|list|info))?$/.test(name);
    const user=/(^|_)(?:users?|members?|customers?|accounts?|用户|会员)(?:_?(?:list|info|base))?$/.test(name);
    const identity=match(cols,/^(?:username|user_name|account|account_name|login|login_name|loginname|login_id|uname|user_login|member_name|admin_name|adminname|用户名|账号|帐号|登录名)$/);
    const contact=match(cols,/^(?:email|e_mail|mail|user_email|mobile|phone|nickname|real_name|手机号|邮箱|昵称)$/);
    const id=match(cols,/^(?:id|uid|userid|user_id|member_id|admin_id|account_id|customer_id|编号)$/);
    const activity=match(cols,/^(?:(?:last_|current_)?(?:login|sign_in)_(?:time|date|at|ip)|lastlogin|登录时间)$/);
    if((admin||user)&&id.length&&cols.has("name")&&activity.length)identity.push("name");
    const flag=match(cols,/^(?:admin|is_?admin|is_superuser|is_super_admin|is_staff|super_admin|is_manager|管理员|是否管理员)$/);
    const role=match(cols,/^(?:role|role_id|role_name|role_type|user_role|user_type|usertype|group_id|level_id|角色|角色编号)$/);
    const join=joins.get(name.replace(/s$/,""));
    if(!user&&!admin&&!(identity.length&&id.length&&(flag.length||join||role.length&&contact.length)))continue;
    if(cols.size&&!identity.length&&!contact.length&&!(admin&&id.length&&role.length))continue;
    if(cols.size&&!id.length&&!identity.length)continue;
    const primary=!!(identity.length||contact.length&&id.length);
    const priority=(admin?5:user?3:0)+(primary?4:0)+(id.length?1:0)+(flag.length?4:join?3:role.length?1:0)
      +(/^(users?|admins?|members?|accounts?)$/.test(name)?2:0);
    const kind=admin?"管理员表":flag.length?"用户与管理员共用表":join||role.length?"用户表 · 角色关联":"用户表";
    const evidence=[];
    if(admin||user)evidence.push("表名 "+t.name);
    if(primary)evidence.push("身份字段 "+[...identity,...contact].slice(0,3).join("、"));
    if(identity.includes("name"))evidence.push("登录字段 "+activity.join("、"));
    if(flag.length)evidence.push("管理标记 "+flag.join("、"));
    if(role.length)evidence.push("角色字段 "+role.join("、"));
    if(join)evidence.push("同库角色关系表 "+join);
    if(!cols.size)evidence.push("当前仅有表名，深入分析可核对字段");
    candidates.push({index,table:t.name,kind,priority,join,basis:evidence.join(" · "),
      status:primary&&(admin||user||flag.length||join)?"结构匹配":"待核对"});
  }
  candidates.sort((a,b)=>b.priority-a.priority||a.index-b.index);
  schemaCache.set(db,candidates);return candidates;
}
function schemaMatches(a,r,sites=r?.sites||[]){
  return dbSources(a,r).flatMap(db=>{
    if(db.candidate)return [];
    const matches=classifySchema(db);
    if(!matches.length)return [];
    const site=siteAffinity(db,sites);
    return matches.map(match=>({...match,db,site,report:r}));
  }).sort((a,b)=>b.priority-a.priority);
}
function websiteMatches(a,r){
  const base=schemaMatches(a,r);
  if(!a.dbReport||r===a.dbReport)return base;
  const extra=schemaMatches(a,a.dbReport,r?.sites||[]);
  const seen=new Set(extra.map(x=>dbKey(x.db)));
  return [...extra,...base.filter(x=>!seen.has(dbKey(x.db)))].sort((x,y)=>y.priority-x.priority);
}
function focusAccountTable(s,x,index=x.index){
  const a=currentState(s);
  if(a.waiting&&!a.liveRequest)return toast("请等待当前数据库连接完成。");
  if(databaseReport(a)!==x.report){
    saveDatabaseView(a);cancelFile(s);a.dbReport=x.report===baseReport(a)?null:x.report;
    restoreDatabaseView(a,0);
  }
  return focusTable(s,x.db,index);
}
function schemaSummary(a,r){
  return schemaMatches(a,r).map(({db,table,kind,status,basis,site})=>({
    engine:db.engine,database:db.name,path:db.path||"127.0.0.1:"+a.dbPort,table,kind,status,basis,site
  }));
}
function accountDirectory(s,r,content){
  const a=currentState(s),toolbar=el("div","row result-filter"),list=el("div","site-related");
  const refresh=()=>{
    list.replaceChildren();
    for(const b of toolbar.children)b.classList.toggle("active",b.dataset.key===(a.accountFilter||""));
    renderAccountTables(s,r,list,a.search,true);
  };
  for(const [key,name] of [["","全部"],["admin","管理员与共用表"],["role","角色关联"],["user","用户表"]]){
    const b=el("button","",name);b.dataset.key=key;
    b.onclick=()=>{a.accountFilter=key;refresh();};
    toolbar.append(b);
  }
  const search=filterField("筛选账号样本、角色、库表、路径或算法",a.search,v=>{a.search=v;refresh();});
  content.append(node("div","audit-filter",search,el("span","fill")),toolbar,list);refresh();
}
// Old reports can have business samples but no live source. Keep the same narrow
// display projection as the backend, including the original role and state keys.
function archivedAccounts(t){
  const hidden=new Set([...(t.hiddenCols||[]),...(t.unavailableCols||[])]);
  const preview=(t.preview||[]).slice(0,50),rows=[];
  for(const sample of preview){
    if(!sample||typeof sample!=="object")continue;
    const fields=new Map();
    for(const [key,value] of Object.entries(sample)){
      if(hidden.has(key)||!["string","number","boolean"].includes(typeof value))continue;
      const text=String(value).trim();
      if(!text||text==="已遮蔽"||text==="—")continue;
      const short=text.length>120?text.slice(0,120)+"…":text;
      fields.set(schemaWord(key).replaceAll("_",""),{key,value:short});
    }
    const pick=(aliases,plain=false)=>{
      for(const alias of aliases.split(" ")){
        const field=fields.get(alias);
        if(field)return plain&&!alias.endsWith("id")?field.value:field.key+"="+field.value;
      }
      return "";
    };
    const name=pick("username userlogin loginname login account accountname membername adminname uname loginid 用户名 账号 帐号 登录名 name nickname 昵称 email useremail 邮箱 userid uid id",true);
    if(name)rows.push({name,role:pick("rolename userrole role roletype usertype roleid groupid 角色 角色编号"),
      state:pick("state status enabled isenabled active isactive disabled blocked 状态 启用"),
      admin:pick("isadmin admin issuperuser issuperadmin isstaff superadmin ismanager 管理员 是否管理员")});
  }
  return {rows:rows.slice(0,10),scanned:preview.length,more:rows.length>10};
}
function accountSamples(s,results){
  const batches=new Map();
  if(s.state==="ready"&&!s.archived){
    for(const x of results){
      const t=x.db.tables[x.index];
      if(!previewMode(s,x.db,t,x.report)||tableCount(t)===0)continue;
      if(!batches.has(x.db))batches.set(x.db,{report:x.report,indices:[]});
      const batch=batches.get(x.db);
      if(batch.indices.length<6)batch.indices.push(x.index);
    }
    for(const [db,batch] of batches)
      batch.status=getAccountCards(s,db,batch.indices,batch.report);
  }
  return results.map(x=>{
    const batch=batches.get(x.db),t=x.db.tables[x.index];
    const status=batch?.indices.includes(x.index)?batch.status:null;
    const card=status?.cards?.find(c=>c.index===x.index);
    const sample=card||archivedAccounts(t);
    let note="";
    if(sample.rows.length){
      const from=card?"首屏读取":s.archived?"归档样本":"分析样本";
      note=from+" "+num(sample.scanned)+" 条，展示 "+num(sample.rows.length)+" 条"+(sample.more?" · 其余记录可在表中查看":"");
    }else if(card)note=card.scanned?"本次读取 "+num(card.scanned)+" 条，未找到可显示的账号标识。":"本次读取未发现记录。";
    else if(tableCount(t)===0)note="本次统计为 0 条。";
    else if(!status){
      if(s.state!=="ready")note="当前离线样本没有账号标识。连接服务器后可读取业务记录。";
      else if(batch)note="暂未读取此表的账号样本，可筛选表名或查看表。";
      else note="仅有表结构或统计，可深入分析或连接只读数据库复核。";
    }else if(!status.loading&&!status.error)note="未取得账号样本，请查看表的读取说明。";
    const message=status?.error||(status?.loading?"正在读取账号样本…":"");
    return {...x,rows:sample.rows,note:[note,message].filter(Boolean).join("　")};
  });
}
function accountGrid(rows){
  const columns=[["name","账号"],["role","角色"],["admin","管理标记"],["state","状态"]]
    .filter(([key])=>rows.some(x=>x[key]!==""&&x[key]!=null));
  const head=node("tr","",...columns.map(([,caption])=>el("th","",caption)));
  const body=el("tbody");
  for(const row of rows)body.append(node("tr","",...columns.map(([key])=>{
    const value=row[key]===""||row[key]==null?"—":String(row[key]);
    return el("td","",value);
  })));
  return node("div","table-scroll account-sample",node("table","",node("thead","",head),body));
}
function renderAccountTables(s,r,content,query,full=false){
  const a=currentState(s),terms=normalizeSearch(query).trim().split(/\s+/).filter(Boolean);
  const all=websiteMatches(a,r);
  const matches=text=>terms.every(k=>normalizeSearch(text).includes(k));
  const candidates=all.filter(x=>{
    if(full&&a.accountFilter==="admin"&&!x.kind.includes("管理员"))return false;
    if(full&&a.accountFilter==="user"&&!x.kind.includes("用户"))return false;
    if(full&&a.accountFilter==="role"&&!x.join&&!x.basis.includes("角色字段"))return false;
    return true;
  });
  const caption=x=>[x.kind,x.table,x.db.name,x.site,x.basis,x.db.engine,x.db.path,x.status].join(" ");
  // Prefer explicitly matched tables when a database has more than six candidates.
  if(terms.length)candidates.sort((x,y)=>Number(matches(caption(y)))-Number(matches(caption(x))));
  const results=accountSamples(s,candidates).filter(x=>{
    if(matches(caption(x)))return true;
    x.rows=x.rows.filter(row=>matches([caption(x),row.name,row.role,row.admin,row.state].join(" ")));
    if(x.rows.length)x.note="账号样本中匹配 "+num(x.rows.length)+" 条。完整搜索可在数据库页进行。";
    return x.rows.length;
  });
  const evidence=siteEvidence(s,r,matches);
  if(!results.length){
    if(full&&!evidence.length)content.append(all.length?empty("没有匹配的账号表","可切换到全部，或修改筛选关键词。"):
      empty("尚未识别账号表","深入分析网站与数据库目录，或连接只读数据库后，再核对表结构。"));
    content.append(...evidence);
    return;
  }
  const top=node("div","meta",adorn("data"),el("strong","","网站账号与角色"),label(num(results.length)+" 张表","blue"),el("span","fill"));
  for(const section of evidence)
    top.append(button("down",section.dataset.group,()=>section.scrollIntoView({block:"start"}),"subtle"));
  if(!full)top.append(button("right","账号与角色",()=>{a.accountFilter="";gotoTab(s,"accounts");},"subtle"));
  const list=el("div","role-results");
  const box=node("section","overview-box role-panel",top,desc("按表名和字段匹配，每库最多读取 6 张表，每表从首页展示最多 10 个账号。管理标记和角色值按原字段显示，实际权限与网站归属待核对。"),list);
  let limit=full?30:6;
  function draw(){
    list.replaceChildren();
    for(const x of results.slice(0,limit)){
      const action=button("right","查看表",()=>focusAccountTable(s,x),"subtle",false,"查看 "+x.table+" 的结构与业务记录");
      const heading=node("div","meta",label(x.kind,x.status==="待核对"?"amber":"blue"),el("strong","",x.db.name+" / "+x.table),el("span","muted",x.db.engine));
      const body=node("div","fill",heading,desc(x.basis+"　·　"+x.site));
      if(x.rows.length)body.append(accountGrid(x.rows));
      if(x.note)body.append(desc(x.note));
      if(full){
        heading.append(label(x.status,x.status==="待核对"?"amber":"ok"));
        const path=x.db.tables[x.index]?.path||x.db.path;
        if(path)body.append(sourceLine(s,path,path===x.db.path&&/^(InnoDB|MyISAM|PostgreSQL)/.test(x.db.engine)&&!path.endsWith(".ibd")));
        if(x.join){
          const index=x.db.tables.findIndex(t=>t.name===x.join);
          if(index>=0)body.append(button("data","查看关联表 "+x.join,()=>focusAccountTable(s,x,index),"subtle"));
        }
      }
      list.append(node("div","role-entry",body,action));
    }
    if(results.length>limit)list.append(button("down","显示更多",()=>{limit+=12;draw();},"secondary"));
  }
  draw();content.append(box,...evidence);
}
