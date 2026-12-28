"""Read-only E01 adapter embedded in XYZ-SSH. Output a bounded file set on stdout."""
import json
import re
import stat
import struct
import sys
from contextlib import ExitStack
from pathlib import Path

try:
    from dissect.evidence.ewf import EWF
    from dissect.volume.disk import Disk
    from dissect.volume.lvm import LVM2
    from dissect.xfs import XFS
    from dissect.extfs import ExtFS
    from dissect.hypervisor.disk.qcow2 import QCow2
except ImportError:
    sys.exit(11)

MIB = 1024 * 1024
ROOT_LIMIT = 8
DATA_LIMIT = 64 * MIB
VM_FOLDER = "/var/lib/vz/images"
BOOT_PARTITIONS = {
    "21686148-6449-6e6f-744e-656564454649": "bios",
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b": "efi",
}


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise ValueError("not a regular segment")
    return info.st_size, info.st_mtime_ns


def segments(first):
    if first.suffix.lower() != ".e01":
        sys.exit(12)
    prefix = first.stem.casefold()
    parts = {}
    for name in first.parent.iterdir():
        if name.stem.casefold() != prefix:
            continue
        if re.fullmatch(r"\.e\d\d", name.suffix, re.I):
            number = int(name.suffix[-2:])
            if number in parts:
                sys.exit(12)
            parts[number] = name
        elif re.fullmatch(r"\.e[a-z][a-z]", name.suffix, re.I):
            sys.exit(12)
    if sorted(parts) != list(range(1, len(parts) + 1)) or 1 not in parts:
        sys.exit(12)
    return [parts[i] for i in sorted(parts)]


def checked_stream(ewf, count):
    # A continuous set of filenames can still be missing the last segment.
    chunks = 0
    for i in range(count):
        seg = ewf.segment(i)
        end = b"done" if i + 1 == count else b"next"
        if seg.ewfheader.segment_number != i + 1 or seg.sections[-1].type != end:
            sys.exit(12)
        chunks += seg.chunk_count
    if not chunks or chunks != ewf.volume.chunk_count:
        sys.exit(12)
    return ewf.open()


class Tree:
    def __init__(self, fs):
        self.fs = fs
        self.cache = {}
        self.skipped = 0

    def node(self, path):
        if path == "/":
            return self.fs.root
        parent, _, leaf = path.rpartition("/")
        return self.list(parent or "/").get(leaf)

    def list(self, path):
        if path in self.cache:
            return self.cache[path]
        node = self.node(path)
        found = {}
        if node is not None and stat.S_ISDIR(node.filetype):
            try:
                for i, ent in enumerate(node.iterdir()):
                    if i >= 20000:
                        self.skipped += 1
                        break
                    name = ent.filename
                    if (name in ("", ".", "..") or "/" in name or "\\" in name
                            or ent.filetype not in (stat.S_IFDIR, stat.S_IFREG)):
                        continue
                    found[name] = ent
            except Exception:
                self.skipped += 1
        self.cache[path] = found
        return found


def magic(handle):
    handle.seek(0)
    block = handle.read(2048)
    handle.seek(0)
    if block[:4] == b"XFSB":
        return "XFS"
    if block[1080:1082] == b"\x53\xef":
        return "ext2/3/4"
    if b"LABELONE" in block and b"LVM2 001" in block:
        return "LVM2"
    return ""


def roots(image, info):
    todo = [("整卷", image, False, None)]
    if not magic(image):
        parts = Disk(image).partitions
        if len(parts) > 128:
            info["skipped"] += len(parts) - 128
        todo = []
        for p in parts[:128]:
            try:
                boot = BOOT_PARTITIONS.get(str(p.type).lower())
                todo.append((f"分区 {p.number}", p.open(), False, boot))
            except Exception:
                info["skipped"] += 1
    for label, handle, is_logical, boot in todo:
        try:
            kind = magic(handle)
            if kind == "LVM2" and not is_logical:
                for lv in LVM2(handle).vg.lv:
                    if lv.name.lower() == "swap":
                        continue
                    if len(todo) >= 192:
                        info["skipped"] += 1
                        break
                    try:
                        todo.append((f"{label} / LVM {lv.name[:90]}", lv.open(), True, None))
                    except Exception:
                        info["skipped"] += 1
                continue
            if not kind or kind == "LVM2":
                info[boot or "unrecognized"] += 1
                continue
            tree = Tree((XFS if kind == "XFS" else ExtFS)(handle))
            if tree.list("/etc") and any(tree.node(p) is not None for p in (
                "/etc/hostname", "/usr/lib/os-release", "/etc/os-release",
                "/etc/centos-release", "/etc/redhat-release", "/etc/debian_version",
                "/etc/lsb-release", "/var/log/wtmp", "/var/log/secure", "/var/log/auth.log"
            )):
                yield tree, label, kind, int(getattr(handle, "size", 0) or 0)
            else:
                info["skipped"] += tree.skipped
        except Exception:
            info["skipped"] += 1


