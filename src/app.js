("use strict");
const $ = (id) => document.getElementById(id);
const paths = {
  inspect: "M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3m-1-9 3 3 6-7m1 9 4 4",
  data: "M4 6v12c0 4 16 4 16 0V6M4 6c0-5 16-5 16 0S4 11 4 6m0 6c0 4 16 4 16 0",
  stack: "m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  globe: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M3 12h18M12 3c6 5 6 13 0 18-6-5-6-13 0-18",
  book: "M12 6q-4-3-10-2v15q6-1 10 2 4-3 10-2V4q-6-1-10 2v15",
  lock: "M7 10V7a5 5 0 1 1 10 0v3M4 10h16v11H4zM12 14v3",
  pin: "M8 3h8l-1 7 4 4H5l4-4-1-7M12 14v7",
  list: "M3 5h1m4 0h13M3 12h1m4 0h13M3 19h1m4 0h13",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  info: "M3 4h18v16H3zM15 4v16",

  desktop: "M4 3h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V5q0-2 2-2ZM12 17v4m-5 0h10",
  plus: "M12 5v14M5 12h14",
  x: "M6 6l12 12M18 6L6 18",
  search: "M20 20l-4.8-4.8M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0",
  term: "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2M6 9l3 3-3 3m6 0h5",
  cmd: "M5 5l6 7-6 7m8 0h7",
  panel: "M3 4h18v16H3zM9 4v16",
  home: "M2 11l10-8 10 8M5 9v12h5v-7h4v7h5V9",
  folder: "M2 18V6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z",
  file: "M5 3h9l5 5v13H5zM14 3v6h5",
  newFolder:
    "M2 18V6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2ZM12 10v7M8.5 13.5h7",
  down: "M6 9l6 6 6-6",
  up: "M6 15l6-6 6 6",
  parent: "M12 20V4m-7 7 7-7 7 7",
  back: "M20 12H4m7 7-7-7 7-7",
  eye: "M2 12q10-16 20 0-10 16-20 0zm7 0a3 3 0 1 0 6 0 3 3 0 0 0-6 0",
  more: "M5 11a1 1 0 1 1 0 2 1 1 0 0 1 0-2m7 0a1 1 0 1 1 0 2 1 1 0 0 1 0-2m7 0a1 1 0 1 1 0 2 1 1 0 0 1 0-2",
  right: "M9 6l6 6-6 6",
  arrow: "M4 12h16m-7-7 7 7-7 7",
  settings:
    "M4 6h4m4 0h8M4 12h10m4 0h2M4 18h3m4 0h9M12 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m6 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m-7 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  code: "M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
  server: "M3 4h18v6H3zM3 14h18v6H3zM7 7h1m-1 10h1",
  history: "M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5m4-1v5l3 2",
  enter: "M20 5v10H4m6-6-6 6 6 6",
  checklist: "M9 5h12M9 12h12M9 19h12M2 5l1.5 1.5L6 3m-4 9 1.5 1.5L6 10m-4 9 1.5 1.5L6 17",
  check: "m4 12 5 5L20 6",
  open: "M14 3h7v7M21 3l-10 10m-1-8H4v15h15v-6",
  download: "M12 3v12m-5-5 5 5 5-5M3 20h18",
  upload: "M12 16V4m-5 5 5-5 5 5M3 15v5h18v-5",
  edit: "M4 16L17 3l4 4L8 20H4zM14 6l4 4M13 20h8",
  trash: "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
  copy: "M9 9h11v12H9zM5 16H3V3h12v2",
  paste: "M8 5H4v16h16V5h-4M8 3h8v4H8zM8 12h8m-8 4h6",
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  refresh: "M20 10a8 8 0 1 0 0 5M20 4v6h-6",
  clear: "M3 17L15 5l6 6-10 10H7zM8 12l6 6m-4 3h11",
};
function icon(name, size = 16) {
  return (
    '<svg aria-hidden="true" width="' +
    size +
    '" height="' +
    size +
    '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="' +
    paths[name] +
    '"/></svg>'
  );
}
document
  .querySelectorAll("[data-i]")
  .forEach((e) => e.insertAdjacentHTML("afterbegin", icon(e.dataset.i)));
function el(tag, cls, text) {
  const e = document.createElement(tag);
  e.className = cls || "";
  if (text != null) e.textContent = text;
  return e;
}
function btn(i, title, fn, txt = "") {
  const b = el("button", "", txt);
  b.insertAdjacentHTML("afterbegin", icon(i));
  b.title = title;
  b.onclick = (e) => {
    e.stopPropagation();
    fn();
  };
  return b;
}
function send(op, data = {}) {
  window.ipc.postMessage(JSON.stringify({ op, ...data }));
}
let config = { profiles: [], font: 15, theme: "night", snippets: [] },
  seq = 0,
  current = 0,
  timer, toastOwner;
const sessions = new Map(),
  active = () => sessions.get(current);
function clearToast(owner) {
  if (owner !== undefined && owner !== toastOwner) return;
  clearTimeout(timer);
  toastOwner = undefined;
  $("toast").hidden = true;
  $("toast").textContent = "";
}
function toast(msg, owner) {
  if (!msg) return;
  clearTimeout(timer);
  toastOwner = owner;
  $("toast").textContent = msg;
  $("toast").hidden = false;
  timer = setTimeout(clearToast, 4300);
}
function save() {
  send("save", { config });
  renderHosts();
}
const modal = $("modal"),
  prompts = [];
