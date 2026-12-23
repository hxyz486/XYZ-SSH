// Curated local administration commands from HXY_tool/toolbox/ssh-forensics/常用指令大全.md.
// They are editable copies. Never evaluate the source notebook or run a snippet on selection.
const commandLibrary = {
  "系统信息": [
    ["系统发行版","cat /etc/os-release"],["系统版本详情","lsb_release -a"],
    ["登录提示与版本","cat /etc/issue"],["Debian / Ubuntu 版本","cat /etc/lsb-release"],
    ["CentOS 版本","cat /etc/centos-release"],["Fedora 版本","cat /etc/fedora-release"],
    ["系统版本文件","cat /etc/system-release"],["内核完整信息","uname -a"],
    ["内核版本","uname -r"],["处理器架构","uname -m"],["当前主机名","hostname"],
    ["主机名配置","cat /etc/hostname"],["系统运行时间与负载","uptime"],
    ["系统重启记录","last reboot"],["语言环境","locale"],["语言配置","cat /etc/locale.conf"]
  ],
  "时间同步": [
    ["系统时间","date"],["系统时区","cat /etc/timezone"],["时间与时区","timedatectl"],
    ["时间同步状态","timedatectl status"],["时间同步详情","timedatectl timesync-status"],
    ["Chrony 跟踪状态","chronyc tracking"],["Chrony 时间源","chronyc sources -v"],
    ["NTP 对等体","ntpq -p"]
  ],
  "PVE 集群": [
    ["集群主机的时间服务器地址","cat /etc/chrony/chrony.conf"],
    ["集群根证书指纹 SHA-256","openssl x509 -in /etc/pve/pve-root-ca.pem -noout -fingerprint -sha256"],
    ["Proxmox VE 版本","pveversion"],["集群状态","pvecm status"],["节点清单","pvecm nodes"],
    ["查看虚拟机","qm list"],["查看 LXC 容器","pct list"],["存储使用情况","pvesm status"]
  ],
  "文件系统与磁盘": [
    ["磁盘容量和文件系统类型","df -Th"],["块设备与文件系统","lsblk -f"],
    ["磁盘空间","df -h"],["inode 使用情况","df -i"],["当前目录大小","du -sh ."],
    ["RAID 阵列状态","cat /proc/mdstat"],["RAID 阵列详情","mdadm --detail /dev/md0"]
  ],
  "ZFS 存储池": [
    ["存储池列表","zpool list"],["存储池空间（字节）","zpool list -p"],
    ["存储池状态","zpool status"],["ZFS 文件系统","zfs list"]
  ],
  "Docker 容器": [
    ["客户端与服务端版本","docker version"],["容器引擎信息","docker info"],
    ["本机镜像","docker images"],["运行中的容器","docker ps"],
    ["所有容器（含停止）","docker ps -a"],["容器网络","docker network ls"]
  ],
  "进程与服务": [
    ["系统服务列表","systemctl list-units --type=service"],["SSH 服务状态","systemctl status sshd"],
    ["rsyslog 日志服务","systemctl status rsyslog --no-pager"],
    ["审计服务","systemctl status auditd --no-pager"],["防火墙服务","systemctl status firewalld ufw --no-pager"],
    ["FTP 服务","systemctl status pure-ftpd"],["MySQL 服务","systemctl status mysqld"]
  ],
  "网站与 PHP": [
    ["Nginx 服务状态","systemctl status nginx --no-pager"],["宝塔面板服务状态","systemctl status bt --no-pager"],
    ["默认 PHP 版本","php -v"],["PHP 扩展模块","php -m"],["PHP 配置文件位置","php --ini"],
    ["PHP 服务列表","systemctl list-units --type=service | grep -i php"],
    ["PHP-FPM 7.4","systemctl status php-fpm-74"],["PHP-FPM 8.1","systemctl status php-fpm-81"]
  ]
};
function prepareShortcuts(){
  const all=(config.snippets||[]).map(x=>typeof x==="string"?{command:x}:x)
    .filter(x=>x?.command?.trim()).map(x=>({command:x.command,title:x.title||x.command.split("\n")[0],category:x.category||"自定义"}));
  if(!config.shortcutVersion){
    const exists=new Set(all.map(x=>x.command.trim()));
    for (const [category,rows] of Object.entries(commandLibrary)){
      for(const [title,command] of rows)if(!exists.has(command))all.push({category,title,command});
    }
    config.shortcutVersion=1;
  }
  config.snippets=all;
}
function refreshComposer(s=active()){
  if(!s)return;
  const input=$("lineInput"),ready=s.state==="ready"&&!s.archived;
  input.disabled=!ready;
  input.placeholder=!ready?(s.state==="exit"?"已断开，请重新连接":"正在建立连接…"):"输入命令，按 Enter 发送";
  $("sendLine").disabled=!ready||!input.value.trim();
  $("saveLine").disabled=!input.value.trim();
  input.style.height="auto";
  input.style.height=Math.min(106,Math.max(22,input.scrollHeight))+"px";
}
$("lineInput").oninput=()=>refreshComposer();
$("lineInput").onkeydown=e=>{
  if(e.isComposing)return;
  if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();sendDraft();}
  if(e.key==="Escape")active()?.term?.focus();
};
function sendDraft(){
  const s=active(),input=$("lineInput"),value=input.value.replace(/[\r\n]+$/,"");
  if(!inTerminal(s)||s.state!=="ready"||!value.trim())return;
  if(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(value))return toast("请先移除指令中的控制字符。");
  const run=()=>{
    if(s!==active()||s.state!=="ready")return;
    send("input",{id:s.id,data:value.replace(/\r?\n/g,"\r")+"\r"});
    input.value=s.draft="";
    refreshComposer();s.term.focus();
  };
  if(/[\r\n]/.test(value))ask("发送多行命令","将发送至 "+s.tab.title+"。请确认每一行都可以执行。\n\n"+value,"发送",run);
  else run();
}
function snippets(query="",category=""){
  const target=active();
  dialog("快捷指令",'<div class="row cmd-tools"><div class="row cmd-filter"><i></i><input id="snippet" type="search" placeholder="搜索标题、命令或分类" aria-label="搜索快捷指令" spellcheck="false"></div><select id="category" aria-label="按分类筛选"></select><button id="saveCmd" class="primary">添加</button></div><div class="row cmd-notes"><span id="matchCount"></span><span class="fill"></span><span id="cmdTip"></span></div><div id="commands"></div>');
  $("saveCmd").prepend(adorn("plus"));
  $("snippet").previousElementSibling.innerHTML=icon("search");
  $("snippet").value=query;
  const select=$("category"), list=$("commands");
  select.add(new Option("全部分类",""));
  for(const c of new Set(config.snippets.map(x=>x.category)))select.add(new Option(c,c));
  select.value=category;
  const ready=target?.state==="ready";
  $("cmdTip").textContent=ready?"填入 "+target.title+" 后可修改再发送":"打开终端后可填入命令";
  function draw(){
    const q=$("snippet").value.trim().toLowerCase().split(/\s+/);
    const rows=config.snippets.filter(x=>{
      const text=[x.title,x.category,x.command].join(" ").toLowerCase();
      return (!select.value||select.value===x.category)&&q.every(word=>text.includes(word));
    });
    list.replaceChildren();
    $("matchCount").textContent=rows.length+" / "+config.snippets.length+" 条";
    if(!rows.length)list.append(el("div","empty","未找到指令，可更换关键词或添加新指令。"));
    for(const item of rows){
      const insert=()=>{
        if(!ready||active()!==target||target.state!=="ready")return;
        const fill=()=>{
          if(target!==active()||target.state!=="ready")return;
          if(target.auditOpen||target.files)switchAudit(target,false);
          $("lineInput").value=item.command;
          refreshComposer();$("lineInput").focus();
        };
        const old=$("lineInput").value;
        closeDialog();
        if(old.trim()&&old!==item.command)ask("替换输入内容","当前会话中有尚未发送的文字，是否换成所选指令？","替换",fill);
        else fill();
      };
      const row=node("div","shortcut-row",node("div","cmd-content",node("div","row",el("b","",item.title),el("small","",item.category)),el("code","",item.command)));
      const edit=()=>snippetEditor(item,item.command,select.value,$("snippet").value);
      row.append(button("copy","",()=>{send("copy",{data:item.command});$("cmdTip").textContent="已复制 · "+item.title;},"",false,"复制命令"),
        button("edit","",edit,"",false,"编辑指令"),button("trash","",()=>{
          const q=$("snippet").value,c=select.value;
          ask("删除快捷指令","确定移除「"+item.title+"」？","删除",()=>{
            config.snippets=config.snippets.filter(x=>x!==item);save();snippets(q,c);
          },{danger:true,cancel:()=>snippets(q,c)});
        },"",false,"删除指令"),button("arrow","填入",insert,"cmd-insert",!ready,"填入当前终端的命令栏"));
      row.firstChild.ondblclick=ready?insert:edit;
      list.append(row);
    }
  }
  $("snippet").oninput=draw;select.onchange=draw;
  $("saveCmd").onclick=()=>snippetEditor(null,"",select.value,$("snippet").value);
  draw();$("snippet").focus();
}
function snippetEditor(item,raw="",category="",query=""){
  const fromLine=!item&&!!raw;
  const back=()=>{if(!fromLine)snippets(query,category);};
  const cats=uniq(["自定义",...config.snippets.map(x=>x.category)]);
  dialog(item?"编辑指令":"添加指令",'<form id="editor"><div class="pair"><div class="fill"><label for="cmdTitle">标题</label><input id="cmdTitle" maxlength="120" placeholder="默认使用命令首行"></div><div class="fill"><label for="cmdCat">分类</label><input id="cmdCat" list="cmdCats" maxlength="64" placeholder="选择或输入新分类"><datalist id="cmdCats"></datalist></div></div><label for="cmdValue">指令内容</label><textarea id="cmdValue" rows="5" required spellcheck="false" maxlength="16384"></textarea><p class="note">指令以明文保存在本机，请勿在此保存登录凭据。</p><div class="row foot"><button id="cancel" type="button">取消</button><button class="primary" id="saveSnippet">保存指令</button></div></form>',back);
  for(const c of cats)$("cmdCats").append(new Option(c,c));
  $("cmdCat").value=item?.category||category||"自定义";
  $("cmdTitle").value=item?.title||"";
  $("cmdValue").value=raw;
  $("cmdValue").oninput=()=>$("cmdValue").setCustomValidity("");
  $("editor").onsubmit=e=>{
    e.preventDefault();
    const command=$("cmdValue").value.trim(),title=$("cmdTitle").value.trim()||command.split("\n")[0].slice(0,120);
    const entry={title,category:$("cmdCat").value.trim()||"自定义",command};
    if(!command){
      $("cmdValue").setCustomValidity("请输入命令");$("cmdValue").reportValidity();return;
    }
    if(item)Object.assign(item,entry);else config.snippets.unshift(entry);
    save();closeDialog();
    if(fromLine)toast("已保存到「"+entry.category+"」");
    else snippets("",entry.category);
  };
  $("cmdTitle").focus();
}
