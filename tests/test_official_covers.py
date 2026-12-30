import hashlib
import json
import unittest
from pathlib import Path

from scripts.sync_official_covers import render

ROOT = Path(__file__).resolve().parents[1]


class OfficialCovers(unittest.TestCase):
    def test_identity_and_artwork(self):
        covers = json.loads(
            (ROOT / "scripts/official_covers.json").read_text(encoding="utf8")
        )["covers"]
        catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf8"))[
            "catalogo"
        ]
        app = (ROOT / "index.html").read_text(encoding="utf8")
        pages = [
            p.read_text(encoding="utf8") for p in (ROOT / "salas").glob("*/index.html")
        ]
        self.assertEqual(app, render(app, covers))
        for key, item in covers.items():
            with self.subTest(room=key):
                (room,) = [r for r in catalog if r["id"] == key]
                self.assertEqual(
                    (room["nombre"], room["empresa"], room["ciudad"]),
                    (item["nombre"], item["operador"], item["ciudad"]),
                )
                path = item["path"]
                self.assertEqual(int(item["peso_bytes"]), (ROOT / path).stat().st_size)
                self.assertEqual(
                    hashlib.sha256((ROOT / path).read_bytes()).hexdigest(),
                    item["sha256_variante"],
                )
                if not room.get("imagen"):
                    (page,) = [html for html in pages if path in html]
                    self.assertIn(f'#room/{key}"', page)
                    self.assertIn("object-fit:scale-down", page)
