import unittest
from scripts import build_seo_pages as seo


class SherlockIdentityTests(unittest.TestCase):
    def test_distinct_ratings_and_locations(self):
        data = seo.read_json(seo.ROOT / "data.json", {})
        rows = seo.ranked_rooms(data)
        pages = seo.catalog_seo_rows(data, rows)
        seo.assign_seo_room_slugs(pages)
        cases = [
            ('sherlock-holmes-831511', 'Secretorum', 'Oropesa del Mar', 8.8, 34),
            ('sherlock-holmes', 'Maximum Escape', 'Barcelona', 8.99, 20),
        ]
        for key, company, city, score, votes in cases:
            matches = [item for item in pages if item["room"].get("id") == key]
            self.assertEqual(len(matches), 1)
            item = matches[0]
            room, rating = item["room"], item["rating"]
            self.assertEqual((room["empresa"], room["ciudad"]), (company, city))
            self.assertEqual(rating["global_score"], score)
            self.assertEqual(rating["sources"]["todoescaperooms"]["votes"], votes)
            self.assertEqual(rating["room"]["empresa"], company)
            page = (seo.ROOT / 'salas' / seo.seo_room_url_slug(room) / 'index.html').read_text(encoding='utf8')
            self.assertIn(f'{votes} votos', page)
            self.assertIn(f'"addressLocality": "{city}"', page)
            if company == 'Secretorum':
                self.assertFalse(seo.exact_room_location(room))
                self.assertNotIn('Carrer Girona', page)
                self.assertNotIn('Barcelona', page)
                self.assertNotIn('En pausa', page)
                self.assertIn('#room/sherlock-holmes-831511"', page)
        legacy = seo.sherlock_legacy_page()
        self.assertIn('noindex', legacy)
        self.assertNotIn('http-equiv="refresh"', legacy)
        self.assertIn('Secretorum · Oropesa del Mar', legacy)
        self.assertIn('Maximum Escape · Barcelona', legacy)