let dismiss;
function closeDialog(cancel = false) {
  const callback = dismiss;
  dismiss = null;
  modal.close();
  modal.replaceChildren();
  if (cancel) callback?.();
  setTimeout(() => {
    if (!modal.open && prompts.length) prompts.shift()();
    else if (!modal.open && inTerminal(active()) && document.activeElement !== $("lineInput"))
      active()?.term?.focus();
  }, 0);
}
function dialog(title, markup, onCancel) {
  if (modal.open) closeDialog(true);
  dismiss = onCancel;
  modal.innerHTML = '<div class="modalhead"><h2></h2></div>' + markup;
  modal.querySelector("h2").textContent = title;
  modal.firstChild.append(btn("x", "关闭", () => closeDialog(true)));
  modal.showModal();
  if ($("cancel")) $("cancel").onclick = () => closeDialog(true);
}
function ask(
  title,
  msg,
  label,
  fn,
  { danger = false, initial = null, cancel = null } = {},
) {
  dialog(
    title,
    '<p id="question"></p>' +
      (initial != null ? '<input id="answer" spellcheck="false">' : "") +
      '<div class="row foot"><button id="cancel">取消</button><button id="yes"></button></div>',
    cancel,
  );
  $("question").textContent = msg;
  $("yes").textContent = label;
  $("yes").className = danger ? "danger" : "primary";
  $("yes").onclick = () => {
    const v = $("answer")?.value;
    if (initial != null && !v.trim()) return;
    closeDialog();
    fn(v);
  };
  if (initial != null) {
    $("answer").value = initial;
    $("answer").select();
    $("answer").onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) $("yes").click();
    };
  }
}
modal.oncancel = (e) => {
  e.preventDefault();
  closeDialog(true);
};
function desktop(p = null) {
  const index = config.profiles.indexOf(p);
  dialog(
    p ? "编辑远程桌面" : "新建远程桌面",
    '<form id="rdp"><div class="pair"><div class="fill"><label>连接名称</label><input id="label" placeholder="默认使用主机地址"></div><div class="fill"><label>分组</label><input id="group" placeholder="未分组"></div></div>' +
      '<div class="pair"><div class="fill"><label>主机地址</label><input id="host" required spellcheck="false"></div><div style="width:94px"><label>端口</label><input id="port" type="number" min="1" max="65535" required></div></div>' +
      '<div class="note">将通过 Windows 远程桌面在独立窗口打开。请在系统窗口中登录。</div>' +
      '<div class="row foot"><button type="button" id="remove" class="red">删除</button><span class="fill"></span><button type="button" id="only" class="secondary">仅保存</button><button class="primary">保存并连接</button></div></form>',
  );
  $("label").value = p?.name || "";
  $("group").value = p?.group || "";
  $("host").value = p?.host || "";
  $("port").value = p?.port || 3389;
  $("remove").hidden = index < 0;
  $("remove").onclick = () =>
    ask(
      "删除连接",
      "移除「" + p.name + "」？",
      "删除",
      () => {
        config.profiles.splice(index, 1);
        save();
      },
      { danger: true },
    );
  function commit(open) {
    if (!$("rdp").reportValidity()) return;
    const host = $("host")
        .value.trim()
        .replace(/^\[(.+)\]$/, "$1"),
      port = Number($("port").value);
    if (!host || /[\s/\\]/.test(host)) {
      $("host").focus();
      return;
    }
    const item = {
      host,
      port,
      name: $("label").value.trim() || host,
      group: $("group").value.trim(),
      user: "",
      key: "",
      rdp: true,
    };
    selected = item;
    if (index < 0) config.profiles.push(item);
    else config.profiles[index] = item;
    save();
    closeDialog();
    if (open) send("desktop", { host, port });
  }
  $("only").onclick = () => commit(false);
  $("rdp").onsubmit = (e) => {
    e.preventDefault();
    commit(true);
  };
  $("host").focus();
}
const newProfileId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
function edit(profile = null, connecting = false, replaced = null, batch = null) {
  if (profile?.rdp) {
    if (connecting) send("desktop", { host: profile.host, port: profile.port });
    else desktop(profile);
    return;
  }
  const index = config.profiles.indexOf(profile);
  if(connecting && index>=0 && profile.hasPassword && profile.rememberPassword &&
     !profile.key && (!replaced || replaced.connectedAt || !replaced.usedSaved)){
    if(replaced){
      if(replaced.audit?.excerpts.length || hasFileDraft(replaced))toast("原标签保留了未保存的内容。");
      else remove(replaced);
    }
    start("ssh",profile,"",batch);
    return;
  }
  const p = profile || {
    name: "",
    host: "",
    port: 22,
    user: "root",
    key: "",
    group: "",
    deepAnalyze: true,
  };
  dialog(
    connecting ? "连接到 " + p.name : profile ? "编辑连接" : "新建 SSH 连接",
    '<form id="profile" autocomplete="off"><div class="pair"><div class="fill"><label>连接名称</label><input id="label" placeholder="默认使用主机地址"></div><div class="fill"><label>分组</label><input id="group" list="groups" placeholder="未分组"><datalist id="groups"></datalist></div></div>' +
      '<div class="pair"><div class="fill"><label>主机地址</label><input id="host" spellcheck="false" placeholder="IP 或域名" required></div><div style="width:90px"><label>端口</label><input id="port" type="number" min="1" max="65535" required></div></div>' +
      '<div class="pair"><div class="fill"><label>用户名</label><input id="user" required></div><div class="fill"><label>认证方式</label><select id="method"><option value="pass">密码</option><option value="key">私钥</option></select></div></div>' +
      '<div id="keyfield"><label>私钥文件</label><div class="row"><input id="key" spellcheck="false"><button type="button" id="browse" class="secondary">浏览</button></div></div>' +
      '<label id="pwlabel" for="pw"></label><input id="pw" type="password" autocomplete="new-password">' +
      '<div id="passwordOptions" class="auto-check"><label><input id="rememberPassword" type="checkbox">记住密码</label><span class="fill" id="passwordNote"></span><button id="forgetPassword" type="button" class="red" hidden>忘记密码</button></div>' +
      '<div class="row foot"><button type="button" id="remove" class="red">删除</button><span class="fill"></span><button type="button" id="only" class="secondary">仅保存</button><button class="primary" id="go" type="submit">保存并连接</button></div></form>',
  );
  for (const k of ["group", "host", "port", "user", "key"])
    $(k).value = p[k] || "";
  $("label").value = p.name;
  for (const g of new Set(config.profiles.map((x) => x.group).filter(Boolean)))
    $("groups").append(new Option(g, g));
  $("remove").hidden = index < 0;
  $("remove").onclick = () =>
    ask(
      "删除连接",
      "从本机移除「" + p.name + "」和它保存的密码？",
      "删除",
      () => {
        config.profiles.splice(index, 1);
        save();
      },
      { danger: true },
    );
  $("pw").nextElementSibling.insertAdjacentHTML("afterend",'<div class="auto-check"><label><input id="autoAnalyze" type="checkbox">连接后自动分析</label><select id="autoDepth" aria-label="自动分析方式"><option value="quick">快速 · 只读</option><option value="deep">深入 · 只读</option></select></div><input id="autoPath" spellcheck="false" aria-label="指定项目路径" placeholder="默认检查常用部署目录，或指定 /项目路径" maxlength="1024">');
  $("autoAnalyze").checked = p.autoAnalyze !== false;
  $("autoDepth").value = p.deepAnalyze ? "deep" : "quick";
  $("autoDepth").title = "通过 SFTP 读取。深入分析会检查源码、归档和可识别的数据库文件，最多读取 192 MiB。";
  $("autoPath").value = p.analysisRoot || "";
  $("autoAnalyze").onchange=()=>{
    $("autoDepth").disabled=$("autoPath").disabled=!$("autoAnalyze").checked;
    $("autoPath").hidden=!$("autoAnalyze").checked;
  };
  $("autoAnalyze").onchange();
  if(batch){
    const step=node("div","",el("b","","多机连接 "+(batch.total-batch.remaining.length)+" / "+batch.total),
      el("span","","每台单独登录，关闭窗口结束队列"));
    step.id="batchStep";
    $("profile").prepend(step);
    $("remove").hidden=true;
    $("only").textContent="跳过此台";
    $("go").textContent="保存并连接";
  }
  $("autoPath").oninput=()=>$("autoPath").setCustomValidity("");
  const typedHost=()=>$("host").value.trim().replace(/^\[(.+)\]$/, "$1");
  const sameTarget=()=>index>=0&&p.hasPassword&&!p.key&&$("method").value==="pass"&&
    p.host===typedHost()&&Number(p.port)===Number($("port").value)&&p.user===$("user").value.trim();
  const canReuse=()=>!!sameTarget()&&$("rememberPassword").checked;
  const passwordOptions=()=>{
    const key=$("method").value==="key",saved=canReuse(),remember=$("rememberPassword").checked;
    $("passwordOptions").hidden=key;
    $("forgetPassword").hidden=!sameTarget();
    $("pw").placeholder=key?"仅用于本次登录":saved?"密码已保存，留空即可连接":"请输入 SSH 登录密码";
    $("passwordNote").textContent=saved?($("pw").value?"登录成功后替换已保存的密码":"已由当前 Windows 用户加密保存"):
      p.hasPassword&&index>=0?"保存后清除原密码":remember?"登录成功后由 Windows 加密保存":"仅用于本次登录";
    if(!batch){
      $("go").textContent=connecting&&saved&&!$("pw").value?"连接":"保存并连接";
      $("only").textContent=!key&&remember&&$("pw").value?"仅保存设置":"仅保存";
      $("only").title="仅保存连接设置。新密码在成功登录后保存。";
    }
  };
  $("rememberPassword").checked=p.rememberPassword!==false;
  $("rememberPassword").onchange=passwordOptions;
  for(const id of ["host","port","user","pw"])$(id).addEventListener("input",passwordOptions);
  $("forgetPassword").onclick=()=>{
    if(!sameTarget())return;
    p.hasPassword=p.rememberPassword=$("rememberPassword").checked=false;
    save();passwordOptions();$("pw").focus();
  };
  $("method").value = p.key ? "key" : "pass";
  $("method").onchange = () => {
    const key = $("method").value === "key";
    $("keyfield").hidden = !key;
    $("key").required = key;
    $("pwlabel").textContent = key ? "私钥口令（可选）" : "密码";
    $("pw").value = "";
    passwordOptions();
  };
  $("method").onchange();
  $("browse").onclick = () => send("pickKey");
  const submit = (connect) => {
    const root=$("autoPath").value.trim();
    $("autoPath").setCustomValidity(root && (!root.startsWith("/") || root.includes("\\") || root.split("/").includes(".."))?"请填写服务器上的绝对路径，例如 /var/www/shop":"");
    if (!$("profile").reportValidity()) return;
    const host=typedHost(),user=$("user").value.trim();
    if (!host || /\s/.test(host) || !user) {
      $("host").focus();
      return;
    }
    const item = {
      profileId: index>=0&&p.profileId||newProfileId(),
      rememberPassword: $("method").value==="pass" && $("rememberPassword").checked,
      hasPassword: canReuse(),
      name: $("label").value.trim() || host,
      host,
      port: Number($("port").value),
      user,
      group: $("group").value.trim(),
      key: $("method").value === "key" ? $("key").value.trim() : "",
      autoAnalyze: $("autoAnalyze").checked,
      deepAnalyze: $("autoDepth").value==="deep",
      analysisRoot: root,
    };
    const pw = $("pw").value;
    $("pw").value = "";
    selected = item;
    if (index >= 0) config.profiles[index] = item;
    else config.profiles.push(item);
    save();
    closeDialog();
    if (connect) {
      if (replaced?.audit?.excerpts.length||hasFileDraft(replaced))toast("已在原标签保留未保存的内容。新连接将在另一标签打开。");
      else if (replaced) remove(replaced);
      start("ssh", item, pw, batch);
    }else if(pw&&item.rememberPassword)toast("已保存连接设置。新密码在成功登录后保存。");
  };
  $("only").onclick = () => {
    if(!batch)return submit(false);
    $("pw").value="";
    closeDialog();
    nextLogin(batch);
  };
  $("profile").onsubmit = (e) => {
    e.preventDefault();
    submit(true);
  };
  $(connecting && canReuse() ? "go" : connecting && p.user ? "pw" : connecting ? "user" : "host").focus();
}
// Home is a file-manager style browser. Group, order and selection stay local.
let groupFilter = "",
  selected,
  sortOrder = 0,
  showDetail = false, managing = false;
