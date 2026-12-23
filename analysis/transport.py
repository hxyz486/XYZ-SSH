"""XYZ-SSH session transport. One owner per terminal, independent SFTP/metrics channels."""
import base64
import contextlib
import io
import ipaddress
import os
from pathlib import Path
import posixpath
import queue
import re
import secrets
import signal
import socket
import stat
import tempfile
import threading
import time

import paramiko

from file_editor import EditorError, FileEditor


class UserError(Exception):
    """Only fixed, locally supplied error messages may be shown in the UI."""


def _thread(fn, *args):
    thread = threading.Thread(target=fn, args=args, daemon=True)
    thread.start()
    return thread


def _hostname(text):
    host = text.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        if "%" not in host:
            return ipaddress.ip_address(host).compressed
    except ValueError:
        with contextlib.suppress(UnicodeError):
            host = host.rstrip(".").encode("idna").decode("ascii").lower()
            if re.fullmatch(r"[a-z0-9_][a-z0-9._-]{0,252}", host):
                return host
    raise UserError("主机地址格式无效。")


def _local(path):
    path = Path(path or "")
    if not path.is_absolute() or (os.name == "nt" and (
        not re.fullmatch("[a-zA-Z]:", path.drive) or ":" in str(path)[2:] or path.is_reserved()
    )):
        raise UserError("请选择本机文件的完整路径。")
    return path


def _private_key(path, password):
    # Parse only this file. Paramiko's key_filename/from_path may also load
    # an adjacent certificate or substitute a different private key path.
    try:
        file = _local(path)
        if not file.is_file() or file.stat().st_size > 1024 * 1024:
            raise UserError("请选择有效的 SSH 私钥文件。")
        raw = file.read_text(encoding="ascii")
    except (OSError, UnicodeError):
        raise UserError("无法读取私钥，请检查文件和访问权限。") from None
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(raw), password=password or None)
        except (paramiko.SSHException, ValueError, TypeError, IndexError):
            continue
    raise UserError("无法加载私钥，请核对私钥口令和文件格式。")


class _SelectedAuth:
    """Explicit auth_strategy for Paramiko 4.0, invoked only after host validation."""
    def __init__(self, session):
        self.session = session

    def authenticate(self, transport):
        session = self.session
        if session.stopped.is_set():
            raise UserError("连接已取消。")
        password, session._password = session._password, None
        user = session.profile["user"]
        key = session.profile.get("key")
        try:
            if key:
                pkey = _private_key(key, password)
                if session.stopped.is_set():
                    raise UserError("连接已取消。")
                transport.auth_publickey(user, pkey)
            else:
                transport.auth_password(user, password, fallback=False)
            if not transport.is_authenticated():
                raise UserError("服务器要求额外认证，本次连接未完成。")
        finally:
            # Paramiko keeps the last AuthHandler for the transport lifetime.
            handler = transport.auth_handler
            if handler:
                handler.password = handler.private_key = None


_hosts_lock = threading.Lock()


