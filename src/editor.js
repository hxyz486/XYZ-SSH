// The editor only writes on an explicit, confirmed save. A failed write keeps the local draft.
function locateFileHit(doc,{line,query}){
  if(!query||!Number.isInteger(line)||line<1)return;
  const text=doc.text;
  let start=0;
  for(let n=1;n<line;n++){
    const end=text.indexOf("\n",start);
    if(end<0){start=-1;break;}
    start=end+1;
  }
  const end=start<0?-1:text.indexOf("\n",start);
  const body=start<0?"":text.slice(start,end<0?text.length:end);
  const offset=body.toLowerCase().indexOf(query.toLowerCase());
  doc.find=query;
  if(offset<0){
    doc.note=[doc.note,"原命中行已变化或不在预览范围内，请重新搜索。"].filter(Boolean).join(" ");
    return;
  }
  doc.find=body.slice(offset,offset+query.length);
  doc.start=start+offset;doc.end=doc.start+doc.find.length;
  doc.scroll=Math.max(0,(line-4)*22);doc.reveal=true;
}
function discardDoc(s,done){
  if(s.busy)return toast("请等待文件操作完成。");
  const doc=s.fileDoc;
  const close=()=>{
    if(s.fileDoc!==doc||s.busy||s!==active())return;
    s.fileDoc=null;s.notice="";
    renderDirectory(s);
    if(s.files)showFiles(s);
    done?.();
  };
  if(!hasFileDraft(s))return close();
  ask("放弃未保存的修改？",doc.path+"\n此文件的草稿将被清除。","放弃修改",close,{danger:true});
}
function saveFile(s){
  const doc=s.fileDoc;
  if(!visibleDoc(s)||!doc.editable||!hasFileDraft(s)||s.busy||s.state!=="ready")return;
  ask("保存到远程服务器？",s.tab.title+"\n"+doc.path+
    "\n将替换远程文件并改变修改时间。请确认在工作副本上操作。硬链接和扩展权限可能无法保留。","确认写回",()=>{
      if(s!==active()||s.fileDoc!==doc||s.busy)return;
      doc.error="";
      fileOp("saveText",doc.path,"",s,{sha256:doc.sha256,text:doc.draft});
    },{danger:true});
}
function updateEditor(s){
  const doc=s.fileDoc,dirty=hasFileDraft(s),writable=doc.editable&&s.state==="ready";
  const save=$("saveText"),input=$("fileText");
  if(!save)return;
  save.disabled=!dirty||!writable||s.busy;
  $("closeDoc").disabled=s.busy;
  $("exportFile").disabled=s.busy||s.state!=="ready";
  $("revertDoc").disabled=!dirty||s.busy;
  if(input)input.readOnly=!writable||s.busy;
  $("docStatus").textContent=dirty?"未保存":writable?"可编辑":"只读";
  $("docStatus").classList.toggle("dirty",dirty);
  $("docNote").textContent=doc.error||doc.note||"";
  $("docNote").hidden=!$("docNote").textContent;
  $("docNote").classList.toggle("error",!!doc.error);
  $("fileCount").textContent=[bytes(doc.size),doc.encoding,doc.newline].filter(Boolean).join("  ·  ");
  $("fileNav").classList.toggle("dirty",dirty&&!doc.server);
  $("searchServer").classList.toggle("dirty",dirty&&doc.server);
}
function renderEditor(s){
  const doc=s.fileDoc,section=$("filePreview");
  const back=button("back",doc.server?"返回结果":"返回目录",()=>discardDoc(s),"secondary");
  const name=el("strong","fill ellipsis",doc.path);name.title=doc.path;
  const badge=el("span","doc-badge");
  const save=button("check","保存",()=>saveFile(s),"primary",true,"保存到服务器 (Ctrl S)");
  const revert=button("refresh","还原",()=>ask("还原文本？","将丢弃当前草稿，恢复打开或上次保存时的内容。","还原",()=>{
    doc.draft=doc.text;doc.error="";showFiles(s);
  }));
  const download=button("download","导出",()=>fileOp("download",doc.path,"",s),"",false,"导出服务器上的文件");
  const notice=el("div","doc-note");
  back.id="closeDoc";badge.id="docStatus";save.id="saveText";revert.id="revertDoc";notice.id="docNote";download.id="exportFile";
  save.hidden=revert.hidden=!doc.editable;
  section.append(node("div","row doc-heading",back,name,badge,download,revert,save),notice);
  if(doc.kind==="image"&&["image/png","image/jpeg"].includes(doc.mime)){
    const image=el("img");
    image.alt=doc.path;image.src="data:"+doc.mime+";base64,"+doc.data;
    image.onerror=()=>{image.replaceWith(desc("图片解码失败，请导出后核对格式。"));};
    section.append(node("div","image-box",image));return;
  }
  const input=el("textarea"),lines=el("pre","line-numbers"),position=el("span","line-position");
  Object.assign(input,{id:"fileText",value:doc.draft,spellcheck:false,wrap:"off",readOnly:!doc.editable});
  input.setAttribute("aria-label","文件内容");input.setAttribute("autocomplete","off");
  const query=el("input"),hits=el("span","hit-count");
  Object.assign(query,{id:"searchInFile",type:"search",placeholder:"查找文本  Ctrl F",spellcheck:false,value:doc.find||""});
  const move=dir=>{
    const term=query.value;
    if(!term)return query.focus();
    const body=input.value;
    let at=dir>0?body.indexOf(term,input.selectionEnd):input.selectionStart?body.lastIndexOf(term,input.selectionStart-1):-1;
    if(at===-1)at=dir>0?body.indexOf(term):body.lastIndexOf(term);
    hits.textContent=at<0?"无匹配项":"";
    if(at<0)return;
    input.focus();input.setSelectionRange(at,at+term.length);
    input.scrollTop=Math.max(0,(body.slice(0,at).split("\n").length-2)*22);
  };
  query.oninput=()=>{doc.find=query.value;hits.textContent="";};
  query.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();move(e.shiftKey?-1:1);}};
  const find=node("div","row doc-find",query,button("up","",()=>move(-1),"",false,"上一处"),
    button("down","",()=>move(1),"",false,"下一处"),hits,el("span","fill"),position);
  section.append(find,node("div","editor-body",lines,input));
  // Only paint gutter numbers that can be seen, even for long logs.
  let count=0;
  const gutter=()=>{
    const first=Math.floor(input.scrollTop/22);
    const last=Math.min(count,first+Math.ceil(input.clientHeight/22)+2);
    lines.textContent=Array.from({length:Math.max(0,last-first)},(_,i)=>String(first+i+1)).join("\n");
    lines.style.transform="translateY("+(-input.scrollTop%22)+"px)";
  };
  let starts=[];
  const countLines=()=>{
    const value=input.value;
    starts=[0];
    for(let i=0;i<value.length;i++)if(value.charCodeAt(i)===10)starts.push(i+1);
    count=starts.length;
  };
  const cursor=()=>{
    const end=input.selectionStart;
    let lo=0,hi=count;
    while(lo+1<hi){
      const mid=(lo+hi)>>1;
      if(starts[mid]<=end)lo=mid;else hi=mid;
    }
    position.textContent="行 "+num(lo+1)+" · 列 "+num(end-starts[lo]+1)+"　共 "+num(count)+" 行";
  };
  input.oninput=()=>{
    doc.draft=input.value;doc.error="";hits.textContent="";
    countLines();gutter();cursor();updateEditor(s);
  };
  input.onscroll=gutter;
  input.onclick=input.onkeyup=input.onselect=cursor;
  if(doc.reveal&&!modal.open){input.focus({preventScroll:true});doc.reveal=false;}
  input.setSelectionRange(doc.start,doc.end);input.scrollTop=doc.scroll;input.scrollLeft=doc.left;
  countLines();gutter();cursor();
  editorSize.observe(input);
}
const editorSize=new ResizeObserver(entries=>{
  for(const e of entries){
    if(e.target.isConnected)e.target.onscroll?.();
    else editorSize.unobserve(e.target);
  }
});
function fileKeys(s,e){
  if(e.key==="Escape"&&!$("fileMenu").hidden){hideFileMenu();return true;}
  if(e.ctrlKey&&e.code==="KeyS"){if(visibleDoc(s))saveFile(s);return true;}
  if(e.ctrlKey&&e.code==="KeyF"){
    const field=visibleDoc(s)?$("searchInFile"):$(s.fileView.searchOpen?"remoteQuery":"fileSearch");
    field?.focus();field?.select();return true;
  }
  if(e.key==="F5"){if(!visibleDoc(s)&&!s.fileView.searchOpen)actions.reload();return true;}
  if(e.key!=="Escape")return false;
  if(e.target===$("path")){$("path").value=s.path;return true;}
  if(e.target.tagName==="INPUT")return false;
  if(visibleDoc(s))discardDoc(s);else actions.hidefiles();
  return true;
}
