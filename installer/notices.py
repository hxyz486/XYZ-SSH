"""Collect upstream notices missing from the frozen Python runtime."""
from importlib.metadata import distribution
from pathlib import Path
import sys


def collect(destination: Path):
    # Other distributions retain their original .dist-info/licenses directories.
    packages = (
        "asn1crypto", "bcrypt", "cffi", "pyasn1", "PyInstaller", "PyNaCl",
        "python-dateutil", "pywin32", "PyYAML", "tzdata",
    )
    sections = []
    for name in packages:
        dist = distribution(name)
        files = [
            path for path in dist.files or ()
            if path.name.lower().startswith(("license", "copying", "notice", "authors"))
            and (name != "pywin32" or str(path) == "win32/license.txt")
        ]
        if not files:
            raise RuntimeError(f"Missing upstream notices for {name}")
        for path in sorted(files):
            header = f"{name} {dist.version} / {path.name}"
            sections.append(f"{header}\n{'=' * len(header)}\n\n{path.read_text(encoding='utf-8-sig')}")
    (destination / "python-third-party.txt").write_text(
        "\n\n".join(sections), encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    collect(Path(sys.argv[1]))
