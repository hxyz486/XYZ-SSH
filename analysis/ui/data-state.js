// Reports remain immutable. Keep the last view for each source within the SSH tab.
const baseReport=a=>a.history[a.at];
const databaseReport=a=>a.dbReport||baseReport(a);
const dbKey=db=>JSON.stringify([db.engine,db.path,db.name]);
function saveDatabaseView(a){
  const r=databaseReport(a),db=dbSources(a,r)[a.dbIndex];
  if(!db)return;
  if(r)a.selectedSources.set(r,dbKey(db));
  const view={db,table:db.tables[a.tableIndex]?.name,filter:a.tableFilter,rows:a.rows,rowSearch:a.rowSearch,scroll:a.dbScroll,stopped:a.previewStopped,error:a.dbError};
  if(!db.candidate){
    a.dbViews.delete(db);a.dbViews.set(db,view);
    if(a.dbViews.size>6)a.dbViews.delete(a.dbViews.keys().next().value);
  }
  return view;
}
function restoreDatabaseView(a,index,old){
  resetTables(a);
  const db=dbSources(a,databaseReport(a))[index];
  if(!db)return;
  a.dbIndex=index;
  const view=a.dbViews.get(db)||(old&&dbKey(old.db)===dbKey(db)?old:null);
  if(!view)return;
  const i=db.tables.findIndex(t=>t.name===view.table);
  if(i<0)return;
  a.tableIndex=i;a.tableFilter=view.filter;
  // Keep page data only for the same snapshot or verified identical file contents.
  if(db===view.db||db.sourceSha256&&db.sourceSha256===view.db.sourceSha256&&i===view.rows?.index){
    a.rows=view.rows;a.rowSearch=view.rowSearch;a.dbScroll=view.scroll;
    if(db===view.db){a.previewStopped=view.stopped;a.dbError=view.error;}
  }
}
function selectReport(s,index){
  const a=currentState(s);
  saveDatabaseView(a);cancelFile(s);
  a.at=index;a.dbReport=null;
  const r=baseReport(a),key=a.selectedSources.get(r);
  restoreDatabaseView(a,Math.max(0,dbSources(a,r).findIndex(x=>dbKey(x)===key)));
  a.search="";a.limit=60;
  syncAudit(s);
}
function acceptReport(s,r){
  const a=currentState(s),previous=baseReport(a),old=saveDatabaseView(a);
  const candidate=a.pendingCandidate;
  a.pendingCandidate=null;
  if(candidate&&candidate===r.root&&(!r.databases.length||old?.db.path!==candidate)){
    Object.assign(a,{running:false,scopedRequest:false,step:"",fileRequest:null});
    if(old?.db.path===candidate)a.error=r.warnings?.join(" ")||"未识别到可预览的表，请检查文件格式和权限。";
    return;
  }
  const scoped=!!a.scopedRequest&&r.root!=="/"&&r.databases.length>0;
  const keepOverview=scoped&&previous&&previous.root!==r.root;
  const live=a.live&&old?.db===a.live;
  a.history=[r,...a.history.filter(x=>x.root!==r.root||x.mode!==r.mode)].slice(0,6);
  a.at=keepOverview?Math.max(0,a.history.indexOf(previous)):0;
  a.dbReport=keepOverview&&a.at?r:null;
  Object.assign(a,{running:false,scopedRequest:false,step:"",error:""});
  if(!keepOverview){a.search="";a.limit=60;}
  if((a.tab==="overview"||a.tab==="db")&&r.root!=="/"&&r.databases.length)a.tab="db";
  // The bridge cancels in-flight snapshot reads when a new report is registered.
  a.fileRequest=null;
  if(live&&!scoped)return;
  const dbs=dbSources(a,r);
  let index=scoped&&a.live?1:0;
  if(old&&old.db!==a.live&&(previous?.root===r.root||scoped)){
    const same=dbs.findIndex(db=>dbKey(db)===dbKey(old.db));
    if(same>=0)index=same;
  }
  restoreDatabaseView(a,index,old);
}
function disconnectDatabase(s){
  const a=currentState(s);
  if(a.live)dropLiveSource(a);
  Object.assign(a,{running:false,waiting:false,fileRequest:null,liveRequest:null,dbJob:null});
}
function dropLiveSource(a){
  const previous=a.live;
  if(!previous)return;
  const index=a.dbIndex;
  a.live=null;a.dbViews.delete(previous);
  if(index>0)a.dbIndex--;
  else restoreDatabaseView(a,0);
}
function focusTable(s,db,index){
  const a=currentState(s);
  const pos=dbSources(a,databaseReport(a)).findIndex(x=>x===db||dbKey(x)===dbKey(db));
  if(pos<0)return toast("当前报告中的数据源已更新。");
  if(a.waiting&&!a.liveRequest)return toast("请等待当前数据库连接完成。");
  if(pos!==a.dbIndex){
    saveDatabaseView(a);cancelFile(s);restoreDatabaseView(a,pos);
  }
  if(a.tableIndex!==index){
    cancelFile(s);Object.assign(a,{tableIndex:index,rows:null,rowSearch:"",dbError:"",dbScroll:null,previewStopped:false});
  }
  if(db.tables[index]&&tableCount(db.tables[index])===0)workView(db).hide=false;
  a.tableFilter="";
  switchAudit(s,true,"db");
  $("audit").querySelector(".db-names .selected")?.scrollIntoView({block:"nearest"});
  return true;
}
