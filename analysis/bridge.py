"""Local line-delimited IPC. Static site previews use temporary loopback HTTP."""
import io, sys, json, threading, logging, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from contextlib import suppress
if not getattr(sys,'frozen',False):
    sys.path[:0]=[str(Path(__file__).parent/sub) for sub in ('site','work/deps')]
from transport import Session, _sftp_session
from file_inspect import inspect_files, InspectError
from remote import analyze, Cancelled, Halt, normal_path, SftpTree
from live import LiveDB, LiveError
from samples import page_file, stream_table
from table_tasks import TaskError, card_summary, run as run_table_task
import physical_preview
from visibility import protected_column, protected_table
from site_service import bind as bind_services, perform as service_action
from site_preview import catalog as site_catalog, Snapshot as SiteSnapshot, Preview, PreviewError

logging.disable(logging.CRITICAL)
send_lock=threading.Lock()
contexts={}
def emit(msg):
    payload=json.dumps(msg,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf8','replace')
    with send_lock:
        sys.stdout.buffer.write(payload+b'\n')
        sys.stdout.buffer.flush()

def background(fn,*args):
    threading.Thread(target=fn,args=args,daemon=True).start()

def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

class FileChanged(Exception):
    pass

class Snapshot:
    """One detached database file per session. Report identity binds all pages."""
    def __init__(self,client,source,job):
        self.path=path=normal_path(source['path'])
        self.stop=job.stop
        with _sftp_session(client) as sftp:
            job.opened(sftp)
            t=SftpTree(sftp,job.stop,True,path)
            length=t.size(path)
            if not 0<length<=t.maxfile:raise FileChanged()
            self.data=t.read(path,length)
            self.sourceSha256=t.file_hashes.get(path)
            if not self.sourceSha256 or self.sourceSha256!=source.get('sourceSha256'):
                raise FileChanged()
            self.capturedAt=utc_now()
    def check(self):
        if self.stop.is_set():raise Cancelled()
    def size(self,path):
        self.check()
        if path!=self.path:raise PermissionError()
        return len(self.data)
    def open(self,path):
        self.size(path)
        return io.BytesIO(self.data)
    def read(self,path,size=None):
        self.size(path)
        return self.data[:size]

class Job:
    def __init__(self):
        self.stop=threading.Event()
        self.sftp=None
        self.start=time.monotonic()
    def opened(self,sftp):
        self.sftp=sftp
        if self.stop.is_set():sftp.get_channel().close()
    def cancel(self):
        self.stop.set()
        if self.sftp:
            with suppress(Exception):self.sftp.get_channel().close()

class Context:
    def __init__(self,m):
        self.id=m['id']
        self.is_ssh=m.get('shell')=='ssh'
        profile=m.get('profile') or {}
        self.label=profile.get('name') or profile.get('host') or 'SSH'
        self.automatic=self.is_ssh and profile.get('autoAnalyze',True) is not False
        self.auto_root=(profile.get('analysisRoot') or '/').strip() or '/'
        self.auto_deep=profile.get('deepAnalyze') is True
        self.session=Session(m,self.event)
        self.active=False
        self.job=None
        self.db=None
        self.db_busy=threading.Lock()
        self.guard=threading.RLock()
        self.db_gen=0
        self.reports=[]
        self.site_services={}
        self.service_guard=threading.Lock()
        self.site_targets={}
        self.site_job=None
        self.inspection=None
        self.preview=None
        self.file_job=None
        self.snapshot=None
        self.physical_view=None
        self.db_work=None
    def send(self,typ,**kwargs):
        emit(dict(type=typ,id=self.id,**kwargs))
    def event(self,m):
        if m['type']=='exit':
            self.shutdown()
        if m['type']=='ready':
            self.active=True
        if contexts.get(self.id) is not self:return
        emit(m)
        if m['type']=='ready' and self.automatic:
            self.scan({'root':self.auto_root,'deep':self.auto_deep})
    def quitdb(self):
        with self.guard:
            if self.db_work and self.db_work.live:self.stop_work()
            self.db_gen+=1
            db,self.db=self.db,None
        if db:background(db.close)
    def shutdown(self):
        self.active=False
        self.stop()
        self.stop_work()
        self.quitdb()
        self.stop_site()
        self.stop_inspection()
        with self.guard:
            self.release_file()
            self.reports.clear()
            self.site_targets.clear()
            self.site_services.clear()
    def stop_inspection(self,request=None):
        with self.guard:
            job=self.inspection
            if not job or request is not None and request!=job.request:return
            self.inspection=None
            job.stop.set()
            background(job.cancel)
            if self.active:self.send('fileInspectError',requestId=job.request,message='已停止本次操作。')
    def inspect(self,m):
        if not self.active or not self.is_ssh:return
        request=m.get('requestId')
        if type(request) is not int:return
        with self.guard:
            if self.inspection:
                self.send('fileInspectError',requestId=request,message='请先停止当前文件任务。')
                return
            task=self.inspection=Job()
            task.request=request
        def update(message):
            if self.inspection is task:
                self.send('fileInspectProgress',requestId=request,message=message)
        def run():
            result=None
            message='文件检查未完成。'
            try:
                with _sftp_session(self.session.client) as channel:
                    task.opened(channel)
                    result=inspect_files(channel,m,task.stop,update)
            except InspectError as exc:
                message=str(exc)
            except Exception:
                message='文件检查未完成，请核对 SFTP 连接、路径或访问权限。'
            with self.guard:
                if self.inspection is not task:return
                self.inspection=None
                if result is None:self.send('fileInspectError',requestId=request,message=message)
                else:self.send('fileInspectResult',requestId=request,result=result)
        background(run)
    def release_file(self):
        with self.guard:
            job,self.file_job=self.file_job,None
            self.snapshot=None
            self.physical_view=None
        if job:
            job.stop.set()
            background(job.cancel)
    def remember(self,data):
        # The UI sends catalog indexes only. Never accept file paths or schemas for pages.
        data['resultId']=uuid.uuid4().hex
        sources={}
        for i,d in enumerate(data['databases']):
            for row in d['tables']:
                cols=row.get('cols',[])
                protected=protected_table(row['name'])
                row['hiddenCols']=cols[:] if protected else [k for k in cols if protected_column(k)]
                if protected:row['preview']=[]
                if physical_preview.supported(d,row):row['physicalPreview']=True
            if d['engine'] in ('SQLite','SQL 备份') and d.get('sourceSha256'):
                sources[i]=dict(engine=d['engine'],path=d['path'],sourceSha256=d['sourceSha256'],
                                tables=[dict(name=t['name']) for t in d['tables']])
            elif any(t.get('physicalPreview') for t in d['tables']):
                sources[i]=dict(engine=d['engine'],path=d['path'],physical=True,
                                tables=[t if t.get('physicalPreview') else None for t in d['tables']])
        key=data['root'],data['mode']
        self.reports=[(key,data['resultId'],sources)]+[r for r in self.reports if r[0]!=key][:5]
        self.site_targets={rid:self.site_targets[rid] for _,rid,_ in self.reports if rid in self.site_targets}
        self.site_targets[data['resultId']]=site_catalog(data)
        self.site_services={k:v for k,v in self.site_services.items() if k in self.site_targets}
        self.site_services[data['resultId']]=bind_services(data)
        self.release_file()
    def website_service(self,m):
        rid,idx,action=m.get('resultId'),m.get('index'),m.get('action')
        if not self.active or not self.is_ssh or not isinstance(rid,str) or type(idx)!=int:return
        def respond(state,message):
            if self.active:self.send('siteServiceResult',resultId=rid,index=idx,state=state,message=message)
        with self.guard:
            service=self.site_services.get(rid,{}).get(idx)
            if (not service or action not in ('status','start') or
                    (action=='start' and m.get('confirmedCopy') is not True)):
                return respond('unknown','会话或授权无效，请重新选择副本。')
            if not self.service_guard.acquire(blocking=False):
                return respond('unknown','还有一项站点服务操作正在进行。')
        def run():
            try:
                if self.active:
                    respond(*service_action(self.session.client,service,action=='start'))
            except Exception:
                respond('unknown','无法核实服务状态，连接可能已中断或超时，请刷新后复核。')
            finally:
                self.service_guard.release()
        background(run)
    def stop_site(self,notify=False):
        with self.guard:
            task,self.site_job=self.site_job,None
            preview,self.preview=self.preview,None
            if task:
                task.stop.set()
                background(task.cancel)
            if preview:
                preview.stopped.set()
                background(preview.close)
            if notify:self.send('siteStopped')
    def preview_site(self,m):
        rid,index=m.get('resultId'),m.get('index')
        info=dict(resultId=rid if isinstance(rid,str) and len(rid)==32 else '',
                  index=index if type(index)==int else -1)
        with self.guard:
            target=self.site_targets.get(info['resultId'],{}).get(info['index'])
            if not self.is_ssh or not self.active or not target:
                self.send('siteError',**info,message='请从当前 SSH 会话的分析结果中选择可预览的 HTML 入口。')
                return
            self.stop_site()
            task=self.site_job=Job()
        def expired(preview):
            with self.guard:
                if preview is self.preview:
                    self.preview=None
                    self.send('siteStopped')
        def run():
            preview=None
            try:
                with _sftp_session(self.session.client) as sftp:
                    task.opened(sftp)
                    snapshot=SiteSnapshot(sftp,target,task.stop)
                if task.stop.is_set():return
                preview=Preview(snapshot,expired)
                with self.guard:
                    if task is not self.site_job or not self.active:return
                    self.site_job=None
                    self.preview=preview
                    self.send('siteReady',**info,url=preview.url,assets=len(snapshot.files)-1,skipped=snapshot.skipped)
                    preview=None
            except Exception as e:
                with self.guard:
                    if task is not self.site_job:return
                    self.site_job=None
                    self.send('siteError',**info,message=str(e) if isinstance(e,PreviewError)
                              else '未能建立本机预览。请检查 SFTP 读取权限和本机回环网络。')
            finally:
                if preview:preview.close()
        background(run)
    def file_source(self, msg):
        rid, source = msg.get('resultId'), msg.get('source')
        with self.guard:
            return next((d.get(source) for _,key,d in self.reports if key == rid and type(source) is int),None)

    def physical(self, src, index, task, reuse=True):
        if not src['tables'][index]:
            raise ValueError()
        cached = self.physical_view
        if reuse and cached and cached[0] is src and cached[1].index == index:
            return cached[1:]
        with _sftp_session(self.session.client) as sftp:
            task.opened(sftp)
            tree = SftpTree(sftp,task.stop,True,src['path'])
            tree.limit = 128 * 1024**2
            tree.deadline = time.monotonic()+120
            if src['engine']=='PostgreSQL 14':
                if not hasattr(task, 'catalog'):
                    task.catalog = {}
                tree.pg_catalog_cache = task.catalog
            view = physical_preview.PhysicalView(tree,src,index)
            return view,utc_now()

    def stop_work(self, request=None):
        with self.guard:
            job = self.db_work
            if job and (request is None or job.request == request):
                job.stop.set()
                background(job.cancel)

    def table_work(self, m):
        req, live, action = m.get('requestId'),m.get('live') is True,m.get('action')
        if type(req) is not int:
            return
        def error(text):
            self.send('dbWorkError',requestId=req,message=text)
        with self.guard:
            if not self.active or not self.is_ssh:
                return error('请先连接 SSH。')
            if self.db_work:
                return error('已有数据库任务，请稍后重试。')
            if action not in ('search','export','empty','cards'):
                return error('未知的数据库操作。')
            src = None if live else self.file_source(m)
            current = self.db if live else None
            if live:
                if not current or m.get('connectionId') != current.connection_id:
                    return error('数据库连接已变更，请重新选择。')
                if not self.db_busy.acquire(blocking=False):
                    return error('请等本次数据库读取完成。')
            elif not src:
                return error('数据源已变更，请重新分析。')
            job = self.db_work = Job()
            job.request = req
            job.live = live

        def check():
            if job.stop.is_set() or not self.active or live and current is not self.db:
                raise Cancelled()
            if time.monotonic() - job.start > 900:
                raise TaskError('任务已超时，请缩小范围。')

        def progress(scanned, count):
            now = time.monotonic()
            if now - getattr(job,'last',0) > .35:
                job.last = now
                self.send('dbWorkProgress',requestId=req,scanned=scanned,count=count)

        def run():
            result = None
            message = '读取未完成。请检查表格式和权限，导出时请选择新的本地文件名。'
            snap = None
            try:
                check()
                if not live and not src.get('physical'):
                    snap = Snapshot(self.session.client,src,job)
                tables = current.catalog_tables if live else src['tables']
                digests = {}
                def stream(index):
                    check()
                    if live:
                        yield from current.stream(index,check)
                    elif snap:
                        yield from stream_table(snap,src,index,check)
                    else:
                        view,_ = self.physical(src,index,job)
                        digests[index] = view.digest
                        if index == m.get('index') and m.get('digest') and m['digest'] != view.digest:
                            raise TaskError('文件已变化，请刷新后再试。')
                        yield view.keys
                        yield from view.records(check)

                if action=='empty' and live:
                    result = dict(empty=current.empty_tables(check))
                elif action=='cards':
                    cards = []
                    for ix in m.get('indices',[])[:6]:
                        check()
                        if type(ix) is not int or not 0 <= ix < len(tables) or not tables[ix]:
                            continue
                        try:
                            if live:
                                rows = current.page(ix,0)
                            elif snap:
                                rows = page_file(snap,snap.path,src,ix,0)
                            else:
                                view,_ = self.physical(src,ix,job)
                                rows = view.page(0,check)
                            if rows.get('cols'):
                                cards.append(card_summary(ix,rows))
                        except (ValueError,OSError):
                            continue
                    check()
                    result = dict(cards=cards)
                else:
                    result = run_table_task(m,tables,stream,check,progress)
                    if action=='search':
                        for hit in result['hits']:
                            if hit['index'] in digests:
                                hit['digest']=digests[hit['index']]
            except (Halt,Exception) as exc:
                result = None
                if job.stop.is_set():
                    message='本次操作已取消。'
                elif isinstance(exc,(TaskError,LiveError)):
                    message=str(exc)
                elif isinstance(exc,(FileChanged,physical_preview.Changed)):
                    message='源文件与分析快照不同，请重新分析。'
                elif isinstance(exc,OSError):
                    message='读写失败，请确认源文件权限、磁盘空间及导出文件名。'
            finally:
                with self.guard:
                    if live:
                        self.db_busy.release()
                        if current is self.db and not current.usable():
                            self.quitdb()
                            if self.active:self.send('dbClosed',message='数据库通道已关闭，请重新连接数据库。SSH 会话仍可使用。')
                    if self.db_work is job:
                        self.db_work=None
                        if self.active:
                            if result is None:
                                error(message)
                            else:
                                self.send('dbWorkDone',requestId=req,result=result)
        background(run)

    def file_page(self,m):
        if not self.is_ssh or not self.active:return
        req=m.get('requestId')
        if type(req)!=int:return
        def error(msg):
            self.send('dbFileError',requestId=req,message=msg)
        with self.guard:
            if self.file_job:
                error('请等待当前文件页读取完成。')
                return
            result_id,index,page,n=(m.get(k) for k in ('resultId','index','page','source'))
            src=next((d.get(n) for _,rid,d in self.reports if rid==result_id and type(n)==int),None)
            if not src or type(index)!=int or not 0<=index<len(src['tables']) or type(page)!=int or not 0<=page<1000000:
                error('当前报告中没有匹配的文件、表或页。请重新分析该文件。')
                return
            if src.get('physical') and not src['tables'][index]:
                error('当前表没有可读取的物理页。')
                return
            task=self.file_job=Job()
            if m.get('refresh') or (self.snapshot and self.snapshot[0] is not src):self.snapshot=None
            cached=self.snapshot
        def run():
            result=None
            msg='无法读取此页，请核对文件格式、权限和大小。'
            try:
                if src.get('physical'):
                    msg='无法确认物理表格式、字段或读取范围。可使用只读连接核对同名表。'
                    view,captured=self.physical(src,index,task,not m.get('refresh'))
                    if m.get('digest') and not m.get('refresh') and m['digest']!=view.digest:
                        raise FileChanged()
                    def check():
                        if task.stop.is_set():raise Cancelled()
                    result=view.page(page,check)
                    result.update(capturedAt=captured,readAt=utc_now())
                    with self.guard:
                        if self.file_job is task:self.physical_view=(src,view,captured)
                else:
                    snap=cached[1] if cached else Snapshot(self.session.client,src,task)
                    snap.stop=task.stop
                    with self.guard:
                        if task is not self.file_job:return
                        self.snapshot=(src,snap)
                    result=page_file(snap,snap.path,src,index,page)
                    result.update(sourceSha256=snap.sourceSha256,capturedAt=snap.capturedAt,
                                  readAt=utc_now(),pageSize=50)
            except (FileChanged,physical_preview.Changed):
                msg='当前文件与分析时的字节不一致。请重新分析文件后查看新快照。'
            except (Halt,Exception):
                pass
            with self.guard:
                if task is not self.file_job:return
                self.file_job=None
                if result is None:error(msg)
                else:self.send('dbFileRows',requestId=req,data=result)
        background(run)
    def stop(self):
        with self.guard:
            job,self.job=self.job,None
        if job:
            job.stop.set()
            background(job.cancel)
            self.send('analysisStopped')
    def scan(self,m):
        if not self.active or not self.is_ssh:return
        try:root=normal_path(m.get('root','/'))
        except ValueError:
            self.send('analysisError',message='请选择 SFTP 中的绝对路径。')
            return
        with self.guard:
            if self.job:return
            task=self.job=Job()
        deep=bool(m.get('deep',False))
        self.send('analysisStart',root=root,deep=deep)
        def progress(message):
            if task is self.job:self.send('analysisProgress',message=message)
        def run():
            try:
                data=analyze(self.session.client,self.label,deep,root,task.stop,progress,task.opened)
                with self.guard:
                    if task is self.job:
                        self.remember(data)
                        self.send('analysisResult',report=data)
                        self.job=None
            except (Cancelled,Exception):
                with self.guard:
                    if task is self.job:
                        self.job=None
                        self.send('analysisError',message='未能完成分析。请检查 SFTP 子系统、路径和读取权限。终端可继续使用。')
        background(run)
    def database(self,m):
        if not self.active or not self.is_ssh:return
        if m['op']=='dbClose':
            self.quitdb()
            self.send('dbClosed')
            return
        if not self.db_busy.acquire(blocking=False):
            self.send('dbError',message='上一次请求尚未完成。')
            return
        connecting=m['op']=='dbConnect'
        if connecting:self.quitdb()
        gen=self.db_gen
        def run():
            db=None
            reply=None
            try:
                if connecting:
                    db=LiveDB()
                    catalog=db.connect(self.session.client,m)
                    db.connection_id=catalog['connectionId']=uuid.uuid4().hex
                    db.catalog_tables=catalog['tables']
                    with self.guard:
                        if self.active and gen==self.db_gen:
                            self.db=db
                            db=None
                            reply=('dbCatalog',dict(database=catalog))
                else:
                    current=self.db
                    if current is None:raise LiveError('请先连接数据库。')
                    page=current.page(m['index'],m['page'])
                    page['readAt']=utc_now()
                    reply=('dbRows',dict(data=page))
            except Exception as e:
                if gen==self.db_gen:
                    self.quitdb()
                    self.send('dbError',closed=True,message=str(e) if isinstance(e,LiveError) else '无法读取数据库，请确认连接、只读权限与数据库名称。')
            finally:
                m.pop('password',None)
                if db:
                    with suppress(Exception):db.close()
                # A catalog/rows event can immediately trigger another page request.
                with self.guard:
                    self.db_busy.release()
                    if reply and self.active and gen==self.db_gen:
                        self.send(reply[0],**reply[1])
        background(run)
    def handle(self,m):
        op=m['op']
        if op=='close':
            self.shutdown()
            self.session.close()
        elif op=='fileInspect':self.inspect(m)
        elif op=='fileInspectStop':self.stop_inspection(m.get('requestId'))
        elif op=='analyze':self.scan(m)
        elif op=='stopAnalysis':self.stop()
        elif op=='siteService':self.website_service(m)
        elif op=='sitePreview':self.preview_site(m)
        elif op=='siteStop':self.stop_site(True)
        elif op=='dbWork':self.table_work(m)
        elif op=='dbWorkStop':self.stop_work(m.get('requestId'))
        elif op=='dbFilePage':self.file_page(m)
        elif op=='dbFileCancel':self.release_file()
        elif op in ('dbConnect','dbPage','dbClose'):self.database(m)
        elif op in ('resize','input','ack','trust','files','stats'):self.session.handle(m)

def process(m):
    ident=m['id']
    if type(ident)!=int or not 0<ident<2**31:return
    ctx=contexts.get(ident)
    if m['op']=='start':
        if ctx:return
        ctx=contexts[ident]=Context(m)
        ctx.session.start()
    elif ctx:
        if m['op']=='close':contexts.pop(ident,None)
        ctx.handle(m)

if __name__=='__main__':
    emit({'type':'online'})
    try:
        for line in sys.stdin.buffer:
            message={}
            try:
                message=json.loads(line)
                if message.get('op')=='quit':break
                process(message)
            except Exception:
                if message.get('op')=='start':emit(dict(id=message.get('id'),type='exit',message='无法启动终端。'))
                else:emit(dict(type='toast',message='操作未完成。请检查当前连接。'))
            finally:
                message=None
                line=None
    finally:
        for ctx in list(contexts.values()):
            with suppress(Exception):
                ctx.shutdown()
                ctx.session.close()