const checkedProfiles = new Set();
function liveProfile(p){
  return [...sessions.values()].find(s=>s.profile===p&&!s.local&&!s.archived&&s.state!=="exit");
}
function connectChecked(){
  if(!managing)return;
  const targets=config.profiles.filter(p=>checkedProfiles.has(p)&&!p.rdp);
  if(!targets.length)return;
  const members=new Set(),remaining=[];
  for(const p of targets){
    const existing=liveProfile(p);
    if(existing)members.add(existing.id);
    else remaining.push(p);
  }
  manageConnections(false);
  nextLogin({members,remaining,total:remaining.length});
}
// Only the user's selected targets are queued. Prompt when the login isn't stored.
function nextLogin(batch){
  if(modal.open){prompts.push(()=>nextLogin(batch));return;}
  while(batch.remaining.length){
    const p=batch.remaining.shift();
    if(!config.profiles.includes(p))continue;
    const existing=liveProfile(p);
    if(existing){batch.members.add(existing.id);continue;}
    edit(p,true,null,batch);
    return;
  }
  const live=[...batch.members].map(id=>sessions.get(id)).filter(s=>s?.state==="ready");
  if(!live.length)return;
  const target=live.at(-1);
  if(live.length>1){
    for(const s of live){
      s.compareSet=batch.members;
      currentState(s).compareScope="selection";
    }
    select(target.id);
    switchAudit(target,true,"compare");
  }else if(!active())select(target.id);
}
function manageConnections(enabled) {
  managing = enabled;
  checkedProfiles.clear();
  $("bulk").hidden = !enabled;
  $("manage").replaceChildren(adorn(enabled?"x":"checklist"), enabled?"完成":"批量管理");
  $("manage").setAttribute("aria-pressed", String(enabled));
  $("library").classList.toggle("managing", enabled);
  renderHosts();
}
function updateChecks(profiles){
  // Restrict the selection to visible records, including after a search change.
  const visible = new Set(profiles);
  for (const p of checkedProfiles) if (!visible.has(p)) checkedProfiles.delete(p);
  const n = checkedProfiles.size;
  $("checkAll").disabled = !profiles.length;
  $("checkAll").checked = !!n && n === profiles.length;
  $("checkAll").indeterminate = !!n && n < profiles.length;
  $("checkedCount").textContent = "已选 " + n + " 项";
  const sshCount=[...checkedProfiles].filter(p=>!p.rdp).length;
  $("connectChecked").disabled=!sshCount;
  $("connectChecked").querySelector("span").textContent=sshCount?"连接 SSH ("+sshCount+")":"连接 SSH";
  $("connectChecked").title="逐台登录所选 SSH，已打开的连接会复用，跳过远程桌面";
  $("deleteChecked").disabled = !n;
  $("checkAll").onchange = () => {
    checkedProfiles.clear();
    if ($("checkAll").checked) profiles.forEach(p => checkedProfiles.add(p));
    renderHosts();
  };
}
function removeChecked(){
  const targets = config.profiles.filter(p=>checkedProfiles.has(p));
  if (!managing || !targets.length) return;
  ask("删除 "+targets.length+" 个连接",
    targets.slice(0,6).map(p=>p.name+"  ·  "+endpoint(p)).join("\n") +
    (targets.length>6?"\n…另有 "+(targets.length-6)+" 个连接":"") +
    "\n\n移除本机连接及对应密码。已打开的会话和分析归档会保留。",
    "确认删除",()=>{
      const removed = new Set(targets);
      config.profiles=config.profiles.filter(p=>!removed.has(p));
      manageConnections(false);
      save();
      toast("已删除 "+targets.length+" 个连接");
    },{danger:true});
}
const groupName = (p) => p.group || "未分组";
const keyPress = (element, activate) => {
  element.tabIndex = 0;
  element.onkeydown = (e) => {
    if (e.target === element && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      activate();
    }
  };
};
function home(group = "") {
  groupFilter = group;
  $("filter").value = "";
  select(0);
  renderHosts();
}
function preview(p, id = "") {
  return (
    '<svg viewBox="0 0 120 120" class="preview" aria-hidden="true"><defs><linearGradient id="shellCase" x2=".7" y2="1"><stop stop-color="#84c9d6"/><stop offset="1" stop-color="#33738b"/></linearGradient><linearGradient id="face" x2=".3" y2="1"><stop stop-color="#37627c"/><stop offset="1" stop-color="#1b344e"/></linearGradient></defs>' +
    (p.rdp
      ? '<path d="M51 82h18l4 20H47zm-15 19h48v5H36" fill="#858da3"/><rect x="5" y="19" width="110" height="73" rx="8" fill="url(#face)"/><rect x="10" y="24" width="100" height="60" rx="4" fill="#a6c3f6"/><path d="M10 77 Q78 5 110 63v21H10" fill="#6579ca"/><path d="M10 55Q68 105 110 35v49H10" fill="#6357b2"/>'
      : '<path d="M11 42 26 18q2-4 9-4h50q7 0 9 4l15 24v45H11Z" fill="url(#shellCase)"/>' +
        [36, 72]
          .map(
            (y) =>
              '<g transform="translate(9 ' +
              y +
              ')"><rect width="102" height="35" rx="9" fill="url(#face)" stroke="#b7dfeb"/><circle cx="17" cy="17" r="4" fill="#6ce9ba"/><circle cx="30" cy="17" r="3" fill="#ffcb6a"/><path d="M60 13h27M60 21h27" stroke="#7ea8c3" stroke-width="3" stroke-linecap="round"/></g>',
          )
          .join("")) +
    "</svg>"
  )
    .replaceAll("shellCase", "shellCase" + id)
    .replaceAll("face", "face" + id);
}
function detail(p) {
  selected = p;
  const panel = $("detail");
  panel.replaceChildren();
  panel.hidden = !p || !showDetail || managing;
  $("info").disabled = !p || managing;
  $("info").classList.toggle("active", !panel.hidden);
  $("info").setAttribute("aria-pressed", String(!panel.hidden));
  if (panel.hidden) return;
  const title = el("div", "row"),
    name = el("h2", "", p.name),
    fields = el("dl"),
    connect = btn("arrow", "连接", () => edit(p, true), "连接");
  name.title = p.name;
  title.append(
    name,
    btn("edit", "编辑连接", () => edit(p)),
  );
  for (const [label, value] of [
    ["类型", p.rdp ? "远程桌面" : "SSH"],
    ["主机地址", p.host],
    ["端口", p.port],
    ["用户名", p.user],
    ["分组", groupName(p)],
  ])
    if (value) fields.append(el("dt", "", label), el("dd", "", value));
  connect.className = "primary";
  panel.innerHTML = preview(p);
  panel.append(title, el("h3", "", "连接信息"), fields, connect);
}
function renderHosts() {
  const entries = $("entries"),
    scope = $("scope"),
    q = $("filter").value.trim().toLowerCase(),
    groups = new Map();
  $("reset").hidden = !$("filter").value;
  for (const p of config.profiles) {
    const group = groupName(p);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(p);
  }
  if (!groups.has(groupFilter)) groupFilter = "";
  scope.replaceChildren(new Option("全部连接", ""));
  for (const group of groups.keys()) scope.add(new Option(group, group));
  scope.value = groupFilter;
  $("where").textContent = groupFilter || "全部连接";
  const matches = (p) =>
      [p.name, p.host, groupName(p), p.user]
        .join(" ")
        .toLowerCase()
        .includes(q),
    profiles = config.profiles.filter(
      (p) => (!groupFilter || groupFilter === groupName(p)) && matches(p),
    );
  if (sortOrder)
    profiles.sort(
      (a, b) =>
        sortOrder * a.name.localeCompare(b.name, "zh-CN", { numeric: true }),
    );
  $("count").textContent = String(profiles.length);
  $("manage").disabled = !config.profiles.length && !managing;
  $("multiConnect").disabled = !config.profiles.some(p=>!p.rdp);
  updateChecks(profiles);
  $("sort").title =
    sortOrder === 1
      ? "按名称降序"
      : sortOrder === -1
        ? "恢复原始顺序"
        : "按名称升序";
  $("sort").innerHTML =
    "名称" + (sortOrder ? icon(sortOrder === 1 ? "up" : "down") : "");
  entries.replaceChildren();
  if (!profiles.includes(selected)) {
    selected =
      (selected &&
        profiles.find(
          (p) => p.name === selected.name && endpoint(p) === endpoint(selected),
        )) ||
      profiles[0];
  }
  for(const p of profiles){
    const row=el("div","entry "+(p.rdp?"rdp":"ssh")), name=el("b","",p.name);
    row.title=endpoint(p);
    const label=el("span"), grid=$("library").classList.contains("grid");
    label.innerHTML=grid?preview(p,entries.childElementCount):icon(p.rdp?"desktop":"server",17);
    label.append(name);
    const connected=!p.rdp && liveProfile(p)?.state==="ready";
    if(connected)label.append(el("i","dot"));
    const go=btn("arrow","连接",()=>edit(p,true),"连接");
    go.className="connect";
    const actions=node("div","row",btn("edit","编辑连接",()=>edit(p)),go);
    const address=el("span","entry-location",p.host+(p.port!==(p.rdp?3389:22)?":"+p.port:""));
    address.title=endpoint(p);
    const groupEl=el("span","entry-group",groupName(p));
    groupEl.title=groupName(p);
    row.append(label,address,el("small","",p.rdp?"RDP":"SSH"),groupEl,actions);
    if(managing){
      actions.remove();
      const box=el("input","mark");
      box.type="checkbox"; box.checked=checkedProfiles.has(p);
      box.setAttribute("aria-label","选择 "+p.name);
      label.prepend(box);
      row.classList.toggle("selected",box.checked);
      const toggle=()=>{
        if(checkedProfiles.has(p))checkedProfiles.delete(p);
        else checkedProfiles.add(p);
        row.classList.toggle("selected",box.checked=checkedProfiles.has(p));
        updateChecks(profiles);
      };
      row.onclick=toggle;
      keyPress(row,toggle);
    }else{
      row.classList.toggle("selected",p===selected && showDetail);
      keyPress(row,()=>edit(p,true));
      row.onclick=()=>{
        if(!showDetail || !$("detail").offsetWidth) return edit(p,true);
        entries.querySelector(".selected")?.classList.remove("selected");
        row.classList.add("selected");
        detail(p);
      };
      row.ondblclick=()=>{if(!modal.open)edit(p,true);};
    }
    entries.append(row);
  }
  detail(selected);
  if (!profiles.length) {
    const blank = el("div", "empty");
    blank.innerHTML =
      icon(q ? "search" : "server", 32) +
      (q
        ? "<b>没有匹配的连接</b><br>试试其他名称或地址。"
        : "<b>还没有连接</b><br>添加连接后，可在这里快速打开。");
    const action = q
      ? btn("x", "清除搜索", () => home(), "清除搜索")
      : btn("plus", "新建连接", () => edit(), "新建连接");
    action.className = "secondary";
    blank.append(action);
    entries.append(blank);
  }
}
function view(grid) {
  $("library").classList.toggle("grid", grid);
  for (const k of ["grid", "list"]) {
    const active = grid === (k === "grid");
    $(k).classList.toggle("active", active);
    $(k).setAttribute("aria-pressed", String(active));
  }
}
function sidebar(compact){
  $("sidebar").classList.toggle("compact", compact);
  $("toggle").setAttribute("aria-expanded",String(!compact));
  $("toggle").title=compact?"展开侧栏":"收起侧栏";
  resize();
}

