"""Read a single user-selected file. Writes require a matching preview in this SSH session."""
import base64
import codecs
import contextlib
import hashlib
import posixpath
import re
import secrets
import stat
import struct
from dataclasses import dataclass, replace

LIMIT = 1024 * 1024
PREFIX = 256 * 1024
HEX_LIMIT = 4096
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')
_CONFLICT = '远程文件已变更，未写入。请保留草稿并重新读取文件。'
_ENCODINGS = (
    (codecs.BOM_UTF8, 'utf-8', 'UTF-8 BOM'),
    (codecs.BOM_UTF16_LE, 'utf-16-le', 'UTF-16 LE'),
    (codecs.BOM_UTF16_BE, 'utf-16-be', 'UTF-16 BE'),
    (b'', 'utf-8', 'UTF-8'),
    (b'', 'gb18030', 'GB18030'),
)


class EditorError(Exception):
    """Only fixed messages are passed to the UI."""


def _regular(sftp, path):
    if (not isinstance(path, str) or not path.startswith('/') or len(path) > 4096
            or path.count('/') > 64 or re.search(r'[\x00-\x1f\\]', path)):
        raise EditorError('请从远程目录中选择普通文件。')
    if path.startswith(('/proc/', '/sys/', '/dev/')):
        raise EditorError('不预览设备或虚拟系统文件。')
    current = ''
    for part in path[1:].split('/'):
        if part in ('', '.', '..'):
            raise EditorError('远程文件路径无效。')
        current += '/' + part
        attrs = sftp.lstat(current)
        expected = stat.S_ISREG if current == path else stat.S_ISDIR
        if not expected(attrs.st_mode or 0):
            raise EditorError('只支持普通文件，请勿使用符号链接。')
    if type(attrs.st_size) is not int or attrs.st_size < 0 or sftp.normalize(path) != path:
        raise EditorError('无法核对远程路径或文件大小。')
    return attrs


def _metadata(attrs):
    return attrs.st_mode, attrs.st_uid, attrs.st_gid, attrs.st_size, attrs.st_mtime


def _read(sftp, path):
    attrs = _regular(sftp, path)
    size = attrs.st_size
    n = PREFIX if size > LIMIT else size
    with sftp.open(path, 'rb') as stream:
        if sftp.normalize(path) != path:
            raise EditorError(_CONFLICT)
        data = stream.read(n if size > LIMIT else n + 1)
    if len(data) != n or _metadata(sftp.lstat(path)) != _metadata(attrs):
        raise EditorError(_CONFLICT)
    return attrs, data


