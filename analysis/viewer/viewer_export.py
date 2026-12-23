"""Business previews for the native XYZ-SSH database panel.

Use the same read-only tree and in-progress report as the SSH reader. Never
open a network connection, execute remote code or run a database query here.
"""
import collections
import json
import posixpath
import re
import zlib
from datetime import datetime

SIZE = 16384
MAX_ROWS = 2000
MAX_TABLE = 2 * 1024**2
MAX_EXTRA = 2 * MAX_TABLE
KNOWN = ("id", "order_no", "warehouse_code", "qty", "shipped_at")
BUSINESS = {
    "runs": ("started_at", "completed_at", "status", "bytes"),
    "downloads": ("at", "method", "status", "completed", "bytes_sent"),
    "shares": ("created_at",),
    "audit": ("at", "kind"),
}


def number(data, start, width):
    return int.from_bytes(data[start:start + width], "big")


def _dictionary(blob):
    """Match the exact schema and two indexes. Do not guess offsets."""
    for start in range(0, min(len(blob), 48 * SIZE), SIZE):
        page = blob[start:start + SIZE]
        if number(page, 24, 2) != 0x45BD:
            continue
        for sig in re.finditer(b"\x78[\x01\x5e\x9c\xda]", page):
            try:
                decoded = zlib.decompressobj().decompress(page[sig.start():], 1024 * 1024)
                if not decoded.startswith(b"{"):
                    continue
                obj = json.loads(decoded)
                if obj.get("dd_object_type") != "Table":
                    continue
                t = obj["dd_object"]
                if t["name"] != "outbound_order":
                    continue
                c = t["columns"]
                if [k["name"] for k in c] != list(KNOWN) + ["DB_TRX_ID", "DB_ROLL_PTR"]:
                    continue
                if [k["column_type_utf8"] for k in c[:5]] != [
                    "int unsigned", "varchar(24)", "varchar(16)", "int", "datetime"
                ] or any(e["is_nullable"] for e in c[:5]):
                    continue
                if any(c[i]["char_length"] > 255 for i in (1, 2)):
                    continue
                ids = {}
                for ind in t["indexes"]:
                    layout = tuple(e["column_opx"] for e in ind["elements"])
                    ident = int(re.search(r"(?:^|;)id=(\d+);", ind["se_private_data"])[1])
                    if ind["name"] == "PRIMARY" and layout == (0, 5, 6, 1, 2, 3, 4):
                        ids["primary"] = ident
                    if layout == (4, 0):
                        ids["time"] = ident
                if len(ids) == 2:
                    return ids
            except (UnicodeError, TypeError, KeyError, ValueError, zlib.error):
                continue
    raise ValueError("未确认出库表字段和二级索引格式")


def _leaf_locations(blob, index):
    """Iterate compact, non-delete-marked records in logical index order per page."""
    for start in range(0, len(blob), SIZE):
        page = blob[start:start + SIZE]
        if number(page, 24, 2) != 0x45BF or number(page, 66, 8) != index:
            continue
        if number(page, 64, 2) != 0:
            continue
        if number(page, 4, 4) != start // SIZE or not number(page, 42, 2) & 0x8000:
            raise ValueError("叶页布局不符合紧凑格式")
        bound = number(page, 40, 2)
        n = number(page, 54, 2)
        if n > 2048 or not (120 <= bound <= SIZE - 8):
            raise ValueError("叶页计数异常")
        seen = set()
        off = 99
        for _ in range(n):
            off = (off + number(page, off - 2, 2)) % SIZE
            if off in seen or not (120 <= off < bound) or page[off - 3] & 7:
                raise ValueError("记录链无效")
            seen.add(off)
            if page[off - 5] & 0x20:
                continue
            if page[off - 5] & 0xC0:
                raise ValueError("暂不支持已变更版本的记录头")
            yield page, off, bound, start // SIZE
        if (off + number(page, off - 2, 2)) % SIZE != 112:
            raise ValueError("记录链终点无效")


def _datetime(value):
    packed = value - (1 << 39)
    year, month = divmod(packed >> 22, 13)
    return datetime(
        year, month, (packed >> 17) & 31, (packed >> 12) & 31,
        (packed >> 6) & 63, packed & 63
    ).isoformat(" ")


def orders(tree, path, expected=None, *, size=None):
    if size is None:
        size = tree.size(path)
    if not 0 < size <= MAX_TABLE or size % SIZE:
        raise ValueError("不支持的出库表空间大小")
    blob = tree.read(path, size)
    if len(blob) != size:
        raise ValueError("物理页读取不完整")
    return orders_from_bytes(blob, expected)