def guest_disks(tree):
    for vm, folder in sorted(tree.list(VM_FOLDER).items()):
        if not (re.fullmatch(r"[1-9][0-9]{2,8}", vm) and stat.S_ISDIR(folder.filetype)):
            continue
        for disk, node in sorted(tree.list(f"{VM_FOLDER}/{vm}").items()):
            if stat.S_ISREG(node.filetype) and re.fullmatch(f"vm-{vm}-disk-[0-9]+[.]qcow2", disk):
                yield vm, f"{VM_FOLDER}/{vm}/{disk}", node


def files(tree):
    for name in ("os-release", "lsb-release", "centos-release", "redhat-release",
                 "debian_version", "hostname", "timezone", "issue"):
        yield "/etc/" + name, 65536
    yield "/usr/lib/os-release", 65536
    yield "/usr/share/perl5/PVE/pvecfg.pm", 65536
    yield "/var/log/pve/tasks/index", 4 * MIB
    for name in ("auth.log", "secure", "wtmp"):
        yield "/var/log/" + name, MIB if name == "wtmp" else 4 * MIB
    yield "/var/log/dmesg", MIB
    if tree.node("/usr/share/perl5/PVE") or tree.node("/var/log/pve"):
        yield "/var/lib/dpkg/status", 4 * MIB
    names = [n for n in tree.list("/var/log")
             if re.fullmatch(r"(?:secure|auth\.log)[.-][0-9]{1,8}(?:\.gz)?", n)]
    def rotation(name):
        num = int(re.search(r"[0-9]+", name)[0])
        return -num if num > 999999 else num
    for name in sorted(names, key=rotation)[:8]:
        yield "/var/log/" + name, 4 * MIB
    if len(names) > 8:
        tree.skipped += len(names) - 8


def collect(info, data, source, vm="", disk=""):
    tree, label, kind, size = source
    root = dict(volume=label, fs=kind, size=size, vm=vm, disk=disk, files=[])
    left = min(16 * MIB, DATA_LIMIT - len(data))
    for path, limit in files(tree):
        node = tree.node(path)
        if node is None or not stat.S_ISREG(node.filetype):
            continue
        if left <= 0:
            tree.skipped += 1
            continue
        try:
            with node.open() as stream:
                chunk = stream.read(min(left, limit))
            if not chunk and node.size:
                tree.skipped += 1
                continue
            root["files"].append([path, node.size, len(chunk)])
            data.extend(chunk)
            left -= len(chunk)
        except Exception:
            tree.skipped += 1
    root["skipped"] = tree.skipped
    if root["files"]:
        info["roots"].append(root)
    else:
        info["skipped"] += 1


def read_image(first):
    paths = segments(first)
    before = [regular(path) for path in paths]
    info = dict(segments=len(paths), skipped=0, unrecognized=0, bios=0, efi=0, roots=[])
    data = bytearray()
    with ExitStack() as stack:
        image = checked_stream(EWF([stack.enter_context(p.open("rb")) for p in paths]), len(paths))
        info["logical"] = image.size
        tried = 0
        for host in roots(image, info):
            if len(info["roots"]) >= ROOT_LIMIT:
                info["skipped"] += 1
                break
            collect(info, data, host)
            tree = host[0]
            if not (tree.node("/usr/share/perl5/PVE") or tree.node("/var/log/pve")):
                continue
            for vm, path, disk in guest_disks(tree):
                if len(info["roots"]) >= ROOT_LIMIT or tried >= 16:
                    info["skipped"] += 1
                    break
                tried += 1
                try:
                    with disk.open() as fh:
                        header = fh.read(104)
                        fh.seek(0)
                        # Standalone disks only. No external backing file or external data file.
                        if (len(header) < 104 or header[:4] != b"QFI\xfb" or any(header[8:20])
                                or (int.from_bytes(header[4:8], "big") == 3
                                    and int.from_bytes(header[72:80], "big") & 4)):
                            raise ValueError("unsupported guest image")
                        count = len(info["roots"])
                        for guest in roots(QCow2(fh).open(), info):
                            if len(info["roots"]) >= ROOT_LIMIT:
                                info["skipped"] += 1
                                break
                            collect(info, data, guest, vm, path)
                        if count == len(info["roots"]):
                            info["skipped"] += 1
                except Exception:
                    info["skipped"] += 1
    if before != [regular(path) for path in paths]:
        sys.exit(14)
    if not info["roots"]:
        sys.exit(13)
    meta = json.dumps(info, ensure_ascii=True).encode("ascii")
    sys.stdout.buffer.write(struct.pack("<I", len(meta)) + meta)
    sys.stdout.buffer.write(data)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.exit(0)
    try:
        read_image(Path(sys.argv[1]))
    except Exception:
        sys.exit(15)
