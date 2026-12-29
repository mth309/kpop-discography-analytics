import os
import tempfile
import unittest

import database


def setUpModule():
    database.DB_NAME = os.path.join(tempfile.gettempdir(), "test_app_settings.db")
    if os.path.exists(database.DB_NAME):
        os.remove(database.DB_NAME)
    database.init_db()


def tearDownModule():
    for ext in ("", "-wal", "-shm"):
        p = database.DB_NAME + ext
        if os.path.exists(p):
            os.remove(p)


class TestAppSettingsAndFisherJenks(unittest.TestCase):
    def setUp(self):
        with database.get_connection() as conn:
            for tbl in ("tracks", "albums", "artist_members", "artist_watchlist", "artists", "app_settings"):
                conn.execute(f"DELETE FROM {tbl}")
            conn.commit()

    def test_defaults_update_and_reset(self):
        defaults = database.get_app_settings()
        self.assertEqual(defaults["hit_threshold"], 3.5)
        self.assertEqual(defaults["rookie_gate_tracks"], 12)
        self.assertEqual(defaults["country_codes"], "KR, JP, INTL")
        self.assertEqual(defaults["tier_list"]["mode"], "auto")
        self.assertEqual(defaults["category_leaders"]["cards"], ["perfect_rate", "title_avg", "bside_avg", "best_album"])

        updated = database.update_app_settings({
            "hit_threshold": 4.0,
            "rookie_gate_tracks": 10,
            "country_codes": " kr, jp, japan, 12, ph, KR, intl, too_long ",
            "deep_dive": {"cards": ["qwar", "volume"]},
            "tier_list": {"show_tier_list": False},
            "category_leaders": {"cards": ["perfect_rate", "title_avg", "bside_avg", "best_album", "hit_rate", "qwar_rate"]},
        })
        self.assertEqual(updated["hit_threshold"], 4.0)
        self.assertEqual(updated["rookie_gate_tracks"], 10)
        self.assertEqual(updated["country_codes"], "KR, JP, PH, INTL")
        self.assertEqual(updated["deep_dive"]["cards"], ["qwar", "volume"])
        self.assertFalse(updated["tier_list"]["show_tier_list"])
        self.assertEqual(len(updated["category_leaders"]["cards"]), 6)

        # Per-section reset resets dashboards without touching app_wide or deep_dive
        sec_reset = database.reset_app_settings(section="dashboards")
        self.assertEqual(sec_reset["hit_threshold"], 4.0)
        self.assertEqual(sec_reset["country_codes"], "KR, JP, PH, INTL")
        self.assertEqual(sec_reset["deep_dive"]["cards"], ["qwar", "volume"])
        self.assertTrue(sec_reset["tier_list"]["show_tier_list"])
        self.assertEqual(sec_reset["category_leaders"]["cards"], ["perfect_rate", "title_avg", "bside_avg", "best_album"])

        reloaded = database.get_app_settings()
        self.assertEqual(reloaded["hit_threshold"], 4.0)

        reset = database.reset_app_settings()
        self.assertEqual(reset["hit_threshold"], 3.5)
        self.assertEqual(reset["rookie_gate_tracks"], 12)
        self.assertEqual(reset["country_codes"], "KR, JP, INTL")

    def test_dynamic_hit_threshold_parity_between_deep_dive_and_dashboard(self):
        database.commit_album_payload({
            "artist": "Test Group",
            "title": "Test EP",
            "release_date": "2024-05-01",
            "album_type": "EP",
            "mb_release_group_id": "rg-settings-1",
            "tracks": [
                {"track_number": 1, "title": "Track A", "rating": 4.0, "is_title_track": True, "track_type": "core"},
                {"track_number": 2, "title": "Track B", "rating": 3.5, "is_title_track": False, "track_type": "core"},
            ],
        })

        # At default 3.5 threshold: 2/2 = 100.0%
        dash_35 = database.get_all_artists_summary()[0]
        deep_35 = database.get_artist_summary_metrics("Test Group")
        self.assertEqual(dash_35["overall_hit_rate"], 100.0)
        self.assertEqual(deep_35["overall_hit_rate"], 100.0)

        # Raise hit_threshold to 4.0: 1/2 = 50.0%
        database.update_app_settings({"hit_threshold": 4.0})
        dash_40 = database.get_all_artists_summary()[0]
        deep_40 = database.get_artist_summary_metrics("Test Group")
        self.assertEqual(dash_40["overall_hit_rate"], 50.0)
        self.assertEqual(deep_40["overall_hit_rate"], 50.0)

    def test_fisher_jenks_exact_breaks_and_sample_guard(self):
        # 5 clear clusters: ~20, ~40, ~60, ~80, ~100
        vals = [18.0, 21.0, 39.0, 41.0, 59.0, 62.0, 79.0, 82.0, 98.0, 104.0]
        breaks = database.fisher_jenks_breaks(vals, num_classes=5)
        self.assertEqual(breaks, {"S": 90.0, "A": 70.0, "B": 50.0, "C": 30.0})

        # Empty / small catalog triggers sample-size fallback
        resolved = database.compute_tier_cutoffs_from_catalog(summary_rows=[])
        self.assertTrue(resolved["group"]["used_fallback"])
        self.assertTrue(resolved["solo"]["used_fallback"])
        self.assertEqual(resolved["group"]["sample_count"], 0)

    def test_qwar_benchmarks_auto_fisher_jenks_and_fallback(self):
        # 4 clear clusters across 8 ranked artists
        fake_rows = [
            {"total_rated_tracks": 20, "compacted_qwar": 25.0, "qwar_per_track": 0.6},
            {"total_rated_tracks": 20, "compacted_qwar": 30.0, "qwar_per_track": 0.7},
            {"total_rated_tracks": 20, "compacted_qwar": 55.0, "qwar_per_track": 1.1},
            {"total_rated_tracks": 20, "compacted_qwar": 60.0, "qwar_per_track": 1.2},
            {"total_rated_tracks": 20, "compacted_qwar": 85.0, "qwar_per_track": 1.6},
            {"total_rated_tracks": 20, "compacted_qwar": 90.0, "qwar_per_track": 1.7},
            {"total_rated_tracks": 20, "compacted_qwar": 115.0, "qwar_per_track": 2.1},
            {"total_rated_tracks": 20, "compacted_qwar": 125.0, "qwar_per_track": 2.2},
        ]
        res = database.compute_qwar_benchmarks_from_catalog(summary_rows=fake_rows)
        self.assertFalse(res["catalogTotal"]["used_fallback"])
        self.assertFalse(res["qualityDensity"]["used_fallback"])
        ct = res["catalogTotal"]["cutoffs"]
        qd = res["qualityDensity"]["cutoffs"]
        self.assertTrue(ct["good"] < ct["great"] < ct["ultimate"] < ct["maxScale"])
        self.assertTrue(qd["good"] < qd["great"] < qd["ultimate"] < qd["maxScale"])

        # Fewer than 8 artists triggers fallback
        res_small = database.compute_qwar_benchmarks_from_catalog(summary_rows=fake_rows[:3])
        self.assertTrue(res_small["catalogTotal"]["used_fallback"])
        self.assertTrue(res_small["qualityDensity"]["used_fallback"])


if __name__ == "__main__":
    unittest.main()
