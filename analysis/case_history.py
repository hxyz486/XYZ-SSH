"""Narrow, read-only checks for the draft Git history and /opt/vsynth mount.

Only the selected scope is used. Git is never invoked. Identity fields, Git
configuration, arbitrary commit text and filesystem credentials are not emitted.
The deleted image is verified outside SFTP in tests/shuzheng_history.py.
"""
from __future__ import annotations

import hashlib
import posixpath as pp
import re
import zlib

UUID = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
TICKET = re.compile(rb"(?<![A-Za-z0-9_-])([A-Z]{2,10}-[0-9]{3,9})(?![A-Za-z0-9_-])")
AMEND = re.compile(rb"^([0-9a-f]{40}) ([0-9a-f]{40}) [^\t\r\n]*\tcommit \(amend\):")
WORKFLOW = "warehouse_review.json"
DRAFTS = "workflow_drafts"
MOUNT = "/opt/vsynth"
FSTAB = "/etc/fstab"
LVM_BACKUP = "/etc/lvm/backup"


def _allowed(tree, path):
    return not hasattr(tree, "allowed") or tree.allowed(path)


def _read(tree, path, cap):
    if not _allowed(tree, path) or not tree.exists(path) or tree.isdir(path):
        return None
    size = tree.size(path)
    if not 0 < size <= cap:
        return None
    data = tree.read(path, size)
    return data if len(data) == size else None


def _object(tree, base, oid, kind):
    # Only 40-hex references obtained from the corresponding local reflog or
    # commit header may be resolved. Never follow alternates or remote refs.
    if not re.fullmatch(rb"[0-9a-f]{40}", oid):
        raise ValueError("object id")
    name = oid.decode("ascii")
    data = _read(tree, base + "/objects/" + name[:2] + "/" + name[2:], 256 * 1024)
    if not data:
        raise ValueError("missing loose object")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(data, 1024 * 1024)
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("truncated or oversized object")
    head, sep, body = raw.partition(b"\x00")
    if not sep or head != kind + b" " + str(len(body)).encode():
        raise ValueError("object header")
    if hashlib.sha1(raw, usedforsecurity=False).hexdigest() != name:
        raise ValueError("object id mismatch")
    return body


def _draft_commit(tree, git, oid):
    header, sep, message = _object(tree, git, oid, b"commit").partition(b"\n\n")
    tree_oid = re.match(rb"tree ([0-9a-f]{40})\n", header)
    if not sep or not tree_oid:
        raise ValueError("commit header")
    parents = re.findall(rb"(?m)^parent ([0-9a-f]{40})$", header)
    entries = _object(tree, git, tree_oid[1], b"tree")
    offset = 0
    target = None
    while offset < len(entries):
        end = entries.index(b"\x00", offset)
        mode, _, name = entries[offset:end].partition(b" ")
        if end + 21 > len(entries):
            raise ValueError("truncated tree")
        if name == WORKFLOW.encode() and mode in (b"100644", b"100755"):
            if target:
                raise ValueError("duplicate file")
            target = entries[end+1:end+21].hex()
        offset = end + 21
    if not target:
        raise ValueError("no draft")
    tickets = set(TICKET.findall(message))
    return parents, target, next(iter(tickets)).decode() if len(tickets) == 1 else None


def draft_history(tree, folder):
    """Verify the latest amend and its two commit/tree objects. Return metadata only."""
    if not re.fullmatch(r"/home/[^/\\\x00-\x1f]+/workflow_drafts", folder):
        return None
    git = folder + "/.git"
    data = _read(tree, git + "/logs/HEAD", 256 * 1024)
    if not data:
        return None
    for line in reversed(data.splitlines()):
        amend = AMEND.match(line)
        if not amend:
            continue
        old, new = amend.groups()
        if old == new:
            return None
        parents, before, ticket = _draft_commit(tree, git, old)
        new_parents, after, replacement = _draft_commit(tree, git, new)
        if not ticket or not parents or parents != new_parents or before == after:
            return None
        return dict(ticket=ticket, replacement=replacement, old=old.decode(), new=new.decode(),
                    before=before, after=after)
    return None


def fstab_uuid(tree):
    data = _read(tree, FSTAB, 65536)
    if not data:
        return None
    matches = []
    for line in data.decode("utf-8", "replace").splitlines():
        fields = line.partition("#")[0].split()
        if len(fields) < 3 or fields[1] != MOUNT:
            continue
        name = fields[0].removeprefix("UUID=").removeprefix("/dev/disk/by-uuid/")
        if UUID.fullmatch(name):
            matches.append(name.lower())
    return matches[0] if len(matches) == 1 else None


