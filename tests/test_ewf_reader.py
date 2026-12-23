"""Exercise the optional image adapter on generated, local fixtures."""
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import io
import stat
import subprocess
import sys
import tempfile

from assets import ewf_reader as reader


class ImageReaderTests(TestCase):
    def test_segment_order_and_gaps(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "中文.E01"
            last = base.with_suffix(".E03")
            second = base.with_suffix(".e02")
            base.touch()
            last.touch()
            self.assertRaises(SystemExit, reader.segments, base)
            second.touch()
            self.assertEqual(reader.segments(base), [base, second, last])
            self.assertRaises(SystemExit, reader.segments, second)

    def test_headers_tail_and_chunk_counts_must_agree(self):
        def segment(number, end):
            return NS(ewfheader=NS(segment_number=number), sections=[NS(type=end)], chunk_count=1)

        parts = [segment(1, b"next"), segment(2, b"done")]
        ewf = NS(segment=parts.__getitem__, volume=NS(chunk_count=2), open=Mock(return_value="ok"))
        self.assertEqual(reader.checked_stream(ewf, 2), "ok")
        self.assertRaises(SystemExit, reader.checked_stream, ewf, 1)
        parts[1] = segment(3, b"done")
        self.assertRaises(SystemExit, reader.checked_stream, ewf, 2)
        parts[1] = segment(2, b"done")
        ewf.volume.chunk_count = 3
        self.assertRaises(SystemExit, reader.checked_stream, ewf, 2)
        ewf.open.assert_called_once()

    def test_truncated_image_emits_no_results_and_is_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "截断.E01"
            content = b"EVF\t\r\n\xff\x00\x01\x01\x00\x00\x00"
            path.write_bytes(content)
            before = path.stat().st_mtime_ns
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", reader.__file__, str(path)],
                capture_output=True, timeout=15, check=False,
            )
            self.assertEqual(result.returncode, 15)
            self.assertEqual(result.stdout, b"")
            self.assertEqual(path.read_bytes(), content)
            self.assertEqual(path.stat().st_mtime_ns, before)

    def test_partition_counts_distinguish_boot_types_from_unknown(self):
        parts = [
            NS(number=i, type=guid, open=lambda: io.BytesIO(bytes(2048)))
            for i, guid in enumerate([*reader.BOOT_PARTITIONS, "unknown"], 1)
        ]
        counts = dict(bios=0, efi=0, unrecognized=0, skipped=0)
        with patch.object(reader, "Disk", return_value=NS(partitions=parts)):
            self.assertEqual(list(reader.roots(io.BytesIO(b""), counts)), [])
        self.assertEqual(counts, dict(bios=1, efi=1, unrecognized=1, skipped=0))

    def test_only_regular_files_and_directories_are_traversed(self):
        entries = [NS(filename=name, filetype=mode) for name, mode in (
            ("..", stat.S_IFDIR), ("s/link", stat.S_IFREG), ("link", stat.S_IFLNK),
            ("device", stat.S_IFBLK), ("etc", stat.S_IFDIR), ("regular", stat.S_IFREG),
        )]
        root = NS(filetype=stat.S_IFDIR, iterdir=lambda: iter(entries))
        tree = reader.Tree(NS(root=root))
        self.assertEqual(set(tree.list("/")), {"etc", "regular"})

    def test_detect_source_changes_before_publishing(self):
        with patch.object(reader, "segments", return_value=[Path("sample.E01")]), \
                patch.object(reader, "regular", side_effect=[(32, 10), (32, 11)]), \
                patch.object(Path, "open", return_value=io.BytesIO(b"")), \
                patch.object(reader, "EWF"), \
                patch.object(reader, "checked_stream", return_value=NS(size=1024)), \
                patch.object(reader, "roots", return_value=[]):
            with self.assertRaises(SystemExit) as error:
                reader.read_image(Path("sample.E01"))
        self.assertEqual(error.exception.code, 14)