def orders_from_bytes(blob, expected=None):
    if not 0 < len(blob) <= MAX_TABLE or len(blob) % SIZE:
        raise ValueError("不支持的出库表空间大小")
    ids = _dictionary(blob)
    records = []
    primary = {}
    for page, off, bound, index in _leaf_locations(blob, ids["primary"]):
        order_size, warehouse_size = page[off-6], page[off-7]
        begin = off + 4 + 6 + 7  # int primary key + system transaction metadata
        middle = begin + order_size
        end = middle + warehouse_size
        if order_size > 24 or warehouse_size > 16 or end + 9 > bound:
            raise ValueError("出库记录长度异常")
        code = page[begin:middle].decode("ascii")
        warehouse = page[middle:end].decode("ascii")
        if not re.fullmatch(r"OB[0-9]{8}-[0-9]{4,8}", code) or not re.fullmatch(
            r"[A-Z0-9][A-Z0-9_-]{1,15}", warehouse
        ):
            raise ValueError("出库业务标识格式不符")
        row_id = number(page, off, 4)
        qty = number(page, end, 4) - (1 << 31)
        stamp = number(page, end + 4, 5)
        if row_id in primary:
            raise ValueError("主键重复")
        primary[row_id] = stamp
        records.append(dict(
            id=row_id, order_no=code, warehouse_code=warehouse, qty=qty,
            shipped_at=_datetime(stamp), page=index, offset=off,
        ))
        if len(records) > MAX_ROWS:
            raise ValueError("超过可交叉核对的出库单上限")
    secondary = {}
    for page, off, bound, _ in _leaf_locations(blob, ids["time"]):
        if off + 9 > bound:
            raise ValueError("二级索引长度异常")
        row_id = number(page, off + 5, 4)
        if row_id in secondary:
            raise ValueError("二级索引出现重复主键")
        secondary[row_id] = number(page, off, 5)
    if not primary or primary != secondary or (expected is not None and expected != len(records)):
        raise ValueError("出库表与时间索引不一致")
    records.sort(key=lambda r: (r["shipped_at"], r["id"]))
    return records


def _positive(raw, maximum=9999999999999999):
    text = str(raw)
    if re.fullmatch(r"[0-9]{1,16}", text):
        number = int(text)
        if 0 <= number <= maximum:
            return str(number)
    return None


def _timestamp(value):
    """Accept only validated calendar times, preserving any stated UTC offset."""
    if isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?: UTC|Z|[+-][0-9]{2}:[0-9]{2})?)?", value
    ):
        try:
            return datetime.fromisoformat(value.replace(" UTC", "+00:00").replace("Z", "+00:00"))
        except ValueError:
            pass
    return None


def _activity(name, row):
    """Closed sets only. Drop any additional columns, IDs, IPs and free text."""
    line = {}
    for key in BUSINESS[name]:
        value = row.get(key)
        if key in ("started_at", "completed_at", "created_at", "at"):
            if _timestamp(value) is not None:
                line[key] = value
        elif key in ("bytes", "bytes_sent", "completed"):
            clean = _positive(value, 1 if key == "completed" else 9999999999999999)
            if clean is not None:
                line[key] = clean
        elif key == "method" and value in ("GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS"):
            line[key] = value
        elif key == "kind" and value in (
            "run_submitted", "run_completed", "share_created", "download_completed", "run_failed",
        ):
            line[key] = value
        elif key == "status":
            if name == "downloads":
                if re.fullmatch(r"[1-5][0-9]{2}", str(value)):
                    line[key] = str(value)
            elif value in ("running", "pending", "success", "completed", "done",
                           "error", "failed", "cancelled"):
                line[key] = value
    if name == "audit" and "kind" not in line:
        # Exclude login and account activity, including the time of those events.
        return {}
    if name == "runs":
        start, end = (_timestamp(line.get(k)) for k in ("started_at", "completed_at"))
        if start and end and bool(start.tzinfo) == bool(end.tzinfo) and end >= start:
            line["seconds"] = f"{(end - start).total_seconds():.3f}"
    return line


def _question(report, title, answer, path, method):
    questions = report.setdefault("questions", [])
    if not any(q.get("q") == title and q.get("path") == path for q in questions):
        questions.append(dict(q=title, a=answer, path=path, method=method))


