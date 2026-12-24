import sqlite3
import time
import unittest

from backend.core.career_exports import StaleDataError, create_export
from backend.core.experience import experience_requirements
from backend.core.location import clean_location, parse_country
from backend.core.storage import init_db, mark_dismissed, save_job, with_merged_siblings

BODY = "Build and operate data pipelines for the analytics platform. " * 8


class ReviewFixTests(unittest.TestCase):
    def db(self):
        conn = sqlite3.connect(":memory:")
        init_db(conn)
        return conn

    def test_plus_spelled_out(self):
        self.assertEqual(experience_requirements("Requires 18 plus years of experience in banking", "")[0], 18)

    def test_city_spellings_collapse(self):
        for text in ("Bangalore", "Bengaluru, KA, IN", "Bengaluru Urban, Karnataka, India, 560103"):
            self.assertEqual(clean_location(text), "Bengaluru, Karnataka, India")

    def test_foreign_city_without_country(self):
        self.assertEqual(parse_country("London"), "United Kingdom")
        self.assertEqual(parse_country("Pune"), "Unknown")

    def test_repeats_share_merge_key_and_dismiss_together(self):
        conn = self.db()
        for i, city in enumerate(("Pune", "Mumbai")):
            save_job(conn, f"a:{i}", {"company": "a", "title": "Data Engineer", "location": city, "url": f"u{i}", "description": BODY}, "s")
        save_job(conn, "a:9", {"company": "a", "title": "Data Engineer", "location": "Pune", "url": "u9", "description": BODY + "different"}, "s")
        self.assertEqual(with_merged_siblings(conn, ["a:0"]), {"a:0", "a:1"})
        mark_dismissed(conn, "a:1")
        self.assertEqual(dict(conn.execute("SELECT id, dismissed FROM jobs")), {"a:0": 1, "a:1": 1, "a:9": 0})

    def test_short_descriptions_never_merge(self):
        conn = self.db()
        for i in range(2):
            save_job(conn, f"b:{i}", {"company": "b", "title": "T", "location": "Pune", "url": f"u{i}", "description": "short"}, "s")
        self.assertEqual(with_merged_siblings(conn, ["b:0"]), {"b:0"})

    def test_stale_export_needs_override(self):
        conn = self.db()
        save_job(conn, "c:1", {"company": "c", "title": "T", "location": "Pune", "url": "u", "description": BODY}, "s")
        conn.execute("UPDATE jobs SET last_seen = ?", (int(time.time()) - 5 * 86400,))
        conn.execute("CREATE TABLE IF NOT EXISTS career_export_items(batch_id, job_id, ordinal)")
        summary = {"c:1": {"display_company": "C", "skills": [], "experience_years": -1, "preferred_experience_years": -1,
                           "match_pct": None}}
        with self.assertRaises(StaleDataError):
            create_export(conn, ["c:1"], summary, {}, 50)
        payload = create_export(conn, ["c:1"], summary, {}, 50, allow_stale=True)
        self.assertEqual(payload["data_freshness"]["stale_count"], 1)
        self.assertEqual(payload["jobs"][0]["experience_group"], "unknown")


if __name__ == "__main__":
    unittest.main()
