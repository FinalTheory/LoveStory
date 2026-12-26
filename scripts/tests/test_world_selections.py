import json
from datetime import date, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from build_timeline import render_entry, world_page, perspective_gallery
from world_selections import capture_day, matched_groups, selections


def comment(role, text):
    return {"author_style": role, "author": role, "text": text, "date": None}


def photo(key, day, point, *, comments=(), reactions=()):
    return {
        "asset_id": key, "kind": "photo", "media": f"{key}.jpg", "media_signatures": {},
        "date": f"{day}T20:30:00+00:00", "point": point,
        "comments": list(comments), "reactions": list(reactions),
    }


class WorldSelectionsTest(unittest.TestCase):
    def test_local_capture_day_uses_photo_offset(self):
        entry = {"date": "2026-12-27T01:00:00+00:00", "capture_offset_seconds": -8 * 3600}
        self.assertEqual(capture_day(entry, timezone.utc), date(2026, 12, 26))
        self.assertEqual(capture_day({**entry, "capture_offset_seconds": None}, timezone.utc), date(2026, 12, 27))

    def test_choices_require_an_emoji_and_known_author(self):
        entry = photo("a", "2026-12-26", (50.1, -122.9), comments=[
            comment("partner", "👩🏽‍🚀"), comment("partner", "My reflection"),
            comment("self", "No emoji from me"), comment("unknown", "🌲"),
        ])
        self.assertEqual(selections(entry), {"partner"})

    def test_clusters_do_not_cross_dates_or_chain_distant_photos(self):
        items = [
            photo("a", "2026-12-26", (0, 0), comments=[comment("partner", "🌲")]),
            photo("b", "2026-12-26", (0, 0.044), comments=[comment("self", "❄️")]),
            photo("c", "2026-12-26", (0, 0.046), comments=[comment("self", "🍂")]),
            photo("d", "2026-12-27", (0, 0), comments=[comment("self", "❤️")]),
        ]
        candidates = [
            {"entry": item, "point": item["point"], "day": capture_day(item, timezone.utc),
             "choices": selections(item)}
            for item in reversed(items)
        ]
        groups = matched_groups(candidates)
        self.assertEqual([[p["entry"]["asset_id"] for p in group] for group in groups], [["a", "b"]])

    def test_static_gallery_has_both_columns_all_choices_and_memory_links(self):
        entries = [
            photo("a", "2026-12-26", (50.1, -122.9), comments=[
                comment("partner", "❄️ <Her reflection>"), comment("self", "My reflection"),
            ], reactions=[{"emoji_encoded": "👍", "author_style": "self"}]),
            photo("b", "2026-12-26", (50.102, -122.9), comments=[comment("partner", "🌲")]),
            photo("c", "2026-12-26", None, comments=[comment("partner", "❤️")]),
        ]
        points = {row["asset_id"]: row["point"] for row in entries}
        with TemporaryDirectory() as directory, \
             patch("build_timeline.photo_coordinates", side_effect=lambda path: points[path.stem]), \
             patch("build_timeline.world_thumbnail", return_value="/cover.jpg"):
            stage = Path(directory)
            _, count = world_page(entries, stage)
            self.assertEqual(count, 1)
            markers = json.loads((stage / "world-data.json").read_text())
            detail = (stage / markers[0]["href"].removeprefix("/")).read_text()
            self.assertIn("Through her eyes", detail)
            self.assertIn("Through my eyes", detail)
            self.assertEqual(detail.count('href="/#memory-a"'), 2)
            self.assertEqual(detail.count('href="/#memory-b"'), 1)
            self.assertNotIn('#memory-c', detail)
            self.assertEqual(detail.count("My reflection"), 2)
            self.assertIn("&lt;Her reflection&gt;", detail)

    def test_multiple_comments_and_empty_photos_on_both_pages(self):
        entry = photo("photo", "2026-12-26", (0, 0), comments=[
            comment("self", "First 🌲"), comment("partner", "Second"),
            comment("self", "Third"),
        ], reactions=[{"emoji_encoded": "👍", "author_style": "self", "author": "self"}])
        for empty in (False, True):
            if empty:
                entry["comments"] = []
            gallery = perspective_gallery([{"entry": entry, "choices": selections(entry), "memory": "/"}])
            with patch("build_timeline.web_media", return_value=("a.jpg", None, None, (10, 10))):
                timeline = render_entry(entry, None)
            for page in (gallery, timeline):
                self.assertEqual(page.count("<blockquote>"), 0 if empty else 3)
                if not empty:
                    self.assertLess(page.index("First 🌲"), page.index("Second"))
                    self.assertLess(page.index("Second"), page.index("Third"))
