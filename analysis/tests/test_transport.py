"""Run with python -m unittest discover -s analysis/tests -p test_transport.py.

Every SSH connection terminates at the temporary loopback fixture below. Its shell
echoes arbitrary test bytes without evaluating them. SFTP is confined to temp.
"""
import base64
import codecs
import contextlib
import hashlib
import os
from pathlib import Path
import queue
import secrets
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import paramiko as ssh

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from transport import Session, _METRICS


def checked(fn):
    def mapped(*args):
        try:
            return fn(*args)
        except OSError as exc:
            return ssh.SFTPServer.convert_errno(exc.errno)
    return mapped


class TempHandle(ssh.SFTPHandle):
    """Store POSIX ownership and permission bits even on a Windows test host."""
    def __init__(self, server, path, flags):
        super().__init__(flags)
        self.server = server
        self.path = path

    @checked
    def stat(self):
        return self.server.attrs(self.path)

    @checked
    def chattr(self, attr):
        current = self.stat()
        for name in ('st_mode', 'st_uid', 'st_gid'):
            value = getattr(attr, name)
            if value is not None:
                setattr(current, name, stat.S_IFREG | value if name == 'st_mode' else value)
        self.server.modes[self.path] = current.st_mode, current.st_uid, current.st_gid
        return ssh.SFTP_OK


class TempSFTP(ssh.SFTPServerInterface):
    def __init__(self, server):
        super().__init__(server)
        self.root = server.lab.root.resolve()
        self.modes = server.lab.modes

    def attrs(self, path):
        attrs = ssh.SFTPAttributes.from_stat(path.stat())
        if path in self.modes:
            attrs.st_mode, attrs.st_uid, attrs.st_gid = self.modes[path]
        return attrs

    def path(self, remote):
        dest = (self.root / self.canonicalize(remote).lstrip("/")).resolve()
        if not dest.is_relative_to(self.root):
            raise PermissionError
        return dest

    @checked
    def list_folder(self, path):
        return [ssh.SFTPAttributes.from_stat(p.stat(), p.name) for p in self.path(path).iterdir()]

    @checked
    def stat(self, path):
        return self.attrs(self.path(path))

    lstat = stat

    @checked
    def open(self, path, flags, attr):
        handle = TempHandle(self, self.path(path), flags)
        if flags & os.O_CREAT:
            if not flags & os.O_EXCL or flags & os.O_TRUNC:
                return ssh.SFTP_PERMISSION_DENIED
            handle.writefile = self.path(path).open("xb")
        else:
            handle.readfile = self.path(path).open("rb")
        return handle

    @checked
    def mkdir(self, path, attr):
        self.path(path).mkdir()
        return ssh.SFTP_OK

    @checked
    def rmdir(self, path):
        self.path(path).rmdir()
        return ssh.SFTP_OK

    @checked
    def rename(self, old, new):
        if self.path(new).exists():
            return ssh.SFTP_FAILURE
        self.path(old).rename(self.path(new))
        return ssh.SFTP_OK

    @checked
    def posix_rename(self, old, new):
        src, dst = self.path(old), self.path(new)
        src.replace(dst)
        self.modes[dst] = self.modes.pop(src)
        return ssh.SFTP_OK

    @checked
    def remove(self, path):
        self.path(path).unlink()
        self.modes.pop(self.path(path), None)
        return ssh.SFTP_OK


