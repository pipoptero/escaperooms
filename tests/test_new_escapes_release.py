"""Release guard for the five verified backlog additions and 2026 awards."""
import json
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
NEW_IDS = {
    "csi-investigacion-en-equipo", "the-monster",
    "experiencia-roble-los-siete-enanitos", "adrenalina",
    "academia-de-detectives",
}
OFFICIAL_HOSTS = {
    "csi-investigacion-en-equipo": "openmindroomescape.es",
    "the-monster": "incognitoescape.es",
    "experiencia-roble-los-siete-enanitos": "colorsescaperoom.com",
    "adrenalina": "petraescaperoom.com",
    "academia-de-detectives": "openmindroomescape.es",
}


class NewEscapesReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))["catalogo"]
        cls.awards = json.loads((ROOT / "extra_awards.json").read_text(encoding="utf-8"))["awards"]

    def test_barcelona_booking_links_and_group_limits(self):
        for identity, slug, players, minutes, booking in [
            ("boomlab", "boomlab-by-xplota", 8, 75, "https://xplotaexperience.com/reservar"),
            ("radios-novikov", "radios-novikov", 6, 120, "https://www.radiosnovikov.com/#reservas"),
        ]:
            room = next(r for r in self.catalog if r["id"] == identity)
            self.assertEqual((room["min_personas"], room["max_personas"], room["duracion"]), (2, players, minutes))
            self.assertEqual(room["max_personas_por_equipo"], players)
            html = (ROOT / "salas" / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn(f'href="{booking}"', html)
            self.assertIn(f'#room/{slug}"', html)

    def test_minimal_rooms_and_unique_identity(self):
        self.assertEqual(len(self.catalog), 1765)
        self.assertEqual(len({room["id"] for room in self.catalog}), len(self.catalog))
        rooms = {room["id"]: room for room in self.catalog}
        self.assertEqual(NEW_IDS, NEW_IDS & rooms.keys())
        for identity in NEW_IDS:
            room = rooms[identity]
            self.assertGreater(len(room["descripcion"]), 1000)
            self.assertTrue((ROOT / room["imagen"]).exists())
            self.assertTrue(room["web"].startswith("https://"))
            self.assertEqual(urlsplit(room["web"]).hostname, OFFICIAL_HOSTS[identity])
            self.assertFalse({"source_checkpoint", "raw_response", "external_source_id"} & room.keys())

    def test_2026_awards_have_exact_catalog_identity(self):
        rooms = {room["id"]: room for room in self.catalog}
        awards = [award for award in self.awards if award.get("source_id") == "10escapes"
                  and award.get("year") == 2026]
        self.assertEqual(len(awards), 244)
        self.assertEqual(len({(a["canonical_room_id"], a["category"], a["rank"])
                              for a in awards}), len(awards))
        for award in awards:
            room = rooms[award["canonical_room_id"]]
            self.assertEqual(award["room"], room["nombre"])
            if room["id"] == "evermore":
                # The 2026 listing credits the previous operator of this same game.
                self.assertEqual((award["room"], award["company"], award["category"], award["rank"]),
                                 ("Evermore", "Odisea Escape", "Top Room", 242))
                self.assertEqual(room["operador_anterior"], award["company"])
                self.assertEqual((room["empresa"], room["ciudad"]), ("Neverland Escape", "Terrassa"))
                self.assertEqual(room["web"], "https://neverlandescape.com/evermore/")
            else:
                self.assertEqual(award["company"], room["empresa"])
            self.assertEqual(award["source_url"], "https://10escapes.com/ganadores26/")


if __name__ == "__main__":
    unittest.main()
