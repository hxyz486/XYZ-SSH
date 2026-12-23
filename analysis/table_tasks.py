"""Read-only table actions. Receive only projected rows from the active session."""
from contextlib import closing
import csv
import json
import os
from pathlib import Path
import tempfile
import re

import regex
from visibility import HIDDEN, protected_column, protected_table, visible_value

RESULT_LIMIT = 200


class TaskError(Exception):
    pass


_PROFILE = {
    "name": ("username","userlogin","loginname","login","account","accountname","membername",
             "adminname","uname","loginid","用户名","账号","帐号","登录名","name","nickname","昵称",
             "email","useremail","邮箱","userid","uid","id"),
    "role": ("rolename","userrole","role","roletype","usertype","roleid","groupid","角色","角色编号"),
    "state": ("state","status","enabled","isenabled","active","isactive","disabled","blocked","状态","启用"),
    "admin": ("isadmin","admin","issuperuser","issuperadmin","isstaff","superadmin","ismanager",
              "管理员","是否管理员"),
}


def card_summary(index, page):
    """Only ordinary display columns from the first page. Do not infer permissions."""
    sample = page.get("preview", [])[:50]
    cards = []
    for row in sample:
        names = {re.sub(r"[\W_]", "", k.casefold()): k for k in row if not protected_column(k)}
        item = dict.fromkeys(_PROFILE, "")
        for slot, aliases in _PROFILE.items():
            for alias in aliases:
                key = names.get(alias)
                if not key or row[key] is None:
                    continue
                value = visible_value(key, row[key])
                if value and value.strip() and value != HIDDEN:
                    text = value[:120] + ("…" if len(value) > 120 else "")
                    item[slot] = text if slot == "name" and not alias.endswith("id") else f"{key}={text}"
                    break
        if item["name"]:
            cards.append(item)
    return dict(index=index, rows=cards[:10], scanned=len(sample),
                more=bool(page.get("more") or len(cards)>10))


def matcher(message):
    query = message.get("query")
    if not isinstance(query,str) or not query.strip() or len(query)>320:
        raise TaskError("请输入 1 至 320 个字符。")
    if message.get("regex") is not True:
        literal = query.casefold()
        return lambda s: (n if (n:=s.casefold().find(literal)) >= 0 else None)
    try:
        pattern = regex.compile(query,regex.IGNORECASE | regex.VERSION1)
    except (regex.error, OverflowError, ValueError, RecursionError):
        raise TaskError("正则表达式无效，请检查括号、转义或重复次数。") from None

    def match(text):
        try:
            hit = pattern.search(text, timeout=0.02)
        except (TimeoutError,RecursionError):
            raise TaskError("正则匹配超时，请简化表达式。") from None
        return hit.start() if hit else None
    return match


def first_hit(row, match):
    for name, value in row.items():
        if value is None or value == HIDDEN or protected_column(name):
            continue
        text = str(value)
        offset = match(text)
        if offset is not None:
            begin = max(0, offset-40)
            return name, ("…" if begin else "") + text[begin:begin+160] + ("…" if len(text)>begin+160 else "")


def search(tables, indices, stream, message, check, progress):
    match = matcher(message)
    start = message.get("offset",0)
    if type(start) is not int or start < 0:
        raise TaskError("搜索起始位置无效。")
    result = dict(hits=[], count=0, scanned=0, skipped=0, tables=0, empty=[], offset=start,
                  perTable={}, skippedIndices=[])
    for index in indices:
        check()
        table = tables[index]
        if not table or protected_table(table["name"]) or (table.get("cols") and
                set(table["cols"]) <= set(table.get("hiddenCols",[])+table.get("unavailableCols",[]))):
            result["skipped"] += 1
            result["skippedIndices"].append(index)
            continue
        before = result["count"], result["scanned"], len(result["hits"])
        try:
            with closing(stream(index)) as rows:
                cols = next(rows)
                if not cols:
                    raise ValueError()
                pos = 0
                for pos,row in enumerate(rows,1):
                    if pos % 64 == 1:
                        check()
                        progress(result["scanned"],result["count"])
                    result["scanned"] += 1
                    hit = first_hit(row,match)
                    if hit:
                        result["count"] += 1
                        if result["count"] > start and len(result["hits"]) < RESULT_LIMIT:
                            result["hits"].append(dict(index=index,position=pos,column=hit[0],text=hit[1]))
            result["tables"] += 1
            result["perTable"][index] = result["count"] - before[0]
            if not pos:
                result["empty"].append(index)
        except TaskError:
            raise
        except Exception:
            check()
            if len(indices)==1 or message.get("live"):
                raise TaskError("这张表未能完整读取。请检查数据源、格式和只读权限。") from None
            result["count"],result["scanned"],keep = before
            del result["hits"][keep:]
            result["skipped"] += 1
            result["skippedIndices"].append(index)
    check()
    return result


def safe_cell(value):
    if value is None:
        return ""
    value = str(value)
    # Treat expressions as text in spreadsheets. JSON keeps the unmodified value.
    if value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or value.startswith(("\t","\n","\r")):
        return "'" + value
    return value


def write_table(path, rows, check, progress, match=None):
    """Finalize a new file only after the entire stream completes successfully."""
    dest = Path(path)
    ext = dest.suffix.lower()
    if not dest.is_absolute() or ext not in (".csv",".json") or dest.exists():
        raise TaskError("请选择新的 CSV 或 JSON 文件名，已有文件不会被覆盖。")
    cols = next(rows)
    if not cols or any(protected_column(col) for col in cols):
        raise TaskError("没有可导出的业务字段。")
    count = scanned = 0
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8-sig" if ext==".csv" else "utf8",
                                         newline="",dir=dest.parent,prefix=".xyz-",suffix=".part",delete=False) as out:
            tmp = Path(out.name)
            if ext==".csv":
                writer = csv.writer(out)
                writer.writerow([safe_cell(c) for c in cols])
            else:
                out.write("[\n")
            for scanned,row in enumerate(rows,1):
                if scanned % 64 == 1:
                    check()
                    progress(scanned,count)
                if match and not first_hit(row,match):
                    continue
                if ext==".csv":
                    writer.writerow([safe_cell(row.get(c,"—")) for c in cols])
                else:
                    if count:
                        out.write(",\n")
                    json.dump({c:row[c] for c in cols if c in row},out,ensure_ascii=False,allow_nan=False)
                count += 1
            if ext==".json":
                out.write("\n]\n")
            check()
            out.flush()
            os.fsync(out.fileno())
        check()
        if os.name=="nt":
            os.rename(tmp,dest)  # On Windows this fails if another file appeared.
        else:
            os.link(tmp,dest)
        return dict(count=count,scanned=scanned,columns=len(cols))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def run(message, tables, stream, check, progress):
    index, action = message.get("index"), message.get("action")
    if action=="search" and message.get("allTables") is True:
        return search(tables,range(len(tables)),stream,message,check,progress)
    if type(index) is not int or not 0<=index<len(tables) or not tables[index]:
        raise TaskError("当前表无法读取，请选择可预览的表。")
    if protected_table(tables[index]["name"]):
        raise TaskError("此表仅列结构。")
    if action=="search":
        return search(tables,[index],stream,message,check,progress)
    if action=="export":
        match = matcher(message) if message.get("filtered") else None
        with closing(stream(index)) as rows:
            return write_table(message["localPath"],rows,check,progress,match)
    raise TaskError("未知的数据库操作。")
