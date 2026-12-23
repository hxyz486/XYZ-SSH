const markdownText=x=>String(x??"").replace(/[\x00-\x1f]/g," ").replace(/[\\<>\x60_*[\]()#!|~&]/g,v=>"\\"+v);
// Keep the analysis catalog and explicitly selected evidence separate. An excerpt
// owns its page metadata even if a different report or DB is selected later.
const reportLabel=a=>a.excerpts.length?"报告 · "+a.excerpts.length:"报告";
const detailNotice="业务记录按查看时的显示值摘录。认证材料仅保留字段信息。超过 16,384 字符会标注截断，二进制或不支持的类型可能仅显示说明。在线库的行序可能变化。";
function refreshReportLabel(s){
  const b=$("audit").querySelector(".export");
  if(s===active()&&b){b.lastChild.textContent=reportLabel(currentState(s));b.disabled=false;}
}
function appendExcerpt(s,db,t,rows,fields,entries){
  const a=currentState(s),r=reportOf(a),online=db===a.live;
  const note=uniq([db.note,t.note,rows.note]).join(" ");
  const x={
    engine:db.engine,database:db.name,table:t.name,
    source:online?"在线只读查询":rows.samplePath?"物理文件记录":rows.page!=null?"文件快照":"分析样本",
    path:online?"127.0.0.1:"+a.dbPort:rows.samplePath||t.path||db.path,
    sourceSha256:rows.sourceSha256||t.sourceSha256||db.sourceSha256||null,
    capturedAt:rows.capturedAt||(!online?r?.timestamp:null),readAt:rows.readAt||new Date().toISOString(),
    page:rows.page==null?null:rows.page+1,pageSize:rows.pageSize||null,
    fields,hiddenCols:uniq([...(t.hiddenCols||[]),...(rows.hiddenCols||[])]),
    unavailableCols:uniq([...(t.unavailableCols||[]),...(rows.unavailableCols||[])]),note,records:entries
  };
  const str=JSON.stringify(x);
  if(a.excerpts.some(item=>JSON.stringify(item)===str))return toast("这些记录已加入报告。");
  if(str.length+JSON.stringify(a.excerpts).length>8*1024*1024)
    return toast("当前摘录较大，请先导出已有内容，再分批加入。");
  a.excerpts.push(x);
  refreshReportLabel(s);
  toast("已加入 "+num(entries.length)+" 条记录。点右上角「报告」查看并导出。");
}
function reportDialog(s,r){
  const a=currentState(s);
  dialog("导出取证报告",'<form id="exportForm"><div class="note" id="reportScope"></div><label for="reference">案件编号</label><input id="reference" maxlength="100" placeholder="选填"><label for="reportRemark">分析说明</label><textarea id="reportRemark" rows="3" maxlength="4000" placeholder="记录判断、时间口径或待复核事项"></textarea><div class="row report-sub"><strong id="excerptTotal"></strong><span class="fill"></span><label><input type="checkbox" id="withRecords">包含数据库摘录</label></div><div id="excerptList"></div><div class="note" id="selectionNote"></div><div class="row foot"><button type="button" id="cancel">取消</button><button type="submit" class="primary" id="saveReport">选择保存位置</button></div></form>');
  $("reportScope").textContent=s.title+"　·　"+(r?(r.mode==="quick"?"快速分析":"深入分析")+"　"+r.root:"数据库查看器")+"　·　JSON / Markdown";
  const ref=$("reference"),remark=$("reportRemark"),include=$("withRecords"),list=$("excerptList");
  const business=r?.basicInfo?.filter(x=>x.sensitive).length||0;
  const withBusiness=el("input");
  withBusiness.type="checkbox";withBusiness.id="withBusiness";withBusiness.checked=true;
  if(business){
    const line=node("label","",withBusiness,"包含 "+business+" 条含业务原文的基础信息");
    list.before(node("div","auto-check",line));
  }
  ref.value=a.reference||"";remark.value=a.remark||"";
  ref.oninput=()=>a.reference=ref.value;
  remark.oninput=()=>a.remark=remark.value;
  include.checked=!!a.excerpts.length;
  function redraw(){
    const n=a.excerpts.reduce((v,x)=>v+x.records.length,0);
    if(!n)include.checked=false;
    include.disabled=!n;
    $("excerptTotal").textContent="已选 "+a.excerpts.length+" 组 · "+num(n)+" 条";
    list.replaceChildren();
    for(const [i,x] of a.excerpts.entries()){
      const line=node("div","excerpt-entry",node("div","fill",el("strong","",x.database+" / "+x.table),
        el("div","note",x.source+(x.page?" · 第 "+num(x.page)+" 页":"")+" · "+num(x.records.length)+" 条　"+x.readAt)),
        button("x","",()=>{a.excerpts.splice(i,1);redraw();refreshReportLabel(s);},"mini",false,"移除此组记录"));
      const preview=node("details","excerpt-check",node("summary","","核对来源与明细"),
        el("div","note",x.path+(x.sourceSha256?"\nSHA-256  "+x.sourceSha256:"")),
        el("pre","",JSON.stringify(x.records,null,2)));
      list.append(node("div","excerpt",line,preview));
    }
    $("selectionNote").textContent=(business&&withBusiness.checked?"基础信息中的业务原文将写入本机报告。\n":"")+(include.checked?
      "将包含所选记录的业务原文，请妥善保管报告。\n"+detailNotice:
      n?"数据库摘录未勾选，仍保留在本连接中。":"如需附上数据库记录，请先选取记录并点击「加入报告」。");
    $("saveReport").disabled=!r&&!a.live&&!include.checked;
  }
  include.onchange=redraw;
  withBusiness.onchange=redraw;
  $("exportForm").onsubmit=e=>{
    e.preventDefault();
    const payload=reportPayload(s,r,include.checked?a.excerpts:[],ref.value,remark.value,withBusiness.checked);
    closeDialog();
    send("export",{id:s.id,...payload});
  };
  redraw();
}
function reportPayload(s,report,excerpts,reference,remark,withBusiness=true){
  const a=currentState(s),now=new Date().toISOString();
  const r=report||{format:"XYZ-SSH/3",name:s.title,timestamp:now,root:"在线数据库",mode:"database",
                 items:[],sites:[],basicInfo:[],containers:[],warnings:[],databases:[]};
  const catalog=db=>({
    engine:db.engine,name:db.name,path:db.path,sourceSha256:db.sourceSha256,note:db.note,
    tables:db.tables.map(t=>({name:t.name,rows:tableCount(t),cols:t.cols,path:t.path,note:t.note,
      sourceSha256:t.sourceSha256,hiddenCols:t.hiddenCols||[],unavailableCols:t.unavailableCols||[]}))
  });
  const output={
    format:r.format,name:r.name,root:r.root,mode:r.mode,timestamp:r.timestamp,exportedAt:now,reference,remark,
    server:{host:s.profile.host,port:s.profile.port||22,user:s.profile.user,hostFingerprint:s.hostFingerprint,
            hostAlgorithm:s.hostAlgorithm,connectedAt:s.connectedAt},
    readBytes:r.readBytes,folders:r.folders,elapsed:r.elapsed,checked:r.checked,collection:r.collection,
    items:r.items,sites:r.sites||[],warnings:r.warnings,containers:r.containers||[],
    basicInfo:(r.basicInfo||[]).filter(x=>withBusiness||!x.sensitive),
    databases:r.databases.map(catalog),accountTables:schemaSummary(a,r),excerpts,displayNote:detailNotice
  };
  if(r.sshPeer)output.server.peer=r.sshPeer;
  if(a.live)output.databases.unshift({...catalog(a.live),path:"127.0.0.1:"+a.dbPort});
  // Escape text after splitting lines so Markdown formatting cannot be injected by a record.
  const text=markdownText;
  const md=["# XYZ-SSH 取证报告",""];
  if(reference)md.push("编号　"+text(reference),"");
  md.push("服务器　"+text(r.name)+"　"+text(output.server.host)+"　端口 "+text(output.server.port),"",
          "分析范围　"+text(r.root)+"　·　"+text(r.timestamp),"","导出时间　"+text(now),"");
  if(s.hostFingerprint)md.push("SSH 用户　"+text(s.profile.user)+"　·　"+text(s.connectedAt),"",
    "服务器公钥指纹　"+text(s.hostAlgorithm)+"　"+text(s.hostFingerprint),"");
  if(remark)md.push("## 分析说明","",...remark.split(/\r?\n/).map(line=>"> "+text(line)),"");
  if(r.sshPeer)md.push("本次 SSH 对端　"+text(sshAddress(r.sshPeer.host,r.sshPeer.port)),"");
  if(output.basicInfo.length){
    md.push("## 基础信息","","配置和日志反映各自记录的状态。端口配置未验证实际可达性。","");
    for(const group of uniq(output.basicInfo.map(x=>x.group))){
      md.push("### "+text(group),"","| 字段 | 值 | 状态 | 来源路径 | 依据 |","| --- | --- | --- | --- | --- |");
      for(const x of output.basicInfo.filter(x=>x.group===group)){
        md.push("| "+[x.title,x.value,x.status,x.path,x.basis].map(text).join(" | ")+" |");
      }
      md.push("");
    }
  }
  if(output.containers.length){
    md.push("## 容器服务","","用途按镜像和容器名推断。状态及时间来自 Docker 配置快照，映射方向为主机 → 容器。","");
    for(const c of output.containers){
      md.push("### "+text(c.name),"");
      for(const [name,value] of [["镜像",c.image],["推测用途",c.purpose],["快照状态",c.state],["网络",c.network],
        ["编排项目",c.project],["启动记录",c.started],["停止记录",c.finished],["端口映射",c.ports.join("、")],
        ...c.mounts.map(v=>["挂载",v]),["配置来源",c.path],["主机配置",c.hostPath]]){
        if(value)md.push("- "+name+"　"+text(value));
      }
      md.push("");
    }
  }
  if(excerpts.length){
    md.push("## 业务记录摘录","",detailNotice,"");
    for(const [i,x] of excerpts.entries()){
      md.push("### "+(i+1)+". "+[x.engine,x.database,x.table].map(text).join(" / "),"",
        "- "+[x.source,x.path,x.page?"第 "+x.page+" 页":"物理样本",x.records.length+" 条"].map(text).join(" · "),
        "- 读取时间　"+text(x.readAt));
      if(x.capturedAt)md.push("- 快照时间　"+text(x.capturedAt));
      if(x.sourceSha256)md.push("- 源文件 SHA-256　"+text(x.sourceSha256));
      if(x.hiddenCols.length)md.push("- 认证或配置字段仅列结构　"+text(x.hiddenCols.join("、")));
      if(x.unavailableCols.length)md.push("- 暂不支持的列　"+text(x.unavailableCols.join("、")));
      if(x.note)md.push("- "+text(x.note));
      md.push("","| 序号 | "+x.fields.map(text).join(" | ")+" |","| "+"--- | ".repeat(x.fields.length+1));
      for(const entry of x.records){
        const cells=x.fields.map(k=>entry.values[k]===null?"*NULL*":String(entry.values[k]??"—").split(/\r?\n/).map(text).join("<br>"));
        md.push("| "+entry.position+" | "+cells.join(" | ")+" |");
      }
      md.push("");
    }
  }
  if(r.items.length)md.push("## 应用与部署","");
  for(const x of r.items)md.push("- "+[x.kind,x.title,x.value,x.level,x.path,x.basis].map(text).join(" · "));
  if(output.sites.length)md.push("","## 网站配置","");
  for(const x of output.sites)md.push("- "+[x.name,x.server,x.ports?"配置端口 "+x.ports:"",x.status,x.entry||x.root,x.path,x.dependency,x.relation,x.advice,...(x.webUrls||[]).map(url=>"配置入口（未验证） "+url)].filter(Boolean).map(text).join(" · "));
  if(output.accountTables.length){
    md.push("","## 网站账号表匹配","","仅根据表结构推断，实际权限与网站归属需另行核实。","");
    for(const x of output.accountTables)md.push("- "+[x.engine,x.database,x.table,x.kind,x.status,x.basis,x.site,x.path].map(text).join(" · "));
  }
  if(output.databases.length)md.push("","## 数据库结构与统计","");
  for(const d of output.databases){
    md.push("### "+text(d.engine+" "+d.name),"",text(d.path),"",text(d.note),"");
    if(d.sourceSha256)md.push("源文件 SHA-256　"+text(d.sourceSha256),"");
    for(const t of d.tables){
      md.push("- "+[t.name,num(t.rows),t.cols.join("、"),t.note,t.path].filter(Boolean).map(text).join(" · "));
      if(t.hiddenCols.length)md.push("  - 认证或配置字段仅列结构　"+text(t.hiddenCols.join("、")));
      if(t.unavailableCols.length)md.push("  - 暂不支持的列　"+text(t.unavailableCols.join("、")));
      if(t.sourceSha256&&t.sourceSha256!==d.sourceSha256)md.push("  - 源文件 SHA-256　"+text(t.sourceSha256));
    }
    md.push("");
  }
  if(r.collection){
    const c=r.collection;
    md.push("","## 采集记录","","读取 "+num(r.readBytes)+" / "+num(c.readLimit)+" 字节　·　目录 "+num(r.folders)+" / "+num(c.folderLimit)+"　·　受限 "+num(c.errors)+" 项","",
      "| 阶段 | 读取字节 | 目录数 | 用时（秒） | 受限项 | 提示 |","| --- | ---: | ---: | ---: | ---: | ---: |");
    for(const x of c.stages)md.push("| "+[x.name,num(x.readBytes),x.folders,x.elapsed,x.errors,x.warnings].map(text).join(" | ")+" |");
    md.push("");
  }
  if(r.warnings.length)md.push("## 读取提示","",...r.warnings.map(v=>"- "+text(v)));
  return {report:output,markdown:md.join("\n")};
}
