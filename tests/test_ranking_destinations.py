from pathlib import Path
import re
import unittest

from scripts import build_seo_pages as seo


class RankingLinksTest(unittest.TestCase):
    def test_destinations_and_generated_deep_links(self):
        rows = seo.ranked_rooms(seo.read_json(seo.ROOT / "data.json", {}))
        catalog = {r["id"]: r for r in seo.catalog_rooms()}
        records = seo.catalog_seo_rows({}, rows)
        seo.assign_seo_room_slugs(records)
        page = (seo.ROOT / "ranking/index.html").read_text(encoding="utf8")
        urls = re.findall(r'class="rank-link" href="([^"]+)"', page)
        self.assertEqual(len(urls), len(rows))
        for row, url in zip(rows, urls):
            dest = seo.ranking_destination(row, catalog)
            slug = seo.seo_room_url_slug(dest)
            self.assertEqual(url, seo.site_url(f"/salas/{slug}/"))
            if row["key"] in seo.RANKING_DESTINATIONS:
                detail = (seo.ROOT / "salas" / slug / "index.html").read_text(encoding="utf8")
                self.assertIn(f'#room/{dest["id"]}"', detail)
                self.assertIn(dest["empresa"].strip().lower(), detail.lower())
        for key, expected in (("pesadillas", "pesadillas-827641"),
                              ("las_reliquias_de_judy", "las-reliquias-de-judy-692401"),
                              ("la_entrevista", "la-entrevista-mataro")):
            self.assertEqual(seo.RANKING_DESTINATIONS[key], expected)

    def test_rejects_crossed_operator(self):
        row = {"key": "pesadillas", "rating": {"room": {"empresa": "Golden Pop"}}}
        with self.assertRaises(ValueError):
            seo.ranking_destination(row, {"pesadillas-827641": {"empresa": "Pesadillas Escape Room"}})
