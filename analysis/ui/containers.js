// No Docker socket access. Display metadata from the bounded SFTP snapshot.
const containerModes=["服务总览","数据挂载","网络与编排","时间线"];
function containerView(s,content,r){
  const a=currentState(s),containers=r.containers||[];
  const raw=r.items.filter(x=>x.kind==="容器");
  const count=el("span","muted"),list=el("div","audit-list container-list");
  const summary=node("div","snapshot-summary",adorn("stack"),el("strong","","Docker 配置快照"),
    label(containers.length+" / "+raw.length+" 份已解析","blue"),
    el("span","muted",containers.reduce((n,x)=>n+x.ports.length,0)+" 条端口映射　·　"+containers.reduce((n,x)=>n+x.mounts.length,0)+" 个挂载"));
  if(!raw.length&&!containers.length){
    content.append(empty("未读取到容器配置","整机分析会读取可见的 Docker 配置目录，读取结果受当前 SSH 用户权限限制。"));
    return;
  }
  const modes=containerModes;
  let view=a.containerMode||0;
  const tabs=el("div","snapshot-tabs");
  const known=new Set(containers.map(c=>c.path));
  function line(key,value){
    return node("div","container-line",el("span","muted",key),el("span","",value));
  }
  function header(c){
    return node("div","box-head",node("div","meta",adorn("server"),el("strong","",c.name),
      el("span","muted",c.image||"镜像未确认")),label(c.state,c.state.startsWith("运行中")?"ok":""));
  }
  function source(c){
    const src=node("details","container-src",node("summary","","查看配置来源"),sourceLine(s,c.path));
    if(c.hostPath)src.append(sourceLine(s,c.hostPath));
    else src.append(desc("未读到有效的 hostconfig.json，网络、端口和挂载信息可能不完整。"));
    return src;
  }
  function service(c){
    const card=node("div","overview-box container-card",header(c),
      line("推测用途",c.purpose),line("端口映射",c.ports.join("　")||"未见固定映射"));
    if(c.network||c.project)card.append(line("网络 / 项目",[c.network,c.project].filter(Boolean).join(" · ")));
    if(c.started)card.append(line("启动记录",c.started));
    if(c.finished)card.append(line("停止记录",c.finished));
    if(c.mounts.length){
      const d=node("details","mount-list",node("summary","","数据挂载 · "+c.mounts.length+" 项"));
      for(const v of c.mounts)d.append(mount(v));
      d.open=!!a.search&&c.mounts.some(x=>x.toLowerCase().includes(a.search.toLowerCase()));
      card.append(d);
    }
    card.append(source(c));return card;
  }
  function mount(value){
    return node("div","mount-value",el("code","",value),button("copy","",()=>copyValue(value),"mini",false,"复制挂载信息"));
  }
  function draw(){
    const term=a.search.trim().toLowerCase();
    const matches=containers.filter(x=>matchesAudit(x,term));
    list.replaceChildren();
    for(const [i,b] of Array.from(tabs.children).entries())b.setAttribute("aria-pressed",String(view===i));
    let total=0;
    if(view===0){
      for(const c of matches)list.append(service(c));
      for(const x of raw)if(!known.has(x.path)&&matchesAudit(x,term))list.append(finding(s,x));
      total=list.childElementCount;
    }else if(view===1){
      for(const c of matches){
        if(!c.mounts.length)continue;
        list.append(node("div","overview-box container-card",header(c),...c.mounts.map(mount),source(c)));
        total+=c.mounts.length;
      }
    }else if(view===2){
      const networks=uniq(matches.map(c=>c.network||"未记录网络"));
      for(const n of networks){
        const card=node("div","overview-box container-card",node("div","meta",adorn("globe"),el("strong","",n)));
        for(const c of matches.filter(c=>(c.network||"未记录网络")===n)){
          card.append(line(c.name,[c.project?"项目 "+c.project:"",c.ports.join("　")||"未见固定映射"].filter(Boolean).join(" · ")));
          total++;
        }
        list.append(card);
      }
    }else{
      const events=matches.flatMap(c=>[[c.started,"启动",c],[c.finished,"停止",c]]).filter(x=>x[0]).sort((a,b)=>b[0].localeCompare(a[0]));
      total=events.length;
      if(total){
        const timeline=el("div","overview-box timeline");
        for(const [when,kind,c] of events){
          const event=node("details","",node("summary","",el("time","",when),label(kind,kind==="启动"?"ok":""),el("strong","",c.name)),sourceLine(s,c.path));
          timeline.append(event);
        }
        list.append(timeline);
      }
    }
    count.textContent=total+" 条";
    if(!total)list.append(empty(term?"没有匹配的记录":"未读到这类记录",term?"换一个容器名、路径、镜像或端口试试。":"可在服务总览中查看已读取的配置。"));
  }
  for(const [i,name] of modes.entries()){
    const b=el("button","chip",name);
    b.onclick=()=>{a.containerMode=view=i;draw();};
    tabs.append(b);
  }
  const search=filterField("筛选容器、镜像、端口或挂载",a.search,v=>{a.search=v;draw();});
  content.append(summary,desc("用途按镜像和名称推断。状态与最近一次启停时间来自配置快照，无法据此确认当前在线状态。映射方向为主机 → 容器。"),
    node("div","audit-filter snapshot-bar",tabs,el("span","fill"),search,count),list);
  draw();
}