class TestServer(ssh.ServerInterface):
    __test__ = False

    def __init__(self, lab):
        self.lab = lab

    def get_allowed_auths(self, username):
        return "password,publickey"

    def check_auth_password(self, username, password):
        self.lab.auth.append("password")
        ok = username == "fixture" and password == self.lab.password
        return ssh.AUTH_SUCCESSFUL if ok else ssh.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        self.lab.auth.append("publickey")
        ok = username == "fixture" and key == self.lab.clientkey
        return ssh.AUTH_SUCCESSFUL if ok else ssh.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return ssh.OPEN_SUCCEEDED if kind == "session" else ssh.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, channel, term, width, height, *args):
        self.lab.dimensions = (width, height)
        return term == b"xterm-256color"

    def check_channel_window_change_request(self, channel, width, height, *args):
        self.lab.dimensions = (width, height)
        return True

    def check_channel_shell_request(self, channel):
        def echo():
            with contextlib.suppress(EOFError, OSError):
                channel.sendall("终端就绪".encode())
                while data := channel.recv(32768):
                    channel.sendall(data)
        threading.Thread(target=echo, daemon=True).start()
        return True

    def check_channel_exec_request(self, channel, command):
        if command != _METRICS.encode():
            return False

        def sample():
            channel.sendall(self.lab.sample)
            channel.send_exit_status(0)
            channel.shutdown_write()

        threading.Thread(target=sample, daemon=True).start()
        return True


class Lab:
    def __init__(self, root):
        self.root, self.auth, self.clients = root, [], []
        self.modes = {}
        self.root.mkdir()
        self.sample = b"900 400 2000 1000 10000 8800 1001 202 3603\n"
        self.password = secrets.token_urlsafe(24)
        self.key, self.clientkey = ssh.ECDSAKey.generate(), ssh.RSAKey.generate(2048)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen()
        self.done = threading.Event()
        self.listener = threading.Thread(target=self.listen, daemon=True)
        self.listener.start()

    def listen(self):
        while not self.done.is_set():
            try:
                endpoint, _ = self.sock.accept()
            except OSError:
                return
            transport = ssh.Transport(endpoint)
            self.clients.append(transport)
            transport.add_server_key(self.key)
            transport.set_subsystem_handler("sftp", ssh.SFTPServer, TempSFTP)
            transport.start_server(event=threading.Event(), server=TestServer(self))

    def close(self):
        self.done.set()
        self.sock.close()
        self.listener.join(2)
        for client in self.clients:
            client.close()


class TransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.known = self.home / "XYZ-SSH" / "known_hosts"
        env = patch.dict(os.environ, LOCALAPPDATA=temp.name, APPDATA=temp.name, USERPROFILE=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.lab = Lab(self.home / "sftp")
        self.addCleanup(self.lab.close)

    def start(self, shell="ssh", password=None, key="", saved_host_key=""):
        self.events = events = queue.Queue()
        self.received = received = []

        def callback(msg):
            received.append(msg)
            events.put(msg)

        m = dict(id=31, op="start", shell=shell, password=self.lab.password if password is None else password,
                 profile=dict(host="127.0.0.1", port=self.lab.port, user="fixture", key=key),
                 cols=91, rows=28, savedHostKey=saved_host_key)
        self.session = Session(m, callback)
        self.session.start()
        self.addCleanup(self.session._thread.join, 3)
        self.addCleanup(self.session.close)

    def send(self, op, **kw):
        self.session.handle(dict(op=op, id=31, **kw))

    def wait(self, *types):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            try:
                msg = self.events.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                break
            self.assertEqual(msg["id"], 31)
            kind = msg["type"]
            if kind == "output":
                self.send("ack")
            if kind in types:
                return msg
            if kind in ("fileError", "exit", "trust"):
                self.fail(f"unexpected {kind}: {msg.get('message')}")
        self.fail(f"timeout waiting for {types}")

    def connected(self):
        self.start()
        prompt = self.wait("trust")
        self.assertEqual(prompt["fp"], self.lab.key.fingerprint)
        self.assertEqual(prompt["address"], f"[127.0.0.1]:{self.lab.port}")
        self.assertEqual(self.lab.auth, [])
        self.send("trust", accept=True)
        self.wait("ready")

    def close(self):
        self.send("close")
        self.session.close()
        self.wait("exit")
        self.assertNotIn(self.lab.password, str(self.received))
        self.assertIsNone(self.session._password)

    def test_password_trust_echo_resize_reconnect_and_change(self):
        self.connected()
        self.assertTrue(self.session.client.get_transport().is_authenticated())
        self.assertEqual(self.lab.auth, ["password"])
        self.assertEqual(self.lab.dimensions, (91, 28))
        self.assertNotIn(self.lab.password, self.known.read_text())
        self.assertEqual(base64.b64decode(self.wait("output")["data"]).decode(), "终端就绪")
        self.send("resize", cols=126, rows=45)
        self.send("input", data="仅读写回声\r")
        self.assertEqual(base64.b64decode(self.wait("output")["data"]).decode(), "仅读写回声\r")
        self.assertEqual(self.lab.dimensions, (126, 45))
        self.close()
        self.start()
        self.wait("ready")
        self.close()
        self.lab.key = ssh.ECDSAKey.generate()
        self.start()
        self.assertIn("指纹已变更", self.wait("exit")["message"])
        self.assertEqual(self.lab.auth, ["password", "password"])

    def test_saved_password_requires_matching_pin_even_after_known_hosts_reset(self):
        pin=self.lab.key.fingerprint
        self.connected()
        self.close()
        self.start(saved_host_key=pin)
        self.wait("ready")
        self.close()
        self.known.unlink()
        self.lab.key=ssh.ECDSAKey.generate()
        self.start(saved_host_key=pin)
        self.assertIn("未发送密码", self.wait("exit")["message"])
        self.assertEqual(self.lab.auth,["password","password"])

    def test_declined_and_cancelled(self):
        self.start()
        self.wait("trust")
        self.send("trust", accept=False)
        self.wait("exit")
        self.start()
        self.wait("trust")
        self.close()
        self.assertEqual(self.lab.auth, [])
        self.assertFalse(self.known.exists())

    def test_prompt_race_rechecks_before_saving(self):
        self.start()
        self.wait("trust")
        old, old_events = self.session, self.events
        self.lab.key = ssh.ECDSAKey.generate()
        self.connected()
        old.handle({"op": "trust", "id": 31, "accept": True})
        rejected = old_events.get(timeout=5)
        self.assertEqual(rejected["type"], "exit")
        self.assertIn("指纹已变更", rejected["message"])
        self.assertEqual(self.lab.auth, ["password"])
        self.assertIn(self.lab.key.get_base64(), self.known.read_text())
        self.close()

    def test_large_paste_data_order_and_ack(self):
        self.connected()
        self.wait("output")
        text = "本地回环🌈" * 20000
        self.send("input", data=text)
        self.send("input", data="结束")
        expected = (text + "结束").encode()
        result = bytearray()
        while len(result) < len(expected):
            result.extend(base64.b64decode(self.wait("output")["data"]))
        self.assertEqual(result, expected)
        self.close()

    def test_explicit_key_no_password_fallback(self):
        path = self.home / "临时密钥"
        unlock = secrets.token_urlsafe(14)
        self.lab.clientkey.write_private_key_file(str(path), password=unlock)
        self.start(password=unlock, key=str(path))
        self.wait("trust")
        self.send("trust", accept=True)
        self.wait("ready")
        self.assertNotIn(unlock, str(self.received))
        self.close()
        self.start(password=self.lab.password, key=str(path))
        self.wait("exit")
        self.assertEqual(self.lab.auth, ["publickey"])

    def test_metrics_and_sftp(self):
        self.connected()
        self.wait("output")
        self.send("stats")
        self.assertEqual(self.wait("stats")["data"], list(map(int, self.lab.sample.split())))
        self.lab.sample = b"not metrics"
        self.send("stats")
        self.assertIsNone(self.wait("stats")["data"])
        self.send("files", action="list", path=".")
        self.assertEqual(self.wait("listing")["path"], "/")
        self.send("files", action="mkdir", path="/", name="子目录")
        self.assertTrue(self.wait("fileDone")["items"][0]["dir"])
        self.send("files", action="mkdir", path="/", name="../outside")
        self.wait("fileError")
        data = os.urandom(300001)
        send = self.home / "数据.bin"
        send.write_bytes(data)
        self.send("files", action="upload", path="/子目录", localPath=str(send))
        self.wait("progress")
        listing = self.wait("fileDone")
        self.assertEqual(listing["items"][0]["size"], len(data))
        send.write_bytes(b"keep previous")
        self.send("files", action="upload", path="/子目录", localPath=str(send))
        self.wait("fileError")
        self.send("files", action="rename", path="/子目录/数据.bin", name="new.bin")
        self.wait("fileDone")
        dest = self.home / "copy.bin"
        self.send("files", action="download", path="/子目录/new.bin", localPath=str(dest))
        self.wait("fileDone")
        self.assertEqual(dest.read_bytes(), data)
        self.send("files", action="download", path="/子目录/new.bin", localPath=str(send))
        self.wait("fileError")
        self.assertEqual(send.read_bytes(), b"keep previous")
        self.send("files", action="rmdir", path="/子目录")
        self.wait("fileError")
        self.send("files", action="delete", path="/子目录/new.bin")
        self.assertEqual(self.wait("fileDone")["items"], [])
        self.send("files", action="rmdir", path="/子目录")
        self.assertEqual(self.wait("fileDone")["items"], [])
        self.send("input", data="终端仍可用")
        self.assertEqual(base64.b64decode(self.wait("output")["data"]).decode(), "终端仍可用")
        self.close()

    def test_editor_round_trip(self):
        self.connected()
        folder = self.lab.root / '示例'
        folder.mkdir()
        target = folder / '说明.txt'
        path = '/示例/说明.txt'
        permissions = (stat.S_IFREG | 0o640, 501, 502)
        self.lab.modes[target] = permissions
        for codec, bom, encoding, line in [
            ('utf8', b'', 'UTF-8', '\n'), ('utf8', codecs.BOM_UTF8, 'UTF-8 BOM', '\r\n'),
            ('utf-16-le', codecs.BOM_UTF16_LE, 'UTF-16 LE', '\r'),
            ('utf-16-be', codecs.BOM_UTF16_BE, 'UTF-16 BE', '\r\n'),
            ('gb18030', b'', 'GB18030', '\r\n'),
        ]:
            with self.subTest(encoding=encoding):
                content = bom + ('行一' + line + '行二').encode(codec)
                target.write_bytes(content)
                self.send('files', action='preview', path=path)
                view = self.wait('filePreview')
                self.assertTrue(view['editable'])
                self.assertEqual(view['kind'], 'text')
                self.assertEqual(view['encoding'], encoding)
                self.assertEqual(view['text'], '行一\n行二')
                self.assertEqual(view['sha256'], hashlib.sha256(content).hexdigest())
                self.assertEqual(target.read_bytes(), content)
                for text in ('测试修改\n第二行', '', 'ascii', '继续改\n'):
                    self.send('files', action='saveText', path=path, sha256=view['sha256'], text=text)
                    view = self.wait('filePreview')
                    self.assertTrue(view['saved'])
                    self.assertEqual(view['encoding'], encoding)
                    self.assertEqual(view['text'], text)
                    expected = bom + text.replace('\n', line).encode(codec)
                    self.assertEqual(target.read_bytes(), expected)
                    self.assertEqual(view['sha256'], hashlib.sha256(expected).hexdigest())
                    self.assertEqual(view['size'], len(expected))
                    self.assertEqual(self.lab.modes[target], permissions)
                    self.assertEqual(list(folder.iterdir()), [target])
        self.close()

    def test_editor_stale_and_failed_saves(self):
        self.connected()
        path = '/example.txt'
        target = self.lab.root / 'example.txt'
        target.write_bytes(b'old')
        save = dict(action='saveText', path=path, sha256=hashlib.sha256(b'old').hexdigest(), text='new')
        self.send('files', **save)
        self.assertIn('先打开', self.wait('fileError')['message'])
        self.send('files', action='preview', path=path)
        view = self.wait('filePreview')
        self.send('files', **dict(save, sha256='0' * 64))
        self.wait('fileError')
        self.send('files', **dict(save, text='中' * 350000))
        self.assertIn('1 MiB', self.wait('fileError')['message'])
        self.send('files', **dict(save, text='a\0b'))
        self.wait('fileError')
        with patch.object(TempSFTP, 'posix_rename', return_value=ssh.SFTP_OP_UNSUPPORTED):
            self.send('files', **save)
            self.assertIn('原子', self.wait('fileError')['message'])
        self.assertEqual(target.read_bytes(), b'old')
        self.assertEqual(list(self.lab.root.iterdir()), [target])
        with patch.object(TempHandle, 'chattr', return_value=ssh.SFTP_PERMISSION_DENIED):
            self.send('files', **save)
            self.wait('fileError')
        self.assertEqual(target.read_bytes(), b'old')
        self.assertEqual(list(self.lab.root.iterdir()), [target])
        original_write = TempHandle.write
        def alter(handle, offset, data):
            return original_write(handle, offset, b'bad')
        with patch.object(TempHandle, 'write', alter):
            self.send('files', **save)
            self.assertIn('校验失败', self.wait('fileError')['message'])
        self.assertEqual(target.read_bytes(), b'old')
        self.assertEqual(list(self.lab.root.iterdir()), [target])
        def race(handle, offset, data):
            target.write_bytes(b'concurrent')
            return original_write(handle, offset, data)
        with patch.object(TempHandle, 'write', race):
            self.send('files', **save)
            self.assertIn('已变更', self.wait('fileError')['message'])
        self.assertEqual(target.read_bytes(), b'concurrent')
        self.assertEqual(list(self.lab.root.iterdir()), [target])
        target.write_bytes(b'alt')
        os.utime(target, (view['mtime'], view['mtime']))
        self.send('files', **save)
        self.assertIn('已变更', self.wait('fileError')['message'])
        self.assertEqual(target.read_bytes(), b'alt')
        self.assertEqual(list(self.lab.root.iterdir()), [target])
        self.close()

    def test_editor_read_only_formats_and_bounds(self):
        self.connected()
        path = '/demo'
        target = self.lab.root / 'demo'
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        for data, kind in [(png, 'image'), (b'\x00\xff' * 8000, 'binary'), (b'a\r\nb\n', 'text'),
                           (png[:16] + b'\x7f\xff\xff\xff' + png[20:], 'binary'),
                           (b'a' * (1024 * 1024 + 1), 'text')]:
            target.write_bytes(data)
            self.send('files', action='preview', path=path)
            view = self.wait('filePreview')
            self.assertEqual(view['kind'], kind)
            self.assertFalse(view['editable'])
            if kind == 'image':
                self.assertEqual(view['mime'], 'image/png')
                self.assertEqual(base64.b64decode(view['data']), data)
            if len(data) > 1024 * 1024:
                self.assertTrue(view['truncated'])
                self.assertEqual(view['text'], 'a' * (256 * 1024))
                self.assertEqual(view['sha256'], '')
            self.send('files', action='saveText', path=path, sha256=view['sha256'], text='draft')
            self.wait('fileError')
            self.assertEqual(target.read_bytes(), data)
        for bad in ('demo', '/../demo', '/', '/./demo', '/dev/test'):
            self.send('files', action='preview', path=bad)
            self.wait('fileError')
        target.write_bytes(b'content')
        for mode in (stat.S_IFREG | 0o444, stat.S_IFREG | 0o4755):
            self.lab.modes[target] = mode, 0, 0
            self.send('files', action='preview', path=path)
            self.assertFalse(self.wait('filePreview')['editable'])
        self.lab.modes[target] = stat.S_IFLNK | 0o777, 0, 0
        for bad in (path, path + '/file'):
            self.send('files', action='preview', path=bad)
            self.assertIn('符号链接', self.wait('fileError')['message'])
        self.close()

    @unittest.skipUnless(os.name == "nt", "Windows PTY")
    def test_cmd_and_powershell(self):
        for shell in ("cmd", "ps"):
            self.start(shell)
            self.wait("ready")
            self.send("resize", cols=113, rows=31)
            screen = ""
            while ">" not in screen:
                screen += base64.b64decode(self.wait("output")["data"]).decode()
            if shell == "cmd":
                self.send("input", data="echo 终端测试\r")
                while "终端测试" not in screen:
                    screen += base64.b64decode(self.wait("output")["data"]).decode()
            self.close()


if __name__ == "__main__":
    unittest.main()

