"""Validate a clean release and generate NSIS artwork and exact file lists."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import hashlib, json, mmap, os, re, sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'build/installer'
RELEASE = ROOT/'build/release'


def validate():
    app = RELEASE/'XYZ-SSH.exe'
    html = (ROOT/'build/index.html').read_bytes()
    version = json.loads((ROOT/'package.json').read_text('utf-8'))['version']
    if ('class="version">'+version+'<').encode() not in html:
        sys.exit("Version mismatch, run publish.ps1")
    with app.open('rb') as handle, mmap.mmap(handle.fileno(),0,access=mmap.ACCESS_READ) as binary:
        if binary.find(html)<0:
            sys.exit("Release does not contain the current UI")
        for tag in ('HXY_TEST_HOME','HXY_TEST_SECOND','native-result.txt','NATIVE_TEST'):
            if any(binary.find(tag.encode(codec))!=-1 for codec in ('ascii','utf-16-le')):
                sys.exit('Test program cannot be packaged')
    paths = sorted(f.relative_to(RELEASE) for f in RELEASE.rglob('*') if f.is_file())
    if sorted(map(str,paths)) != sorted((ROOT/'build/release.files').read_text('utf-8-sig').splitlines()):
        sys.exit('Release has changed since publish')
    if not (RELEASE/'XYZ-Core/XYZ-Core.exe').is_file():
        sys.exit('Core missing')
    if (RELEASE/'licenses/XYZ-SSH-AGPL-3.0-only.txt').read_bytes() != (ROOT/'LICENSE').read_bytes():
        sys.exit('Missing or mismatched project license')
    if not (RELEASE/'licenses/python-third-party.txt').is_file():
        sys.exit('Missing third-party notices, run publish.ps1')
    for p in paths:
        if (p.parts[0] not in ('XYZ-SSH.exe','XYZ-SSH 使用说明.md','licenses','XYZ-Core')
                or re.search(r'\.e\d\d$|\.lnk$|\.ssh|\.pem$|\.pfx$|\.key$|\.sqlite$|\.db$|finalshell|分析数据|^(config|analysis|report|profiles|knownhosts)\.json$',p.name,re.I)
                or re.search(r'["$\r\n]',str(p)) or len(str(p))>110):
            sys.exit('Unexpected payload path: '+str(p))
    return paths


def generate_lists(paths):
    dirs = sorted({d for path in paths for d in path.parents if d.parts},key=lambda p:(len(p.parts),str(p)))
    def save(name,lines):
        (OUT/name).write_text('\n'.join(lines)+'\n','utf-8-sig')
    save('check-folders.nsh',['!insertmacro GuardFolder "$INSTDIR\\'+str(p)+'"' for p in dirs])
    extract,byfolder = [],{}
    for p in paths:
        byfolder.setdefault(p.parent,[]).append(p)
    for folder,items in byfolder.items():
        extract.append('SetOutPath "$INSTDIR'+('\\'+str(folder) if folder.parts else '')+'"')
        extract.extend('File "${PAYLOAD}\\'+str(p)+'"' for p in items)
    save('extract.nsh',extract)
    remove = ['Delete "$INSTDIR\\'+str(p)+'"' for p in paths]
    remove += ['RMDir "$INSTDIR\\'+str(d)+'"' for d in reversed(dirs)]
    save('remove.nsh',remove)
    records=[]
    for p in paths:
        with (RELEASE/p).open('rb') as f:
            records.append(hashlib.file_digest(f,'sha256').hexdigest()+'  '+str(p))
    save('payload.sha256',records)
    print(f'Release verified, {len(paths)} files and {len(dirs)} folders')


def artwork():
    s=4
    fonts=Path(os.environ['WINDIR'])/'Fonts'
    bold=ImageFont.truetype(str(fonts/'segoeuib.ttf'),s*19)
    mono=ImageFont.truetype(str(fonts/'consola.ttf'),s*10)
    avatar=Image.open(ROOT/'assets/XYZ.png').convert('RGB')
    def badge(canvas,x,y,size):
        w=size*s
        mask=Image.new('L',(w,w))
        ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,w-1),round(w*5/24),fill=255)
        canvas.paste(avatar.resize((w,w),Image.Resampling.LANCZOS),(x*s,y*s),mask)
    panel=Image.new('RGB',(164*s,314*s),'#f5f1eb')
    pen=ImageDraw.Draw(panel)
    def line(points,color):
        pen.line([(x*s,y*s) for x,y in points],fill=color,width=s)
    for i in range(8):
        line([(0,248+i*9),(52,248+i*9),(104,196+i*9),(164,196+i*9)],'#e7ded2')
    line([(0,266),(52,266),(104,214),(164,214)],'#b9613e')
    for x,y in [(52,266),(104,214)]:
        pen.ellipse(((x-3)*s,(y-3)*s,(x+3)*s,(y+3)*s),fill='#f5f1eb',outline='#ac5532',width=s)
    badge(panel,24,48,67)
    pen.text((23*s,126*s),'XYZ-SSH',font=bold,fill='#282524')
    pen.text((24*s,157*s),'>_  WINDOWS X64',font=mono,fill='#9c4829')
    panel.resize((328,628),Image.Resampling.LANCZOS).save(OUT/'welcome.bmp')
    header=Image.new('RGB',(150*s,57*s),'white')
    badge(header,100,11,35)
    header.resize((150,57),Image.Resampling.LANCZOS).save(OUT/'header.bmp')


if __name__=='__main__':
    OUT.mkdir(exist_ok=True,parents=True)
    generate_lists(validate())
    artwork()
