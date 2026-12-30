import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.discover_covers import (
    Page,
    Path,
    Site,
    audit,
    json,
    read_input,
    safe,
    select,
    sha,
    visible,
)


class Detection(unittest.TestCase):
    host = "www.escapeplay.es"
    url = "https://www.escapeplay.es/room/"

    def test_whitelist(self):
        for url in [
            "http://www.escapeplay.es/",
            "https://www.escapeplay.es.other.test/",
            "https://escapecollector.com/",
            self.url + "?redirect=elsewhere",
            self.url + "login/",
        ]:
            self.assertFalse(safe(url, self.host))
        self.assertTrue(safe(self.url, self.host))

    def test_robots(self):
        with tempfile.TemporaryDirectory() as d:
            site = Site(self.host, Path(d), False)
            (
                Path(d) / (sha(b"https://www.escapeplay.es/robots.txt") + ".robots")
            ).write_text("User-agent: *\nDisallow: /room/")
            with self.assertRaisesRegex(ValueError, "denegado"):
                site.read(self.url)

    def test_403_stops_domain(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("scripts.discover_covers.build_opener") as op,
        ):
            op.return_value.open.side_effect = HTTPError(self.url, 403, "", {}, None)
            site = Site(self.host, Path(d), True)
            for url in (self.url, self.url + "other/"):
                with self.assertRaises(ValueError):
                    site.read(url)
            self.assertEqual(op.return_value.open.call_count, 1)

    def test_dedup(self):
        r = dict(id="a", nombre="Café", empresa="X", ciudad="Bilbao")
        self.assertEqual(
            [
                v["id"]
                for v in visible(
                    [r | dict(id="a-123456"), r, r | dict(id="b", ciudad="Murcia")]
                )
            ],
            ["a", "b"],
        )

    def test_evidence(self):
        def score(img, city="Murcia"):
            p = Page(self.url, ("<h1>Acampada</h1> Murcia " + img).encode())
            return select(dict(nombre="Acampada", ciudad=city), p)[0]

        img = '<img data-src="/acampada.jpg" alt="Acampada">'
        self.assertGreaterEqual(score(img), 90)
        self.assertLess(score(img, "Madrid"), 80)
        self.assertLess(score('<meta property="og:image" content="/acampada.jpg">'), 80)
        for kind in ["logo", "pista", "candado", "spoiler", "precios", "junior"]:
            self.assertEqual(score(img.replace(".jpg", "-" + kind + ".jpg")), 0)
        self.assertEqual(score('<img src="https://example.com/acampada.jpg">'), 0)

    def test_snapshot(self):
        rooms, known = read_input()
        self.assertTrue(set(known).issubset({r["id"] for r in rooms}))
        self.assertEqual(len(rooms), len({r["id"] for r in rooms}))
        with (
            tempfile.TemporaryDirectory() as d,
            patch("scripts.discover_covers.build_opener") as op,
        ):
            with self.assertRaises(ValueError):
                audit(Path(d), Path(d), ["x", "x"])
            existing = [r["id"] for r in rooms if r["imagen"]][:2]
            audit(Path(d), Path(d), existing, True, True)
            self.assertTrue(
                all(
                    x["estado"] == "existente"
                    for x in json.loads((Path(d) / "auditoria.json").read_text())
                )
            )
            op.assert_not_called()

    def test_duplicate_bytes_and_existing(self):
        import scripts.discover_covers as detector

        rows = [
            dict(
                id=str(i),
                nombre="Acampada",
                empresa="Escape Play",
                ciudad="Murcia",
                web=self.url + str(i),
                imagen="",
            )
            for i in range(2)
        ]
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(detector, "read_input", return_value=(rows, {})),
        ):
            out = Path(d)
            (
                out / (sha(b"https://www.escapeplay.es/robots.txt") + ".robots")
            ).write_bytes(b"")
            for r in rows:
                src = "/acampada-" + r["id"] + ".png"
                (out / (sha(r["web"].encode()) + ".page")).write_text(
                    '<h1>Acampada</h1> Murcia<img alt="Acampada" src="' + src + '">'
                )
                (
                    out / (sha(("https://" + self.host + src).encode()) + ".image")
                ).write_bytes(b"same fixture")
            with patch.object(detector, "evaluate", return_value=("400x600", True)):
                audit(out, out, ["0", "1"], False, True)
            self.assertEqual(
                ["duplicada"] * 2,
                [x["estado"] for x in json.loads((out / "auditoria.json").read_text())],
            )

    def test_shared_page(self):
        import scripts.discover_covers as detector

        rows = [
            dict(
                id=str(i),
                nombre="Acampada",
                empresa="Escape Play",
                ciudad=c,
                web=self.url,
                imagen="",
            )
            for i, c in enumerate(("Murcia", "Madrid"))
        ]
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(detector, "read_input", return_value=(rows, {})),
        ):
            out = Path(d)
            (
                out / (sha(b"https://www.escapeplay.es/robots.txt") + ".robots")
            ).write_bytes(b"")
            (out / (sha(self.url.encode()) + ".page")).write_text(
                '<h1>Acampada</h1> Madrid Murcia<img src="/acampada.jpg">'
            )
            audit(out, out, ["0", "1"])
            self.assertTrue(
                all(
                    not x["candidata"]
                    for x in json.loads((out / "auditoria.json").read_text())
                )
            )
