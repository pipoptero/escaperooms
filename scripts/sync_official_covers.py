"""Verify the inline catalog map, or regenerate just that block with --write."""

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = "// BEGIN official covers (scripts/sync_official_covers.py)"
END = "// END official covers"


def render(html, covers):
    if html.count(START) != 1 or html.count(END) != 1:
        raise ValueError("Missing or repeated manifest boundaries")
    prefix, rest = html.split(START)
    _, suffix = rest.split(END)
    lines = [START, "const officialCatalogCovers = new Map(["]
    for key, item in sorted(covers.items()):
        path = item["path"]
        if (
            not re.fullmatch(r"images/official/[a-z0-9-]+\.(jpg|webp|png)", path)
            or Path(path).stem != key
        ):
            raise ValueError(f"Invalid cover path for {key}")
        if (
            hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            != item["sha256_variante"]
        ):
            raise ValueError(f"Cover checksum mismatch for {key}")
        width, height = map(int, item["resolucion"].split("x"))
        lines.append(
            f"  ['{key}', {{src: '{path}', portrait: {str(height > width).lower()}}}],"
        )
    return prefix + "\n".join([*lines, "]);", END]) + suffix


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(
        (ROOT / "scripts/official_covers.json").read_text(encoding="utf8")
    )
    target = ROOT / "index.html"
    current = target.read_text(encoding="utf8")
    expected = render(current, manifest["covers"])
    if current != expected:
        if not args.write:
            raise SystemExit("Run python scripts/sync_official_covers.py --write")
        target.write_text(expected, encoding="utf8", newline="\n")