def _image(data):
    # Only hand a complete, bounded bitmap to the browser. Never render markup.
    if (data.startswith(b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR') and len(data) >= 45
            and data.endswith(b'\0\0\0\0IEND\xaeB\x60\x82') and b'acTL' not in data):
        w, h = struct.unpack_from('>II', data, 16)
        mime = 'image/png'
    elif data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9'):
        i = 2
        while i + 4 <= len(data) and data[i] == 0xff:
            marker, length = struct.unpack_from('>BH', data, i + 1)
            if length < 2 or i + length + 2 > len(data) or marker in (0xda, 0xd9):
                return None
            if marker in (0xc0, 0xc1, 0xc2) and length >= 8:
                h, w = struct.unpack_from('>HH', data, i + 5)
                break
            i += length + 2
        else:
            return None
        mime = 'image/jpeg'
    else:
        return None
    return mime if 0 < w <= 8192 and 0 < h <= 8192 and w * h <= 16_000_000 else None


@dataclass(frozen=True)
class Text:
    value: str
    bom: bytes
    codec: str
    label: str
    newline: str

    def encode(self, text):
        if not isinstance(text, str) or '\r' in text or _CONTROL.search(text):
            raise EditorError('草稿含有不支持的控制字符。')
        if len(text) > LIMIT:
            raise EditorError('保存内容不能超过 1 MiB。')
        sep = {'LF': '\n', 'CRLF': '\r\n', 'CR': '\r'}[self.newline]
        try:
            data = self.bom + text.replace('\n', sep).encode(self.codec)
        except UnicodeError:
            raise EditorError('原编码无法保存这些字符，请检查草稿。') from None
        if len(data) > LIMIT:
            raise EditorError('按原编码保存后将超过 1 MiB。')
        return data


def _decode(raw, partial):
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return None
    for bom, codec, label in _ENCODINGS:
        if not raw.startswith(bom):
            continue
        data = raw[len(bom):]
        try:
            decoder = codecs.getincrementaldecoder(codec)()
            text = decoder.decode(data, final=not partial)
            if _CONTROL.search(text) or text.encode(codec) + decoder.getstate()[0] != data:
                return None
        except UnicodeError:
            if bom:
                return None
            continue
        pairs = text.count('\r\n')
        endings = [k for k, n in (('CRLF', pairs), ('CR', text.count('\r') - pairs),
                                  ('LF', text.count('\n') - pairs)) if n]
        newline = '混合' if len(endings) > 1 else endings[0] if endings else 'LF'
        return Text(text.replace('\r\n', '\n').replace('\r', '\n'), bom, codec, label, newline)
    return None


def _preview(path, attrs, data, decoded=None):
    partial = attrs.st_size != len(data)
    info = dict(path=path, size=attrs.st_size, mtime=attrs.st_mtime, truncated=partial,
                sha256='' if partial else hashlib.sha256(data).hexdigest(), editable=False,
                encoding='', newline='', text='', note='')
    mime = None if partial or decoded else _image(data)
    if mime:
        info.update(kind='image', mime=mime, data=base64.b64encode(data).decode('ascii'),
                    note='图片仅供预览。')
        return info, None
    decoded = decoded or _decode(data, partial)
    if not decoded:
        sample = data[:HEX_LIMIT]
        lines = [f'{i:08X}  {sample[i:i+16].hex(" ")}' for i in range(0, len(sample), 16)]
        info.update(kind='binary', text='\n'.join(lines), truncated=len(sample) < attrs.st_size,
                    note=f'二进制或不支持的格式，显示前 {len(sample):,} 字节。')
        return info, None
    info.update(kind='text', text=decoded.value, encoding=decoded.label, newline=decoded.newline)
    if partial:
        info['note'] = '文件超过 1 MiB，仅预览前 256 KiB，无法保存。'
    elif decoded.newline == '混合':
        info['note'] = '原文件混用了多种换行符，为保留原格式仅供预览。'
    elif attrs.st_mode & 0o7000 or not attrs.st_mode & 0o222:
        info['note'] = '文件为只读或带有特殊权限，无法安全替换。'
    else:
        info['editable'] = True
    return info, decoded


def _replace(sftp, path, attrs, original, data, stopped):
    # An exclusive sibling and a server-side atomic rename avoid truncating
    # the target on transfer failure. SFTP does not provide compare-and-swap.
    tmp = posixpath.join(posixpath.dirname(path), '.xyz-' + secrets.token_hex(16) + '.part')
    created = False
    try:
        with sftp.open(tmp, 'x+') as out:
            created = True
            out.chmod(0o600)
            current = out.stat()
            if not stat.S_ISREG(current.st_mode) or stat.S_IMODE(current.st_mode) != 0o600:
                raise EditorError('无法设置临时文件的私有权限，已停止保存。')
            out.write(data)
            out.flush()
            if (current.st_uid, current.st_gid) != (attrs.st_uid, attrs.st_gid):
                out.chown(attrs.st_uid, attrs.st_gid)
            out.chmod(stat.S_IMODE(attrs.st_mode))
        new, check = _read(sftp, tmp)
        if check != data or _metadata(new)[:3] != _metadata(attrs)[:3]:
            raise EditorError('临时文件内容、权限或属主校验失败，未替换原文件。')
        current, check = _read(sftp, path)
        if check != original or _metadata(current) != _metadata(attrs):
            raise EditorError(_CONFLICT)
        if stopped.is_set():
            raise EditorError('已取消保存。')
        try:
            sftp.posix_rename(tmp, path)
        except (AttributeError, OSError):
            raise EditorError('无法确认原子替换成功。请核对远程文件、目录权限和 SFTP 原子重命名支持。') from None
        created = False
        try:
            saved, check = _read(sftp, path)
            if check != data or _metadata(saved)[:3] != _metadata(attrs)[:3]:
                raise EditorError(_CONFLICT)
        except (OSError, EditorError):
            raise EditorError('服务器已确认替换，但写后校验失败。请保留草稿并核对远程文件。') from None
        return saved
    finally:
        if created:
            with contextlib.suppress(Exception):
                sftp.remove(tmp)


class FileEditor:
    def __init__(self):
        self.opened = {}

    def request(self, sftp, m, stopped):
        path = m.get('path')
        save = m['action'] == 'saveText'
        if save and (not isinstance(path, str) or path not in self.opened or m.get('sha256') != self.opened[path][0]):
            raise EditorError('请先打开当前会话中的文件，再编辑并保存。')
        attrs, raw = _read(sftp, path)
        if save:
            digest, metadata, source = self.opened[path]
            if _metadata(attrs) != metadata or hashlib.sha256(raw).hexdigest() != digest:
                raise EditorError(_CONFLICT)
            data = source.encode(m.get('text'))
            if raw != data:
                attrs = _replace(sftp, path, attrs, raw, data, stopped)
            # Keep the original encoding and line ending even if an intermediate
            # edit contains only ASCII, one line, or no text at all.
            info, text = _preview(path, attrs, data, replace(source, value=m['text']))
            info.update(saved=True, message='已保存远程文件。')
        else:
            info, text = _preview(path, attrs, raw)
        self.opened.pop(path, None)
        if info['editable']:
            self.opened[path] = (info['sha256'], _metadata(attrs), replace(text, value=''))
            if len(self.opened) > 64:
                self.opened.pop(next(iter(self.opened)))
        return info