function endpoint(p) {
  return (
    (p.rdp ? "RDP · " : p.user + "@") +
    (p.host.includes(":") ? "[" + p.host + "]" : p.host) +
    ":" +
    p.port
  );
}
const themes = {
  ocean: {
    background:"#203348",foreground:"#dce8f2",cursor:"#75e9bb",cursorAccent:"#132839",
    selectionBackground:"#557695",black:"#142435",brightBlack:"#92a9bf",red:"#ff9689",
    brightRed:"#ffb3a7",green:"#71deb0",brightGreen:"#92edc8",cyan:"#73cfe3",brightCyan:"#96e3f2",
    blue:"#84bfff",brightBlue:"#afd4ff",yellow:"#efc786",brightYellow:"#ffdf9e",
    magenta:"#dba8f9",brightMagenta:"#edbfff",white:"#d8e8f2",brightWhite:"#fff"
  },
  night: {
    background: "#0c111b",
    foreground: "#d6e2f0",
    cursor: "#64dfbd",
    selectionBackground: "#3b526d",
    blue: "#77a8ff",
    green: "#60d5aa",
    cyan: "#64d8ec",
    red: "#ff8392",
  },
  black: { background: "#000000", foreground: "#eeeeee", cursor: "#eeeeee" },
  light: {
    background: "#faf9f7",
    foreground: "#262422",
    cursor: "#ad4c25",
    cursorAccent: "#fff",
    selectionBackground: "#edd5c9",
    black: "#222327",
    brightBlack: "#696866",
    red: "#b13738",
    brightRed: "#bd3930",
    green: "#16704b",
    brightGreen: "#27804f",
    yellow: "#8f5713",
    brightYellow: "#a55211",
    blue: "#215fa1",
    brightBlue: "#2469b5",
    magenta: "#904585",
    brightMagenta: "#a83e7c",
    cyan: "#066a79",
    brightCyan: "#107c86",
    white: "#55504c",
    brightWhite: "#302f2e",
  },
};
function theme() {
  return themes[config.theme] || themes.night;
}
function applyPalette(){
  document.documentElement.style.setProperty("--term", theme().background);
  document.documentElement.dataset.palette=config.theme;
}
function terminalPalette(){
  return config.theme==="ocean"?{...theme(),background:"#20334800"}:theme();
}
function settings() {
  dialog(
    "终端设置",
    '<label>终端配色</label><select id="theme"><option value="ocean">雾蓝</option><option value="night">深海</option><option value="black">纯黑</option><option value="light">Arke 浅色</option></select><label>字号</label><input id="font" type="number" min="10" max="32" required><div class="note">Ctrl + / − 调整字号，Ctrl Shift F 查找，Ctrl Shift C / V 复制与粘贴。</div><div class="row foot"><button id="cancel">取消</button><button id="apply" class="primary">应用</button></div>',
  );
  $("font").value = config.font || 15;
  $("theme").value = config.theme || "night";
  $("apply").onclick = () => {
    if (!$("font").reportValidity()) return;
    config.theme = $("theme").value;
    setFont(+$("font").value);
    closeDialog();
  };
}
function setFont(n) {
  config.font = Math.max(10, Math.min(32, n));
  save();
  applyPalette();
  sessions.forEach((s) => {
    if(s.archived)return;
    s.term.options.theme = terminalPalette();
    s.term.options.fontSize = config.font;
  });
  resize();
}
function start(shell, profile = null, password = "", batch = null) {
  const id = ++seq,
    local = shell !== "ssh",
    title = profile?.name || (shell === "cmd" ? "CMD" : "PowerShell");
  const box = el("div", "terminal"),
    tab = el("div", "tab");
  const term = new Terminal({
    fontFamily: '"Cascadia Mono",Consolas,"Microsoft YaHei UI",monospace',
    fontSize: config.font || 15,
    theme: terminalPalette(),
    allowTransparency: true,
    minimumContrastRatio: 4.5,
    cursorBlink: true,
    scrollback: 10000,
    allowProposedApi: false,
    lineHeight: 1.24,
    rightClickSelectsWord: true,
    disableStdin: true,
  });
  const fit = new FitAddon.FitAddon(),
    search = new SearchAddon.SearchAddon();
  term.loadAddon(fit);
  term.loadAddon(search);
  const s = {
    id,
    local,
    shell,
    title,
    profile,
    usedSaved: !local && !!profile?.hasPassword && !password,
    box,
    tab,
    term,
    fit,
    search,
    state: "connecting",
    files: false,
    fileView: {loaded:false, filter:"", sort:"name", direction:1, scroll:0, shown:200},
    stats: false,
    path: ".",
    items: [],
    busy: false,
    notice: "",
    sample: null,
  };
  sessions.set(id, s);
  if(batch){s.loginBatch=batch;batch.members.add(id);}
  tab.append(
    el("i", "dot connecting"),
    el("span", "", title),
    btn("x", "关闭标签", () => requestClose(s)),
  );
  tab.title = profile ? endpoint(profile) : title;
  keyPress(tab, () => select(id));
  tab.onclick = () => select(id);
  $("tabs").append(tab);
  $("terms").append(box);
  $("home").hidden = true;
  $("work").hidden = false;
  term.open(box);
  select(id);
  fit.fit();
  term.onData((data) => {
    if (s.state === "ready") send("input", { id, data });
  });
  term.onResize(({ cols, rows }) => {
    if (s.state !== "exit") send("resize", { id, cols, rows });
    if (id === current) sizeLabel();
  });
  term.attachCustomKeyEventHandler(
    (e) =>
      !(
        e.ctrlKey &&
        ((e.shiftKey && ["KeyF", "KeyC", "KeyV", "KeyA"].includes(e.code)) ||
          ["KeyT", "KeyK", "Equal", "Minus", "Tab"].includes(e.code))
      ),
  );
  box.oncontextmenu = (e) => {
    e.preventDefault();
    if (term.hasSelection()) copy();
    else paste();
  };
  send("start", {
    id,
    shell,
    profile,
    password,
    cols: term.cols,
    rows: term.rows,
  });
}
function inTerminal(s) { return !!s && !s.archived && !s.files && !s.auditOpen; }
function select(id) {
  const previous=active();
  if(previous?.files)rememberFiles(previous);
  if (id !== current) clearToast();
  if(previous && !previous.archived) previous.draft=$("lineInput").value;
  if(id && managing)manageConnections(false);
  current = id;
  const s = active();
  $("home").hidden = !!s;
  document.body.classList.toggle("in-work",!!s);
  $("work").hidden = !s;
  $("rootTab").classList.toggle("chosen", !s);
  if (!s) $("rootTab").scrollIntoView({ block: "nearest", inline: "nearest" });
  $("sidebar").hidden=!s || s.local;
  $("lineInput").value=s?.draft||"";
  $("searchbox").hidden = true;
  for (const t of sessions.values()) {
    t.box.hidden = t !== s;
    t.tab.classList.toggle("chosen", t === s);
  }
  if (s) s.tab.scrollIntoView({ block: "nearest", inline: "nearest" });
  redraw();
  if (s) showFiles(s);
  resize();
  if (inTerminal(s) && !modal.open) {
    if (s.draft && s.state === "ready") $("lineInput").focus();
    else s.term.focus();
  }
}
function sizeLabel() {
  const t = inTerminal(active())?active().term:null;
  $("size").textContent = t ? t.cols + " × " + t.rows : "";
}
function resize() {
  const s = active();
  if (inTerminal(s) && s.box.clientWidth > 50 && s.box.clientHeight > 30) s.fit.fit();
  sizeLabel();
}
new ResizeObserver(resize).observe($("terms"));
function redraw() {
  const s = active();
  syncAudit(s);
  $("status").textContent = !s
    ? "就绪"
    : s.archived ? "本地归档" : s.state === "ready"
      ? s.local
        ? "本地终端"
        : "SSH 已连接"
      : s.state === "exit"
        ? "已断开"
        : "正在连接…";
  document.querySelector("footer .dot").className = "dot " + (s?.state || "");
  if (!s) return;
  $("endpoint").textContent = $("endpoint").title = s.tab.title;
  $("sessionTitle").textContent=s.title;
  $("sessionTitle").title=s.tab.title;
  refreshComposer(s);
  $("again").hidden = s.state !== "exit";
  for (const k of ["stats", "files"]) {
    $(k).hidden = s.local;
    $(k).disabled = s.state !== "ready";
    $(k).classList.toggle("active", s[k]);
  }
  $("monitor").hidden = !s.stats;
  if (s.stats) showStats(s);
}
function requestClose(s) {
  if (s.state === "exit"&&!s.audit?.excerpts.length&&!hasFileDraft(s)) return remove(s);
  ask(
    "关闭标签",
    "将结束「" +
      s.title +
      "」的会话" +
      (s.busy ? "并中断正在进行的文件操作" : "") +
      "。"+(s.audit?.excerpts.length?"关闭后会清除本标签中的报告摘录，请确认已保存。":"")+
      (hasFileDraft(s)?"关闭会丢失远程文件的未保存修改。":""),
    "关闭",
    () => remove(s),
    { danger: true },
  );
}
function remove(s) {
  if(!s.archived)send("close", { id: s.id });
  sessions.delete(s.id);
  s.tab.remove();
  s.term?.dispose();
  s.box.remove();
  if (current === s.id) select([...sessions.keys()].pop() || 0);
  else if(!s.local&&!s.archived)refreshComparison();
  renderHosts();
}
window.requestQuit = () =>
  ask(
    "退出 XYZ-SSH",
    "所有打开的终端和文件传输都会结束。"+([...sessions.values()].some(s=>s.audit?.excerpts.length)?"报告摘录也将清除，请确认已保存。":"")+
    ([...sessions.values()].some(hasFileDraft)?"退出会丢失远程文件的未保存修改。":""),
    "退出",
    () => send("quit"),
    { danger: true },
  );