def _workbench(report, database):
    """Reprocess only the in-memory allowlisted samples. No second SFTP read."""
    for table in database.get("tables", ()):
        name = table.get("name", "")
        if name not in BUSINESS:
            # A workbench account/session table never contributes sample records.
            table["preview"] = []
            continue
        rows = []
        for item in table.get("preview", [])[:MAX_ROWS]:
            if isinstance(item, dict) and (row := _activity(name, item)):
                rows.append(row)
        table["preview"] = rows
        if not rows:
            continue
        complete = len(rows) == table.get("rows")
        subtitle = "" if complete else f"仅预览 {len(rows):,} 条 · "
        path = database["path"] + " · " + name
        if name == "audit":
            table["note"] = f"预览 {len(rows):,} 条运行与分享等业务事件，仅保留时间和类别"
        elif name == "shares":
            table["note"] = f"预览 {len(rows):,} 条分享时间"
        elif name == "runs":
            valid = [r for r in rows if r.get("status") in ("completed", "done", "success")]
            measured = [r for r in valid if "seconds" in r]
            if not all("status" in r for r in rows):
                continue
            msg = f"{len(valid):,} 次成功"
            if measured:
                sec = [float(r["seconds"]) for r in measured]
                msg += f" · {len(sec):,} 次可计时 · 最短 {min(sec):.3f} 秒 · 最长 {max(sec):.3f} 秒"
            table["note"] = subtitle + msg
            if complete and measured:
                _question(report, "成功运行的最短和最长耗时是多少？", msg, path,
                          "仅统计状态为成功且时间有效的运行。用 completed_at 减去 started_at，保留毫秒。")
        elif name == "downloads":
            if not all("method" in r and "completed" in r for r in rows):
                continue
            methods = collections.Counter(r["method"] for r in rows)
            completed = [r for r in rows if r["method"] == "GET" and r["completed"] == "1"]
            msg = f"GET {methods['GET']:,} 次 · HEAD {methods['HEAD']:,} 次 · 已完成 GET {len(completed):,} 次"
            if all("bytes_sent" in r for r in completed):
                msg += f" · 已完成 GET 传输 {sum(int(r['bytes_sent']) for r in completed):,} 字节"
            table["note"] = subtitle + msg
            if complete:
                _question(report, "下载请求中有多少次已完成的 GET？", msg, path,
                          "按请求方法分类。仅累计 method 为 GET 且 completed 为 1 的记录。HEAD 不计入下载次数。")


def _shipments(report, path, table, records):
    sums = collections.Counter()
    orders_by_warehouse = collections.Counter()
    for row in records:
        wh = row["warehouse_code"]
        sums[wh] += row["qty"]
        orders_by_warehouse[wh] += 1
    answer = f"{len(records):,} 单，共 {sum(sums.values()):,} 件"
    pieces = "、".join(
        f"{wh} {orders_by_warehouse[wh]:,} 单 {qty:,} 件" for wh, qty in sums.most_common(12)
    )
    if len(sums) > 12:
        pieces = f"按件数列出前 12 个仓库，合计 {len(sums)} 个仓库。"+pieces
    start, end = records[0]["shipped_at"], records[-1]["shipped_at"]
    table["preview"] = [{k: str(v) for k, v in row.items()} for row in records]
    table["rows"] = len(records)
    table["cols"] = list(KNOWN)
    table["note"] = " · ".join(filter(None, (
        table.get("note"), answer, "主键与时间索引一致", "page 为页号，offset 为页内字节偏移",
    )))
    _question(report, "出库单共几单、合计多少件？各仓库分别多少件？",
              answer + "。" + pieces, path,
              "主键和时间二级索引逐条核对，再按 warehouse_code 分组汇总 qty。未重放事务日志。")
    _question(report, "已核对的出库时间范围是多少？", start + " 至 " + end, path,
              "按 shipped_at 升序排列。MySQL DATETIME 没有自带时区，保留库内时间。")


def _known_path(database, table):
    path = table.get("path") or database.get("path")
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 1024:
        return None
    if (any(part in ("", ".", "..") for part in path.split("/")[1:])
            or re.search(r"[\x00-\x1f\x7f\\]", path)):
        return None
    if (posixpath.basename(path) == "outbound_order.ibd"
            and database.get("path") in (path, posixpath.dirname(path))):
        return path
    return None


