"""Offline fixtures for the business-data extension. No original files required."""
import json
from pathlib import Path
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from viewer.viewer_export import enrich_tree, SIZE, KNOWN, MAX_TABLE


class Tree:
    def __init__(self, payload):
        self.payload = payload
        self.reads = []

    def size(self, path):
        return len(self.payload)

    def read(self, path, size):
        self.reads.append((path, size))
        return self.payload[:size]


def put(page, start, width, n):
    page[start:start+width] = n.to_bytes(width, "big")


def leaf(index, page_number):
    page = bytearray(SIZE)
    put(page, 4, 4, page_number)
    put(page, 24, 2, 0x45BF)
    put(page, 40, 2, 200)
    put(page, 42, 2, 0x8003)
    put(page, 54, 2, 1)
    put(page, 66, 8, index)
    put(page, 97, 2, 140 - 99)
    put(page, 138, 2, SIZE + 112 - 140)
    return page


def fixture(different_index=False):
    types = ["int unsigned", "varchar(24)", "varchar(16)", "int", "datetime", "", ""]
    columns = [dict(name=n, char_length=40, is_nullable=False, column_type_utf8=t)
               for n, t in zip((*KNOWN, "DB_TRX_ID", "DB_ROLL_PTR"), types)]
    indexes = [dict(name=key, se_private_data=f"id={n};",
                    elements=[dict(column_opx=x) for x in layout])
               for n, key, layout in ((2, "PRIMARY", (0, 5, 6, 1, 2, 3, 4)), (3, "time", (4, 0)))]
    desc = dict(dd_object_type="Table", dd_object=dict(
        name="outbound_order", columns=columns, indexes=indexes))
    meta = bytearray(SIZE)
    put(meta, 24, 2, 0x45BD)
    raw = zlib.compress(json.dumps(desc).encode())
    meta[150:150+len(raw)] = raw
    primary = leaf(2, 1)
    code, warehouse = b"OB20260130-0001", b"SELF"
    primary[134], primary[133] = len(code), len(warehouse)
    put(primary, 140, 4, 1)
    end = 157 + len(code) + len(warehouse)
    primary[157:end] = code + warehouse
    put(primary, end, 4, (1 << 31) + 11)
    stamp = (1 << 39) + ((2026 * 13 + 1) << 22) + (30 << 17) + (13 << 12)
    put(primary, end+4, 5, stamp)
    secondary = leaf(3, 2)
    put(secondary, 140, 5, stamp + int(different_index))
    put(secondary, 145, 4, 1)
    return Tree(bytes(meta + primary + secondary))


def example():
    t = dict(name="outbound_order", path="/project/wms/outbound_order.ibd",
             rows=None, cols=[], preview=[], note="")
    d = dict(engine="InnoDB", path="/project/wms", name="wms", volume="lab", tables=[t])
    return dict(databases=[d], warnings=[], questions=[]), t


class ViewerTests(unittest.TestCase):
    def test_cross_check_and_idempotence(self):
        report, table = example()
        tree = fixture()
        enrich_tree(tree, report, "other")
        self.assertFalse(tree.reads)
        self.assertIs(enrich_tree(tree, report, "lab"), report)
        enrich_tree(tree, report, "lab")
        self.assertEqual(len(tree.reads), 1)
        self.assertEqual(len(report["questions"]), 2)
        self.assertEqual(table["rows"], 1)
        self.assertEqual(table["preview"][0]["qty"], "11")
        self.assertEqual(table["preview"][0]["shipped_at"], "2026-01-30 13:00:00")
        self.assertEqual(table["cols"], list(KNOWN))

    def test_reject_stale_or_different_data(self):
        for tree in (fixture(True), Tree(bytes(SIZE))):
            report, table = example()
            enrich_tree(tree, report, "lab")
            self.assertTrue(report["warnings"])
            self.assertFalse(table["preview"])
            self.assertFalse(report["questions"])

    def test_bounded_reads(self):
        report, table = example()
        tree = Tree(bytes(MAX_TABLE + SIZE))
        enrich_tree(tree, report, "lab")
        self.assertFalse(tree.reads)
        table["path"] = "/project/wms/../outbound_order.ibd"
        tree = fixture()
        enrich_tree(tree, report, "lab")
        self.assertFalse(tree.reads)

    def test_safe_preview_and_incomplete_sample(self):
        tables = [
            dict(name="downloads", rows=2, preview=[
                dict(method="HEAD", completed="1", bytes_sent="10", peer="private"),
                dict(method="GET", completed="1", bytes_sent="42", token="private")]),
            dict(name="runs", rows=2, preview=[dict(status="completed",
                started_at="2026-01-20T11:00:00Z", completed_at="2026-01-20T11:01:00Z")]),
            dict(name="audit", rows=1, preview=[dict(kind="login", actor="private")]),
            dict(name="sessions", rows=1, preview=[dict(token="private")]),
        ]
        report = dict(databases=[dict(engine="SQLite", path="/lab/workbench.db",
                                      name="workbench.db", tables=tables)])
        tree = fixture()
        enrich_tree(tree, report, "lab")
        self.assertIn("42 字节", tables[0]["note"])
        self.assertEqual(tables[1]["preview"][0]["seconds"], "60.000")
        self.assertIn("仅预览", tables[1]["note"])
        self.assertEqual(len(report["questions"]), 1)
        self.assertNotIn("private", json.dumps(report))
        self.assertFalse(tree.reads)


if __name__ == "__main__":
    unittest.main()

