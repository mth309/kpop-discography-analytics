import os
import sqlite3
import tempfile
import unittest

import database


def setUpModule():
    database.DB_NAME = os.path.join(tempfile.gettempdir(), "test_restore_merge.db")
    if os.path.exists(database.DB_NAME):
        os.remove(database.DB_NAME)
    database.init_db()


def tearDownModule():
    for ext in ("", "-wal", "-shm"):
        p = database.DB_NAME + ext
        if os.path.exists(p):
            os.remove(p)


class TestRestorePreviewAndMerge(unittest.TestCase):
    def setUp(self):
        with database.get_connection() as conn:
            for tbl in ("tracks", "albums", "artist_members", "artist_watchlist", "artists"):
                conn.execute(f"DELETE FROM {tbl}")
            conn.commit()

    def _seed_current(self):
        database.commit_album_payload({
            "artist": "IVE",
            "title": "I'VE MINE",
            "release_date": "2023-10-13",
            "album_type": "EP",
            "tracks": [
                {"track_number": 1, "title": "Baddie", "rating": 4.5, "is_title_track": True, "track_type": "core", "last_scored_at": "2026-12-06T07:00:00Z"},
                {"track_number": 2, "title": "Off The Record", "rating": 3.5, "is_title_track": False, "track_type": "core", "last_scored_at": "2026-12-01T00:00:00Z"},
            ],
        })

    def test_preview_flags_older_backup_and_merge_keeps_latest_json(self):
        self._seed_current()
        older_json = {
            "artists": [{"id": 99, "name": "IVE", "artist_type": "group", "status": "Active"}],
            "albums": [{"id": 88, "artist_id": 99, "title": "I'VE MINE", "release_date": "2023-10-13", "album_type": "EP"}],
            "tracks": [
                {"id": 1, "album_id": 88, "track_number": 1, "title": "Baddie", "rating": 3.0, "is_title_track": 1, "track_type": "core", "last_scored_at": "2026-12-02T00:00:00Z"},
                {"id": 2, "album_id": 88, "track_number": 2, "title": "Off The Record", "rating": 3.5, "is_title_track": 0, "track_type": "core", "last_scored_at": "2026-12-01T00:00:00Z"},
            ],
        }
        prev = database.preview_catalog_restore("json", payload=older_json)
        self.assertTrue(prev["appears_older"])
        self.assertEqual(prev["newer_in_current"], 1)
        self.assertEqual(prev["newer_in_upload"], 0)

        # Now test mixed merge: Baddie older in upload (keep 4.5), Off The Record newer in upload (update to 5.0), plus new artist/album
        mixed_json = {
            "artists": [
                {"id": 99, "name": "IVE", "artist_type": "group", "status": "Active"},
                {"id": 100, "name": "aespa", "artist_type": "group", "status": "Active"},
            ],
            "albums": [
                {"id": 88, "artist_id": 99, "title": "I'VE MINE", "release_date": "2023-10-13", "album_type": "EP"},
                {"id": 89, "artist_id": 100, "title": "Whiplash", "release_date": "2024-10-21", "album_type": "EP"},
            ],
            "tracks": [
                {"id": 1, "album_id": 88, "track_number": 1, "title": "Baddie", "rating": 3.0, "is_title_track": 1, "track_type": "core", "last_scored_at": "2026-12-02T00:00:00Z"},
                {"id": 2, "album_id": 88, "track_number": 2, "title": "Off The Record", "rating": 5.0, "is_title_track": 0, "track_type": "core", "last_scored_at": "2026-12-06T08:00:00Z"},
                {"id": 3, "album_id": 89, "track_number": 1, "title": "Whiplash", "rating": 5.0, "is_title_track": 1, "track_type": "core", "last_scored_at": "2026-12-06T08:00:00Z"},
            ],
        }
        prev_mix = database.preview_catalog_restore("json", payload=mixed_json)
        self.assertFalse(prev_mix["appears_older"])
        self.assertEqual(prev_mix["newer_in_upload"], 1)
        self.assertEqual(prev_mix["newer_in_current"], 1)
        self.assertEqual(prev_mix["only_in_upload_tracks"], 1)

        stats = database.merge_catalog_from_backup("json", payload=mixed_json)
        self.assertEqual(stats["artists_added"], 1)
        self.assertEqual(stats["albums_added"], 1)
        self.assertEqual(stats["tracks_added"], 1)
        self.assertEqual(stats["tracks_updated"], 1)

        with database.get_connection() as conn:
            rows = {r["title"]: r["rating"] for r in conn.execute("SELECT title, rating FROM tracks").fetchall()}
        self.assertEqual(rows["Baddie"], 4.5)
        self.assertEqual(rows["Off The Record"], 5.0)
        self.assertEqual(rows["Whiplash"], 5.0)

    def test_preview_and_merge_from_db_file(self):
        self._seed_current()
        inc_db = os.path.join(tempfile.gettempdir(), "test_restore_merge_inc.db")
        if os.path.exists(inc_db):
            os.remove(inc_db)
        try:
            conn = sqlite3.connect(inc_db)
            conn.executescript(
                """
                CREATE TABLE artists (id INTEGER PRIMARY KEY, name TEXT, debut_year INTEGER, generation TEXT, status TEXT, artist_type TEXT, parent_groups TEXT);
                CREATE TABLE albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT, release_date TEXT, album_type TEXT, mb_release_group_id TEXT);
                CREATE TABLE tracks (id INTEGER PRIMARY KEY, album_id INTEGER, track_number INTEGER, title TEXT, rating REAL, is_title_track INTEGER, track_type TEXT, notes TEXT, last_scored_at TEXT);
                INSERT INTO artists (id, name, status, artist_type) VALUES (1, 'IVE', 'Active', 'group');
                INSERT INTO albums (id, artist_id, title, release_date, album_type) VALUES (1, 1, 'I''VE MINE', '2023-10-13', 'EP');
                INSERT INTO tracks (id, album_id, track_number, title, rating, is_title_track, track_type, last_scored_at)
                VALUES (1, 1, 1, 'Baddie', 4.0, 1, 'core', '2026-12-06T09:00:00Z');
                """
            )
            conn.commit()
            conn.close()

            prev = database.preview_catalog_restore("db", source_db_path=inc_db)
            self.assertEqual(prev["newer_in_upload"], 1)
            stats = database.merge_catalog_from_backup("db", source_db_path=inc_db)
            self.assertEqual(stats["tracks_updated"], 1)
        finally:
            if os.path.exists(inc_db):
                os.remove(inc_db)


if __name__ == "__main__":
    unittest.main()