@contextlib.contextmanager
def _host_store():
    """Serialize known_hosts updates, including between Windows app instances."""
    try:
        root = Path(os.environ["LOCALAPPDATA"]) / "XYZ-SSH"
        root.mkdir(parents=True, exist_ok=True)
        with _hosts_lock, (root / "known_hosts.lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            yield root / "known_hosts"
    except (KeyError, OSError, UnicodeError):
        raise UserError("无法读写本机 XYZ-SSH 主机指纹文件，已停止登录。") from None


def _known(address, key, add=False):
    with _host_store() as path:
        records = path.read_text(encoding="utf-8") if path.exists() else ""
        found = False
        for line in records.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            if len(fields) < 3:
                raise UserError("本机主机指纹文件格式异常，已停止登录。")
            if address not in fields[0].split(","):
                continue
            if fields[1:3] != [key.get_name(), key.get_base64()]:
                raise UserError("服务器主机指纹已变更，已阻止登录。请通过可信渠道核实服务器身份。")
            found = True
        if found or not add:
            return found
        temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
        try:
            with temp:
                temp.write(records.rstrip("\n") + ("\n" if records else ""))
                temp.write(f"{address} {key.get_name()} {key.get_base64()}\n")
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return True


class _VerifyHost(paramiko.MissingHostKeyPolicy):
    def __init__(self, session):
        self.session = session

    def missing_host_key(self, client, hostname, key):
        # The saved password is bound to the server that accepted it, even if
        # known_hosts was subsequently removed or replaced.
        if self.session.saved_host_key and self.session.saved_host_key != key.fingerprint:
            raise UserError("主机指纹与保存密码时不符，未发送密码。请先核实服务器身份。")
        if _known(hostname, key):
            return
        session = self.session
        session._asking = True
        try:
            session._emit("trust", address=hostname, alg=key.get_name(), fp=key.fingerprint)
            if not session._trust.wait(120):
                raise UserError("等待核对服务器指纹超时，请重新连接。")
            if not session._accepted or session.stopped.is_set():
                raise UserError("连接已取消。")
            # Recheck under the same lock used to append, in case another
            # tab accepted a different host key while this prompt was open.
            _known(hostname, key, add=True)
        finally:
            session._asking = False


# The UI explicitly requests each sample. No shell interpolation of user input.
_METRICS = r"""LC_ALL=C; export LC_ALL
awk '/^cpu / {for(i=2;i<=9;i++) t+=$i; printf "%.0f %.0f ",t,$5+$6; exit}' /proc/stat
awk '/^MemTotal:/ {t=$2} /^MemAvailable:/ {a=$2} /^(MemFree|Buffers|Cached):/ {f+=$2}
END {printf "%.0f %.0f ",t,a?a:f}' /proc/meminfo
df -Pk / | awk 'END {printf "%.0f %.0f ",$2,$3}'
awk -F: 'NR>2 && $1 !~ /^[ \t]*lo$/ {gsub(/^[ \t]+/,"",$2);split($2,b,/[\t ]+/);r+=b[1];s+=b[9]}
END {printf "%.0f %.0f ",r,s}' /proc/net/dev
awk '{printf "%.0f\n",$1}' /proc/uptime"""


def _metrics(client):
    with client.get_transport().open_session(timeout=8) as chan:
        # Bound even the period waiting for SSH_MSG_CHANNEL_SUCCESS.
        timer = threading.Timer(10, chan.close)
        timer.daemon = True
        timer.start()
        try:
            chan.settimeout(8)
            chan.exec_command(_METRICS)
            data = b""
            while len(data) <= 512:
                chunk = chan.recv(513)
                if not chunk:
                    break
                data += chunk
            values = data.split()
            if len(values) != 9 or not all(v.isdigit() and len(v) <= 20 for v in values):
                return None
            nums = list(map(int, values))
            if not nums[0] or not nums[2] or not nums[4] or nums[1] > nums[0] or nums[3] > nums[2]:
                return None
            return nums
        finally:
            timer.cancel()


@contextlib.contextmanager
def _sftp_session(client):
    # Channel.settimeout governs reads, but not invoke_subsystem's SSH reply.
    with client.get_transport().open_session(timeout=12) as channel:
        channel.settimeout(30)
        timer = threading.Timer(15, channel.close)
        timer.daemon = True
        timer.start()
        try:
            channel.invoke_subsystem("sftp")
            sftp = paramiko.SFTPClient(channel)
        finally:
            timer.cancel()
        with sftp:
            yield sftp


def _name(name):
    if not name or name in (".", "..") or "/" in name or "\x00" in name or "\\" in name:
        raise UserError("请填写单个文件名，不能包含路径。")
    return name


def _listing(sftp, directory):
    path = sftp.normalize(directory)
    items = []
    for attrs in sftp.listdir_iter(path, read_aheads=4):
        if len(items) == 10000:
            return dict(path=path, items=items, message="目录较大，仅显示前 10000 个项目。")
        if "/" in attrs.filename or "\x00" in attrs.filename:
            continue
        mode = attrs.st_mode or 0
        items.append(dict(name=attrs.filename, dir=stat.S_ISDIR(mode), link=stat.S_ISLNK(mode),
                          mode=stat.filemode(mode) if mode else "", size=attrs.st_size,
                          mtime=attrs.st_mtime))
    return dict(path=path, items=items)


def _unused(sftp, path):
    try:
        sftp.lstat(path)
    except FileNotFoundError:
        return
    raise UserError("远程已有同名项目，请选择其他名称。")


def _file_error(exc):
    if isinstance(exc, (UserError, EditorError)):
        return str(exc)
    if isinstance(exc, FileExistsError):
        return "已有同名文件，请选择其他名称。"
    if isinstance(exc, FileNotFoundError):
        return "文件或目录不存在。"
    if isinstance(exc, PermissionError):
        return "没有访问文件或目录的权限。"
    if isinstance(exc, TimeoutError):
        return "文件操作超时，请检查连接后刷新目录。"
    return "文件操作失败，请检查 SFTP 支持、空间、路径和访问权限。"


def _error(exc):
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, paramiko.AuthenticationException):
        return "SSH 身份认证失败，请核对用户名和所选认证方式。"
    if isinstance(exc, socket.gaierror):
        return "无法解析主机地址。"
    if isinstance(exc, TimeoutError):
        return "连接超时，请检查主机和端口。"
    if isinstance(exc, (paramiko.ssh_exception.NoValidConnectionsError, ConnectionRefusedError)):
        return "无法连接服务器，请检查 SSH 服务和端口。"
    return "无法建立或继续会话，请检查连接和终端服务。"