function retry() {
  const s = active();
  if (!s || s.state !== "exit" || s.archived) return;
  if (s.local) {
    remove(s);
    start(s.shell);
  } else {
    const profile =
      config.profiles.find(
        (p) => s.profile.profileId ? p.profileId===s.profile.profileId : p.name === s.profile.name && endpoint(p) === endpoint(s.profile),
      ) || s.profile;
    edit(profile, true, s);
  }
}
function copy() {
  const data = active()?.term.getSelection();
  if (data) {
    send("copy", { data });
    toast("已复制");
  } else toast("请先选择终端内容");
}
function paste() {
  if (active()?.state === "ready") send("paste", { id: current });
}
function find() {
  if (!active()) return;
  $("searchbox").hidden = false;
  $("needle").focus();
  $("needle").select();
}
function trust(m) {
  const open = () => {
    if (!sessions.has(m.id) || sessions.get(m.id).state === "exit") {
      if (prompts.length) prompts.shift()();
      return;
    }
    const respond = (accept) => send("trust", { id: m.id, accept });
    dialog(
      "核对服务器主机指纹",
      '<p id="server"></p><div class="fingerprint" id="fp"></div><p class="note">首次连接，请通过可信渠道核对指纹。确认后将保存到本机，指纹发生变化时会拒绝登录。</p><div class="row foot"><button id="cancel">取消连接</button><button id="accept" class="primary">信任并连接</button></div>',
      () => respond(false),
    );
    $("server").textContent = m.address + " · " + m.alg;
    $("fp").textContent = m.fp;
    $("fp").dataset.session = String(m.id);
    $("accept").onclick = () => {
      closeDialog();
      respond(true);
    };
  };
  if (modal.open) prompts.push(open);
  else open();
}
function bytes(n) {
  if (n == null || !Number.isFinite(n)) return "—";
  const i = Math.min(
    4,
    Math.max(0, Math.floor(Math.log(Math.max(n, 1)) / Math.log(1024))),
  );
  return (
    (n / 1024 ** i).toFixed(i ? 1 : 0) + " " + ["B", "KB", "MB", "GB", "TB"][i]
  );
}
function poll() {
  const s = active();
  if (!inTerminal(s) || !s.stats || s.pending || s.state !== "ready") return;
  s.pending = true;
  send("stats", { id: s.id });
}
function sample(s, d) {
  s.pending = false;
  if (!d) {
    s.failure = true;
    s.info = null;
    return;
  }
  const now = performance.now(),
    old = s.sample,
    previous = old?.d;
  const delta = old ? (now - old.time) / 1000 : 0;
  const rate = (i) =>
    delta > 0 ? bytes(Math.max(0, d[i] - previous[i]) / delta) + "/s" : "—";
  s.info = {
    cpu:
      old && d[0] > previous[0]
        ? 100 * (1 - (d[1] - previous[1]) / (d[0] - previous[0]))
        : null,
    mem: 100 * (1 - d[3] / d[2]),
    disk: (100 * d[5]) / d[4],
    up: rate(7),
    down: rate(6),
    time:
      Math.floor(d[8] / 86400) +
      " 天 " +
      Math.floor((d[8] % 86400) / 3600) +
      " 时",
  };
  s.sample = { d, time: now };
  s.failure = false;
}
function showStats(s) {
  const bar = $("monitor"),
    d = s.info;
  bar.replaceChildren();
  if (!d) {
    bar.textContent = s.failure
      ? "暂时无法读取 Linux 监控数据，请检查 /proc 和命令执行权限。"
      : "正在采集 Linux 系统信息…";
    return;
  }
  for (const [name, n] of [
    ["CPU", d.cpu],
    ["内存", d.mem],
    ["磁盘 /", d.disk],
  ]) {
    const val = Math.max(0, Math.min(100, n || 0));
    const item = el("div", "metric", name),
      meter = el("div", "meter"),
      fill = el("div");
    fill.style.width = val + "%";
    meter.append(fill);
    item.append(el("b", "", n == null ? "—" : val.toFixed(1) + "%"), meter);
    bar.append(item);
  }
  bar.append(
    el("span", "", "↓ " + d.down + "　↑ " + d.up),
    el("span", "", "运行 " + d.time),
  );
}
setInterval(poll, 3000);
window.receive = (m) => {
  if (m.type === "offline") {
    for(const s of sessions.values())s.loginBatch=null;
    for (const s of sessions.values()) if(s.state!=="exit") window.receive({type:"exit",id:s.id,message:"连接服务已退出。"});
    toast("本地连接服务已退出，请重新启动 XYZ-SSH。");
    return;
  }
  if (m.type === "config") {
    config = m.config;
    prepareShortcuts();
    if (!config.terminalVersion && config.theme==="light") config.theme="ocean";
    config.terminalVersion=1;
    applyPalette();
    renderHosts();
    return;
  }
  if(m.type==="passwordSaved"){
    const p=config.profiles.find(p=>p.profileId===m.profileId&&p.host===m.host&&p.port===m.port&&p.user===m.user);
    if(p&&!p.key&&p.rememberPassword)p.hasPassword=true;
    return;
  }
  if (/^archive/.test(m.type)) return archiveEvent(m);
  if (m.type === "toast") return toast(m.message);
  if (m.type === "key") {
    if ($("key")) $("key").value = m.message;
    return;
  }
  const s = sessions.get(m.id);
  if (!s || s.archived) return;
  if (/^fileInspect/.test(m.type)) return fileInspectEvent(s,m);
  if (/^site/.test(m.type)) return previewEvent(s,m);
  if (/^(analysis|db)/.test(m.type)) return auditEvent(s, m);
  switch (m.type) {
    case "output":
      s.term.write(
        Uint8Array.from(atob(m.data), (c) => c.charCodeAt(0)),
        () => send("ack", { id: s.id }),
      );
      break;
    case "trust":
      trust(m);
      break;
    case "paste": {
      const insert = () => {
        if (s.state === "ready") s.term.paste(m.message);
      };
      if (/[\r\n\x1b]/.test(m.message))
        ask(
          "确认粘贴",
          "剪贴板包含换行或控制字符，可能立即执行命令。\n\n" +
            m.message.slice(0, 300),
          "粘贴",
          insert,
        );
      else insert();
      break;
    }
    case "ready":
    case "exit":
      s.state = m.type;
      if(s.state==="ready" && !s.local && s.profile.autoAnalyze!==false) s.auditOpen=true;
      if(s.state==="ready"&&m.hostFingerprint){
        s.hostFingerprint=m.hostFingerprint;
        s.hostAlgorithm=m.hostAlgorithm;
        s.connectedAt=new Date().toISOString();
      }
      s.tab.firstChild.className = "dot " + s.state;
      s.term.options.disableStdin = s.state !== "ready";
      if (s.state === "exit") {
        if (modal.open && ($("fp")?.dataset.session === String(s.id) || $("recordView")?.dataset.session === String(s.id)))
          closeDialog();
        s.files = s.files && hasFileDraft(s);
        s.stats = s.busy = false;
        s.fileTask=null;
        s.notice = "";
        if(!hasFileDraft(s))s.fileDoc=null;
        else s.fileDoc.error="连接已断开，草稿仅保留在此标签，请复制所需内容。";
        s.preview=null;
        s.serviceOperation=null;
        if($("serviceDetails")?.dataset.request.startsWith(s.id+"/"))closeDialog(true);
        if(s.audit)disconnectDatabase(s);
        s.term.writeln(
          "\r\n\x1b[38;5;210m" +
            m.message
              .replace(/[\x00-\x09\x0b-\x1f\x7f-\x9f]/g, "")
              .replace(/\n/g, "\r\n") +
            "\x1b[0m",
        );
      }
      renderHosts();
      if (active() === s) {
        redraw();
        if(s.files)showFiles(s);
        resize();
        if (!modal.open && inTerminal(s)) s.term.focus();
      }else if(!s.local)refreshComparison();
      if(s.loginBatch){
        const batch=s.loginBatch;
        s.loginBatch=null;
        nextLogin(batch);
      }
      break;
    case "stats":
      sample(s, m.data);
      if (s === active() && s.stats) showStats(s);
      break;
    case "progress":
      s.notice = "正在传输 " + bytes(m.done) + " / " + bytes(m.total);
      if (s === active() && s.files) $("transfer").textContent = s.notice;
      break;
    case "filePreview":
    case "listing":
    case "fileDone":
    case "fileError":
      fileResult(s,m);
      break;
  }
};
const actions = {
  analysis: () => switchAudit(active()),
  analysisStatus: () => switchAudit(active(),true),
  inspectFolder: () => scanProject(active(),active().path),
  desktop: () => desktop(),
  multiConnect: () => {
    if(!managing)manageConnections(true);
    ($("entries").querySelector(".entry.ssh")||$("filter")).focus();
  },
  archives: () => archiveBrowser(),
  manage: () => manageConnections(!managing),
  connectChecked,
  deleteChecked: removeChecked,
  terminalTab: () => switchAudit(active(),false),
  fileNav: () => openFiles(active()),
  termSnips: () => snippets(),
  saveLine: () => snippetEditor(null,$("lineInput").value),
  sendLine: () => sendDraft(),
  new: () => edit(),
  ps: () => start("ps"),
  cmd: () => start("cmd"),
  local: () => start("ps"),
  plus: () => edit(),
  toggle: () => sidebar(!$("sidebar").classList.contains("compact")),
  all: () => home(),
  rootTab: () => select(0),
  sort: () => {
    sortOrder = sortOrder === 1 ? -1 : sortOrder === -1 ? 0 : 1;
    renderHosts();
  },
  info: () => {
    showDetail = !showDetail;
    detail(selected);
  },
  reset: () => {
    home();
    $("filter").focus();
  },
  list: () => {
    view(false);
    renderHosts();
  },
  grid: () => {
    view(true);
    renderHosts();
  },
  snips: () => snippets(),
  settings,
  clear: () => {
    active()?.term.clear();
    active()?.term.focus();
  },
  again: retry,
  find,
  copy,
  paste,
  next: () => active()?.search.findNext($("needle").value),
  prev: () => active()?.search.findPrevious($("needle").value),
  unfind: () => {
    $("searchbox").hidden = true;
    active()?.term.focus();
  },
  files: () => openFiles(active()),
  hidefiles: () => switchAudit(active(),active().fileView.fromAudit),
  copyPath: () => copyValue(active().path),
  root: () => fileOp("list", "."),
  up: () => fileOp("list", active().path.replace(/\/$/, "") + "/.."),
  reload: () => fileOp("list"),
  upload: () => fileOp("upload"),
  mkdir: () =>
    ask(
      "新建目录",
      "在 " + active().path + " 下创建目录",
      "创建",
      (v) => fileOp("mkdir", active().path, v),
      { initial: "" },
    ),
  stats: () => {
    const s = active();
    s.stats = !s.stats;
    redraw();
    poll();
    resize();
  },
};
view(false);
$("scope").onchange = () => home($("scope").value);
for (const [k, fn] of Object.entries(actions)) $(k).onclick = fn;
$("filter").oninput = () => {
  if (current) select(0);
  groupFilter = "";
  renderHosts();
};
$("filter").onkeydown = (e) => {
  if (e.isComposing) return;
  if (e.key === "Escape") {
    home();
    $("filter").blur();
  }
  if (["Enter", "ArrowDown"].includes(e.key)) {
    e.preventDefault();
    if (current) select(0);
    ($("entries").querySelector(".selected")||$("entries").querySelector(".entry"))?.focus();
  }
};
$("entries").onkeydown = (e) => {
  if (!e.target.classList.contains("entry")) return;
  const items = [...$("entries").children],
    pos = items.indexOf(e.target),
    cols = items.filter((el) => el.offsetTop === items[0].offsetTop).length;
  const delta = {
    ArrowUp: -cols,
    ArrowDown: cols,
    ArrowLeft: -1,
    ArrowRight: 1,
    Home: -pos,
    End: items.length - 1 - pos,
  }[e.key];
  if (delta == null) return;
  e.preventDefault();
  const next = items[pos + delta];
  if (next) {
    if(!managing && showDetail)next.click();
    next.focus();
  }
};
$("path").onkeydown = (e) => {
  if (e.key === "Enter" && !e.isComposing)
    fileOp("list", $("path").value.trim() || ".");
};
$("needle").onkeydown = (e) => {
  if (e.key === "Enter") actions[e.shiftKey ? "prev" : "next"]();
  if (e.key === "Escape") actions.unfind();
};
window.addEventListener(
  "keydown",
  (e) => {
    if (modal.open || e.isComposing) return;
    if(e.ctrlKey&&e.shiftKey&&e.code==="KeyA"&&active()&&!active().local){
      e.preventDefault();$("focusAnalysisSearch").click();return;
    }
    if(e.key==="Escape"&&active()?.auditOpen&&active().audit?.globalSearch){
      e.preventDefault();clearAnalysisSearch(active());return;
    }
    if(e.key==="Escape" && managing){manageConnections(false);return;}
    if(!active() && e.ctrlKey && e.code==="KeyA" && managing && e.target.tagName!=="INPUT"){
      e.preventDefault();$("checkAll").click();return;
    }
    if(active()?.auditOpen && e.key==="Escape") {
      if(active().archived)select(0);else switchAudit(active(),false);return;
    }
    if(active()?.files&&fileKeys(active(),e)){e.preventDefault();return;}
    if ((e.target.tagName === "INPUT"||e.target.id==="lineInput") && e.code !== "KeyK" && !(e.ctrlKey && e.code === "Tab")) return;
    if (
      e.key === "F5" ||
      (e.ctrlKey && ["KeyP", "KeyR", "KeyW"].includes(e.code) && !active())
    )
      e.preventDefault();
    if (!e.ctrlKey || e.altKey) return;
    let fn;
    if (e.code === "KeyT") fn = actions.ps;
    if (e.code === "KeyK")
      fn = () => {
        if(current)select(0);
        $("filter").focus();
        $("filter").select();
      };
    if (e.code === "Tab")
      fn = () => {
        const ids = [0, ...sessions.keys()];
        select(
          ids[
            (ids.indexOf(current) + (e.shiftKey ? -1 : 1) + ids.length) %
              ids.length
          ],
        );
      };
    if (e.code === "Equal" || e.code === "Minus")
      fn = () => setFont((config.font || 15) + (e.code === "Equal" ? 1 : -1));
    if (inTerminal(active()) && e.shiftKey) {
      if (e.code === "KeyC") fn = copy;
      if (e.code === "KeyV") fn = paste;
      if (e.code === "KeyF") fn = find;
    }
    if (fn) {
      e.preventDefault();
      e.stopPropagation();
      fn();
    }
  },
  true,
);
window.addEventListener(
  "paste",
  (e) => {
    if (!modal.open && active()?.box.contains(e.target)) {
      e.preventDefault();
      e.stopPropagation();
      window.receive({
        id: current,
        type: "paste",
        message: e.clipboardData.getData("text/plain"),
      });
    }
  },
  true,
);
window.addEventListener("contextmenu", (e) => {
  if (!["INPUT","TEXTAREA"].includes(e.target.tagName)) e.preventDefault();
});
window.xyzClose=()=>[...sessions.values()].some(s=>s.state!=="exit"||s.audit?.excerpts.length||hasFileDraft(s))?window.requestQuit():send("quit");
