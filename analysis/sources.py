"""Read-only adapters for evidence volumes and local exports, without mounting them."""
import os, re, stat, functools, posixpath
from pathlib import Path
from dissect.evidence.ewf import EWF
from dissect.volume.disk import Disk
from dissect.volume.lvm import LVM2
from dissect.xfs import XFS
from dissect.extfs import ExtFS

class Tree:
    def __init__(self, fs=None, path=None):
        self.fs = fs
        self.local = path
        self.list = functools.lru_cache(maxsize=320)(self._list)
        self.errors = 0
    def node(self, name):
        if name == '/':
            return self.fs.root if self.fs else self.local
        if not name.startswith('/') or any(s in ('', '.', '..') for s in name.split('/')[1:]):
            return None
        parent, leaf = posixpath.split(name)
        return self.list(parent).get(leaf)
    def _list(self, name):
        n = self.node(name)
        if n is None: return {}
        out = {}
        try:
            for ent in n.iterdir():
                leaf = ent.filename if self.fs else ent.name
                if leaf in ('','.','..') or '/' in leaf or '\\' in leaf: continue
                if self.fs:
                    if ent.filetype not in (stat.S_IFREG,stat.S_IFDIR): continue
                else:
                    if getattr(ent.lstat(),'st_file_attributes',0) & 1024 or ent.is_symlink(): continue
                out[leaf]=ent
                if len(out) >= 35000:
                    self.errors+=1
                    break
        except Exception:
            self.errors+=1
        return out
    def files(self, folder):
        for n,ent in self.list(folder).items():
            if (stat.S_ISREG(ent.filetype) if self.fs else ent.is_file()):
                yield posixpath.join(folder,n)
    def dirs(self,folder):
        for n,ent in self.list(folder).items():
            if (stat.S_ISDIR(ent.filetype) if self.fs else ent.is_dir()):
                yield posixpath.join(folder,n)
    def isdir(self,name):
        e=self.node(name)
        return bool(e and (stat.S_ISDIR(e.filetype) if self.fs else e.is_dir()))
    def exists(self,name):
        return self.node(name) is not None
    def size(self,name):
        x = self.node(name)
        return x.size if self.fs else x.stat().st_size
    def open(self,name):
        x = self.node(name)
        if x is None: raise FileNotFoundError(name)
        if self.fs:
            if not stat.S_ISREG(x.filetype): raise ValueError('not a regular file')
            return x.open()
        if x.is_symlink() or x.resolve().parent != self.local.joinpath(*name.split('/')[1:-1]):
            raise ValueError('unexpected path')
        return x.open('rb')
    def read(self,name,size=2*1024**2):
        with self.open(name) as fp:
            return fp.read(size)
    def text(self,name,size=2*1024**2):
        return self.read(name,size).decode('utf-8-sig','replace')

def sources(path, report, *, handles=None):
    if path.is_dir():
        yield Tree(path=path),'目录','/'
        return
    if path.suffix.lower() not in ('.e01','.dd','.img','.raw'):
        yield Tree(path=path.parent),'文件','/'+path.name
        return
    if path.suffix.lower()=='.e01':
        parts = sorted([q for q in path.parent.glob(path.stem+'.*') if q.stem==path.stem and re.fullmatch(r'\.e\d\d',q.suffix,re.I) and not q.is_symlink()])
        if not parts or any(int(q.suffix[-2:])!=j+1 for j,q in enumerate(parts)):raise ValueError("分段不连续")
        # Consumers may keep several volumes after exhausting this generator.
        # A caller-owned ExitStack can close every segment after the final read.
        streams=parts if handles is None else [handles.enter_context(q.open('rb')) for q in parts]
        img=EWF(streams).open()
        report['logicalBytes']=img.size
    else:
        img=path.open('rb') if handles is None else handles.enter_context(path.open('rb'))
        report['logicalBytes']=path.stat().st_size
    def kind(fh):
        fh.seek(0); b=fh.read(2048); fh.seek(0)
        if b[:4]==b'XFSB': return 'XFS'
        if b[1080:1082]==b'\x53\xef': return 'ext'
        if b'LABELONE' in b and b'LVM2 001' in b:return 'LVM2'
        return ''
    if kind(img): todo=[('卷',img,0)]
    else:
        d=Disk(img)
        todo=[('分区 '+str(p.number),p.open(),p.offset) for p in d.partitions]
    seen=0
    for title,fh,offset in todo:
        try:
            k=kind(fh)
            if k=='LVM2' and ' / ' not in title:
                l=LVM2(fh)
                for v in l.vg.lv:
                    if v.name.lower()!='swap':
                        todo.append((title+' / LVM '+v.name,v.open(),offset))
                continue
            if k not in ('ext','XFS'):
                report['warnings'].append(title+' 未识别或不支持此文件系统')
                continue
            tree=Tree(fs=(XFS if k=='XFS' else ExtFS)(fh))
            entries=tree.list('/')
            if not entries: continue
            fmt=k if k=='XFS' else 'ext2/3/4'
            label=title+' · '+fmt
            report['volumes'].append(dict(name=label,offset=offset,size=getattr(fh,'size',0)))
            if 'grub2' in entries and 'etc' not in entries:continue
            seen+=1
            yield tree,label,'/'
            if tree.errors: report['warnings'].append(label+' · '+str(tree.errors)+' 个目录读取不完整')
        except (OSError,ValueError,RuntimeError,KeyError) as ex:
            report['warnings'].append(title+' '+type(ex).__name__)
    if seen==0:raise ValueError('没有可分析的数据卷')