def enrich_tree(tree, report: dict, label):
    """Add verified business previews to this volume and return the same report.

    Call after the normal directory pass, before engine.summary. Nothing is
    enumerated here. Only small outbound_order tables previously identified
    by the reader can trigger a bounded read from the provided tree.
    """
    remaining = MAX_EXTRA
    checked = set()
    databases = [d for d in report.get('databases', ()) if d.get('volume', label) == label]
    _metadata_questions(report, databases)
    for database in databases:
        engine = database.get("engine")
        if engine == "SQLite" and posixpath.basename(database.get("path", "")).lower() == "workbench.db":
            _workbench(report, database)
            continue
        if engine != "InnoDB":
            continue
        for table in database.get("tables", ()):
            if (table.get("name") != "outbound_order" or table.get("preview")
                    or tuple(table.get("cols") or KNOWN) != KNOWN):
                continue
            path = _known_path(database, table)
            expected = table.get("rows")
            if (not path or path in checked or len(checked) >= 8 or remaining < SIZE
                    or (expected is not None and not 0 < expected <= MAX_ROWS)):
                continue
            checked.add(path)
            try:
                size = tree.size(path)
                if not 0 < size <= min(remaining, MAX_TABLE) or size % SIZE:
                    continue
                remaining -= size
                records = orders(tree, path, expected, size=size)
                _shipments(report, path, table, records)
            except Exception as exc:
                # Preserve structure and base counts on stale or truncated SFTP reads.
                warnings = report.setdefault("warnings", [])
                note = f"出库单索引未能交叉确认，仅保留基础统计（{type(exc).__name__}）。"
                if note not in warnings and len(warnings) < 35:
                    warnings.append(note)
    return report


def _row_count(table):
    count = table.get("rows")
    return count if type(count) is int and count >= 0 else None


def _metadata_questions(report, databases):
    """Combine counts already obtained by the base reader. Do not revisit files."""
    physical = {}
    backups = []
    groups = (
        ("PostgreSQL", {"projects", "project_statistics", "project_repositories"},
         "项目仓库和持续集成相关表各有多少条记录？",
         (("project_repositories", "仓库"), ("ci_pipelines", "流水线"),
          ("ci_stages", "阶段"), ("ci_builds", "构建"), ("merge_requests", "合并请求")),
         "按已识别的 PostgreSQL 堆页估算。仅代表存储记录，未重放 WAL 或核实事务快照。"),
        ("InnoDB", {"sys_dept", "sys_post", "sys_role", "sys_role_menu", "sys_user_role"},
         "部门、岗位、角色与关联表分别有多少条记录？",
         (("sys_dept", "部门"), ("sys_post", "岗位"), ("sys_role", "角色"),
          ("sys_role_menu", "角色与菜单关联"), ("sys_user_role", "用户与角色关联")),
         "按聚簇索引中未标记删除的记录计数，未重放事务日志。关联记录数不能直接解释为人数。"),
    )
    for db in databases:
        engine = db.get("engine", "")
        tables = {t["name"]: t for t in db.get("tables", ()) if t.get("name")}
        path = db.get("path", "")
        name = db.get("name", "")
        if engine == "InnoDB" and name and len(name) <= 120:
            physical.setdefault(name, []).append((path, tables))
        elif engine == "SQL 备份" and name:
            backups.append((db, tables))
        for prefix, signature, prompt, labels, method in groups:
            if not engine.startswith(prefix) or not signature.issubset(tables):
                continue
            estimates = prefix == "PostgreSQL"
            values = []
            for key, label in labels:
                count = _row_count(tables.get(key, {}))
                if count is not None:
                    values.append(f"{label}（{key}）{'约 ' if estimates else ''}{count:,} 条")
            if values:
                _question(report, prompt, "、".join(values), path, method)

    for backup, tables in backups:
        if "部分语句" in backup.get("note", ""):
            continue
        # Pair only exact database names or conventional timestamped backups.
        matched = [group[0] for name, group in physical.items() if len(group) == 1
                   and re.fullmatch(re.escape(name) + r"(?:[_-][0-9_-]{8,24})?\.sql(?:\.gz)?",
                                    backup["name"], re.I)]
        if len(matched) != 1:
            continue
        folder, current = matched[0]
        pairs = []
        for name in sorted(tables.keys() & current.keys()):
            a, b = _row_count(tables[name]), _row_count(current[name])
            if a is None or b is None or not re.fullmatch(r"[\w$.-]{1,100}", name):
                continue
            pairs.append((name, a, b))
            if a != b:
                info = f"备份 {a:,} 条，物理页 {b:,} 条，统计相差 {abs(a-b):,} 条。时点和口径可能不同。"
                note = tables[name].get("note", "")
                if info not in note:
                    tables[name]["note"] = " · ".join(filter(None, (note, info)))
        changed = sorted((p for p in pairs if p[1] != p[2]),
                         key=lambda row: abs(row[1] - row[2]), reverse=True)
        if not changed:
            continue
        cases = "、".join(f"{key} 相差 {abs(a-b):,} 条" for key, a, b in changed[:5])
        _question(report, "备份与物理表有多少张同名表统计不一致？",
                  f"可对照 {len(pairs):,} 张，其中 {len(changed):,} 张有差异。"+cases,
                  backup.get("path", "") + " ↔ " + folder,
                  "仅对照两边都能统计的同名表，列出差值最大的五项。备份时点与页统计口径不同，差值不等于删除数。")