class Session:
    """Public bridge API. start, handle and close never wait for network I/O."""
    def __init__(self, m, emit):
        self.id, self.shell = m["id"], m["shell"]
        profile = m.get("profile") or {}
        self.profile = {k: profile.get(k, "") for k in ("host", "port", "user", "key")}
        self._password = m.get("password") or ""
        self.saved_host_key = m.get("savedHostKey") or ""
        self._send = emit
        self._size = self._dimensions(m)
        self._pending = set()
        self._editor = FileEditor()
        self._inputs = queue.Queue(maxsize=2048)
        self._window = threading.BoundedSemaphore(12)
        self._wake = threading.Event()
        self._trust = threading.Event()
        self.stopped = threading.Event()
        self._asking = self._accepted = self.ready = False
        self.client = self._local_pty = self._channel = self._thread = None

    @staticmethod
    def _dimensions(m):
        return (max(2, min(1000, int(m.get("cols", 80)))),
                max(2, min(500, int(m.get("rows", 24)))))

    def _emit(self, event, **fields):
        if not self.stopped.is_set() or event == "exit":
            self._send(dict(type=event, id=self.id, **fields))

    def start(self):
        if self._thread is None and not self.stopped.is_set():
            self._thread = _thread(self._run)

    def handle(self, m):
        op = m.get("op")
        if op == "close":
            self.close()
        elif self.stopped.is_set():
            return
        elif op == "trust" and self._asking and not self._trust.is_set():
            self._accepted = m.get("accept") is True
            self._trust.set()
        elif op == "resize":
            self._size = self._dimensions(m)
            self._wake.set()
        elif op == "ack":
            with contextlib.suppress(ValueError):
                self._window.release()
            self._wake.set()
        elif op == "input" and self.ready:
            text = m.get("data")
            if isinstance(text, str) and text:
                try:
                    self._inputs.put_nowait(text)
                    self._wake.set()
                except queue.Full:
                    self._emit("toast", message="终端输入积压，已暂停接收，请稍后重试。")
        elif op in ("files", "stats") and self.ready and self.client and op not in self._pending:
            self._pending.add(op)
            _thread(self._request, op, dict(m))

    def close(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        self._trust.set()
        self._wake.set()
        self._password = None
        if self.client and not self.ready:
            # A pending invoke_shell may be waiting for a remote response.
            _thread(self.client.close)

    def _connect(self):
        if self.shell in ("cmd", "ps"):
            import winpty
            system = Path(os.environ["SystemRoot"]) / "System32"
            if self.shell == "cmd":
                exe, args = system / "cmd.exe", " /d"
            else:
                exe, args = system / "WindowsPowerShell/v1.0/powershell.exe", " -NoLogo -NoProfile"
            self._applied = self._size
            pty = self._local_pty = winpty.PTY(*self._applied)
            if not pty.spawn(str(exe), cmdline=args, cwd=str(Path.home())):
                raise UserError("无法启动本机终端。")
            return
        if self.shell != "ssh":
            raise UserError("不支持的终端类型。")
        host = _hostname(self.profile["host"])
        port = int(self.profile["port"] or 22)
        if not 0 < port < 65536 or not self.profile["user"].strip():
            raise UserError("请填写用户名和有效的端口。")
        if not self.profile["key"] and not self._password:
            raise UserError("请输入本次连接的密码或选择私钥。")
        client = self.client = paramiko.SSHClient()
        client.set_missing_host_key_policy(_VerifyHost(self))
        client.connect(host, port=port, username=self.profile["user"], auth_strategy=_SelectedAuth(self),
                       look_for_keys=False, allow_agent=False, timeout=12, banner_timeout=12,
                       auth_timeout=20, channel_timeout=15)
        if self.stopped.is_set():
            return
        client.get_transport().set_keepalive(30)
        cols, rows = self._applied = self._size
        self._channel = client.invoke_shell(term="xterm-256color", width=cols, height=rows)
        self._channel.settimeout(8)

    def _run(self):
        message = "会话已结束。"
        try:
            self._connect()
            self._password = None
            if self.stopped.is_set():
                return
            self.ready = True
            if self.shell=="ssh":
                host_key=self.client.get_transport().get_remote_server_key()
                self._emit("ready",hostFingerprint=host_key.fingerprint,hostAlgorithm=host_key.get_name())
            else:
                self._emit("ready")
            self._terminal()
        except Exception as exc:
            if not self.stopped.is_set():
                message = _error(exc) if self.shell == "ssh" else "本机终端启动或运行失败，请检查终端组件。"
        finally:
            self.ready = False
            self._password = None
            self.stopped.set()
            with contextlib.suppress(Exception):
                if self.client:
                    self.client.close()
                elif self._local_pty and self._local_pty.isalive():
                    os.kill(self._local_pty.pid, signal.SIGTERM)
                    # TerminateProcess returns before Windows releases the
                    # process's working directory and inherited handles.
                    deadline = time.monotonic() + 1.5
                    while self._local_pty.isalive() and time.monotonic() < deadline:
                        time.sleep(0.01)
            self._local_pty = self._channel = None
            self._emit("exit", message=message)

    def _terminal(self):
        channel, pty = self._channel, self._local_pty
        pending = ""
        offset = 0
        while not self.stopped.is_set():
            self._wake.clear()
            if self._applied != self._size:
                cols, rows = self._applied = self._size
                if channel:
                    channel.resize_pty(width=cols, height=rows)
                else:
                    pty.set_size(cols, rows)
            # Alternate sending and draining output so a large echoed paste
            # cannot fill both ends of the SSH channel at the same time.
            for _ in range(8):
                if channel and not channel.send_ready():
                    break
                if offset == len(pending):
                    try:
                        pending, offset = self._inputs.get_nowait(), 0
                    except queue.Empty:
                        break
                text = pending[offset:offset + 2048]
                offset += len(text)
                if channel:
                    channel.sendall(text.encode("utf-8", "replace"))
                else:
                    pty.write(text)
                if offset == len(pending):
                    pending, offset = "", 0
                else:
                    break
            if self._window.acquire(blocking=False):
                buf = b""
                if channel:
                    if channel.recv_ready():
                        buf = channel.recv(32768)
                    elif channel.recv_stderr_ready():
                        buf = channel.recv_stderr(32768)
                    elif channel.closed or channel.eof_received or channel.exit_status_ready():
                        return
                else:
                    try:
                        buf = pty.read(blocking=False).encode("utf-8", "replace")
                    except Exception:
                        if not pty.isalive():
                            return
                        raise
                    if not buf and not pty.isalive():
                        return
                if buf:
                    self._emit("output", data=base64.b64encode(buf).decode("ascii"))
                    continue
                self._window.release()
            if (not pending and self._inputs.empty()) or (channel and not channel.send_ready()):
                self._wake.wait(0.016)

    def _request(self, op, m):
        try:
            if op == "stats":
                kind, fields = "stats", {"data": _metrics(self.client)}
            else:
                with _sftp_session(self.client) as sftp:
                    kind, fields = self._files(sftp, m)
        except Exception as exc:
            if op == "stats":
                kind, fields = "stats", {"data": None}
            else:
                kind, fields = "fileError", {"message": _file_error(exc)}
        finally:
            self._pending.discard(op)
        self._emit(kind, **fields)

    def _files(self, sftp, m):
        action, path = m.get("action"), m.get("path") or "."
        if "\x00" in path or self.stopped.is_set():
            raise UserError("文件操作已取消。")
        if action == "list":
            return "listing", _listing(sftp, path)
        if action in ("preview", "saveText"):
            return "filePreview", self._editor.request(sftp, m, self.stopped)
        if action in ("upload", "download"):
            local = _local(m.get("localPath"))
            if action == "download":
                self._download(sftp, path, local)
                return "fileDone", {"message": "下载完成。"}
            self._upload(sftp, path, local)
            directory, message = path, "上传完成。"
        elif action == "mkdir":
            sftp.mkdir(posixpath.join(path, _name(m.get("name"))))
            directory, message = path, "目录已创建。"
        elif action in ("rename", "delete", "rmdir"):
            directory, old = posixpath.split(path)
            _name(old)
            if action == "rename":
                new = posixpath.join(directory, _name(m.get("name")))
                _unused(sftp, new)
                sftp.rename(path, new)
                message = "重命名完成。"
            elif action == "delete":
                sftp.remove(path)
                message = "文件已删除。"
            else:
                sftp.rmdir(path)
                message = "空目录已删除。"
        else:
            raise UserError("不支持的文件操作。")
        try:
            result = _listing(sftp, directory or ".")
        except Exception:
            return "fileDone", {"message": message + "请手动刷新目录。"}
        result.setdefault("message", message)
        return "fileDone", result

    def _copy(self, source, destination, total):
        if not isinstance(total, int) or total < 0:
            raise UserError("无法确定文件大小。")
        done = 0
        self._emit("progress", done=0, total=total)
        last = time.monotonic()
        while done < total:
            if self.stopped.is_set():
                raise UserError("传输已取消。")
            data = source.read(min(128 * 1024, total - done))
            if not data:
                raise UserError("传输期间文件长度发生变化。")
            destination.write(data)
            done += len(data)
            now = time.monotonic()
            if now - last > 0.15 or done == total:
                self._emit("progress", done=done, total=total)
                last = now
        if self.stopped.is_set():
            raise UserError("传输已取消。")

    def _upload(self, sftp, directory, local):
        if not local.is_file():
            raise UserError("请选择要上传的本机文件。")
        dest = posixpath.join(directory, _name(local.name))
        _unused(sftp, dest)
        temp = posixpath.join(directory, ".xyz-" + secrets.token_hex(12) + ".part")
        created = False
        try:
            with local.open("rb") as src, sftp.open(temp, "x+") as out:
                created = True
                self._copy(src, out, os.fstat(src.fileno()).st_size)
            _unused(sftp, dest)
            # Standard SFTP rename is no-replace. Never use posix_rename.
            sftp.rename(temp, dest)
            created = False
        finally:
            if created:
                with contextlib.suppress(Exception):
                    sftp.remove(temp)

    def _download(self, sftp, remote, dest):
        if dest.exists():
            raise FileExistsError
        attrs = sftp.stat(remote)
        if not stat.S_ISREG(attrs.st_mode or 0):
            raise UserError("只能下载普通文件。")
        with sftp.open(remote, "rb") as src:
            tmp = tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".xyz-", suffix=".part",
                                              delete=False)
            try:
                with tmp:
                    self._copy(src, tmp, attrs.st_size)
                if os.name == "nt":
                    os.rename(tmp.name, dest)
                else:
                    os.link(tmp.name, dest)
            finally:
                Path(tmp.name).unlink(missing_ok=True)