def _lv_candidates(tree):
    if not _allowed(tree, LVM_BACKUP) or not tree.isdir(LVM_BACKUP):
        return []
    matches = []
    for path in sorted(tree.files(LVM_BACKUP))[:8]:
        if not re.fullmatch(r"[A-Za-z0-9_+.-]{1,80}", pp.basename(path)):
            continue
        data = _read(tree, path, 131072)
        if not data:
            continue
        # An LVM metadata backup contains LV names but not filesystem UUIDs.
        text = data.decode("utf-8", "replace")
        section = re.split(r"(?m)^\s*logical_volumes\s*\{", text, 1)
        if len(section) == 2:
            for name in re.findall(r"(?m)^\s*(vsynth(?:[-_][A-Za-z0-9_+-]+)?)\s*\{", section[1]):
                matches.append((pp.basename(path), name))
    return matches


def device_aliases(tree, uuid, names):
    """Compare two symlink targets on the connected system, never read a device."""
    alias = "/dev/disk/by-uuid/" + uuid
    if not hasattr(tree, "link_target") or not _allowed(tree, alias):
        return None
    target = tree.link_target(alias)
    if not re.fullmatch(r"/dev/dm-\d+",target):
        return None
    hits=[]
    for vg,lv in names[:16]:
        mapper = "/dev/mapper/" + vg.replace("-","--") + "-" + lv.replace("-","--")
        if _allowed(tree,mapper) and tree.link_target(mapper) == target:
            hits.append((lv,alias,mapper,target))
    return hits[0] if len(hits) == 1 else None


def _folders(tree):
    scope = getattr(tree, "scope", "/")
    if scope in ("/", "/home") and tree.isdir("/home"):
        for user in sorted(tree.dirs("/home"))[:24]:
            if not pp.basename(user).startswith("."):
                yield user + "/" + DRAFTS
    elif re.fullmatch(r"/home/[^/]+", scope):
        yield scope + "/" + DRAFTS
    elif re.fullmatch(r"/home/[^/]+/workflow_drafts(?:/\.git)?", scope):
        yield scope.removesuffix("/.git")


def enrich_history(tree, report):
    """Append only evidence-backed facts. Missing evidence gives no guessed ticket."""
    if report.get("mode") == "quick":
        return report
    questions = report.setdefault("questions", [])

    def add(q, a, path, method):
        if not any(x.get("q") == q and x.get("path") == path for x in questions):
            questions.append(dict(q=q, a=a, path=path, method=method))

    try:
        uuid = fstab_uuid(tree)
        if uuid:
            names = _lv_candidates(tree)
            match = device_aliases(tree, uuid, names)
            title = "第 65 题 · /opt/vsynth 对应哪个 LVM 逻辑卷？"
            if match:
                lv,alias,mapper,target = match
                add(title,lv,FSTAB+" ↔ "+alias+" ↔ "+mapper,
                    "fstab 中的 UUID 与 LVM 映射链接均指向 "+target+"。仅核对服务器上的链接文本。")
            else:
                answer = ("候选逻辑卷 " + names[0][1] if len(names) == 1 else "逻辑卷名尚未核实")
                add(title,answer + "，文件系统 UUID 为 " + uuid,
                    FSTAB + (" · " + LVM_BACKUP if names else ""),
                    "从 fstab 取得挂载源。LVM 备份中的相近卷名仅为线索，服务器设备链接未能交叉确认。")
    except (OSError, ValueError, UnicodeError):
        pass

    try:
        for folder in _folders(tree):
            try:
                history = draft_history(tree, folder)
            except (OSError, ValueError, zlib.error):
                continue
            if history:
                add("第 64 题 · 工作流草稿最近一次改写前的提交工单号是什么？",
                    history["ticket"], folder + "/.git/logs/HEAD",
                    "取最近一次 commit (amend) 的旧提交 " + history["old"][:12] +
                    " 和新提交 " + history["new"][:12] +
                    "，核对两份提交及目录树的对象编号、相同父提交和不同的草稿内容引用。"
                    "只提取改写前提交信息中的唯一工单号。")
                break
    except (OSError, ValueError):
        pass
    return report

