"""Fixes for problems found in the live collection of 24 December 2026. No network."""
import sqlite3
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend import config
from backend.core import storage
from backend.core.experience import experience_requirements
from backend.core.location import clean_location, is_india_or_unknown, parse_country
from backend.fetchers import avature, barclays, employer_portals, ibm, indiamart, infoedge


class DeadlineTests(unittest.TestCase):
    def test_barclays_uses_the_run_clock(self):
        def html(number, ids):
            cards = "".join(f'<div><a data-job-id="{i}" href="/job/{i}">Engineer</a>'
                            '<div class="job-location">Pune, India</div></div>' for i in ids)
            return (f'<div id="search-results" data-current-page="{number}" data-total-results="2" '
                    f'data-total-pages="2"><section id="search-results-list">{cards}</section></div>')

        def get(url):
            if url == barclays.SEARCH_URL:
                return html(1, [1])
            return html(2, [2]) if url.endswith("?p=2") else '<div class="ats-description">Python</div>'
        with patch.object(barclays, "_get", side_effect=get):
            result = barclays.collect(deadline=time.monotonic() + 60)
        self.assertEqual((result.status, [j["description"] for j in result]), ("ok", ["Python", "Python"]))
        with patch.object(barclays, "_get", side_effect=get):
            self.assertEqual(barclays.collect(deadline=time.monotonic() - 1).status, "partial")

    def test_avature_skips_stored_descriptions(self):
        listing = ('<p>2 results</p>' + "".join(
            f'<article class="article--result"><a href="https://x.test/jobs/JobDetail/a/{i}">Job {i}</a>'
            '<span class="list-item-location">Mumbai</span></article>' for i in (1, 2)))
        asked = []

        def get(_session, url, **_kw):
            if "SearchJobs" in url:
                return listing
            asked.append(url)
            return ('<h2 class="title--11">Job 2</h2>'
                    '<div class="article__content__view__field">Full text</div>')
        cfg = {"company": "acme", "kind": "avature", "host": "x.test", "path": "/jobs", "query": ""}
        with patch.object(avature, "get_text", get):
            result = employer_portals.collect([cfg], known={"acme:1": "Mumbai"})
        self.assertEqual(result.status, "ok")
        self.assertEqual(asked, ["https://x.test/jobs/JobDetail?jobId=2"])
        self.assertTrue(result[0]["_description_known"])
        self.assertEqual(result[1]["description"], "Full text")

    def test_visa_descriptions_are_enabled(self):
        self.assertTrue(next(c for c in config.WORKDAY if c["company"] == "visa")["fetch_details"])


class IbmRefusalTests(unittest.TestCase):
    def run_details(self, reply, count=50):
        jobs = [{"source_id": str(i), "description": "Body"} for i in range(count)]
        errors = []
        with patch.object(ibm, "get_text", side_effect=reply) as get:
            ibm._add_experience(None, jobs, None, errors)
        return jobs, errors, get.call_count

    def test_bot_check_is_a_failure_and_stops_requests(self):
        for body in ("", None, "<script>window.awsWafCookieDomainList=[]</script>"):
            with self.subTest(body=body):
                jobs, errors, calls = self.run_details(lambda *_a, body=body: body)
                self.assertEqual(calls, ibm.MAX_DETAIL_REFUSALS)
                self.assertIn("bot check or empty page", errors[0])
                self.assertEqual(jobs[0]["description"], "Body")

    def test_served_pages_are_all_read(self):
        jobs, errors, calls = self.run_details(lambda *_a: "<strong>Years of Experience:</strong><br>5 - 7")
        self.assertEqual((calls, errors), (50, []))
        self.assertTrue(all("Years of Experience: 5 - 7" in j["description"] for j in jobs))


class DescriptionSourceTests(unittest.TestCase):
    def test_indiamart_reads_every_page(self):
        def reply(url, params=None, **_kw):
            response = MagicMock()
            if "getCustomerId" in url:
                response.json.return_value = {"positions": [{"id": "a", "description": "<p>A</p>"}], "loadMore": True}
            else:
                self.assertEqual(params, {"lastPosId": "a"})
                response.json.return_value = {"jobs": {"positions": [{"id": "b", "description": "B"}]}, "showLoadMore": False}
            return response
        with patch.object(indiamart.requests, "get", side_effect=reply), patch.object(indiamart.time, "sleep"):
            self.assertEqual(indiamart._position_descriptions("indiamart", {"a", "b"}), {"a": "A", "b": "B"})

    def test_infoedge_sends_the_posting_slug(self):
        self.assertEqual(infoedge._slug("https://careers.infoedge.com/infoedge/jobview/analyst-pune-1?id=7"), "analyst-pune-1")
        script = (Path(__file__).resolve().parents[2] / "scripts/career/zwayam_http.ps1").read_text(encoding="utf-8")
        for field in ("jobUrl=$taskSlug", "externalSource='CareerSite'", "campusUrl='empty'"):
            self.assertIn(field, script)


class ExperienceHistoryTests(unittest.TestCase):
    def test_company_history_is_not_a_requirement(self):
        for text in (
            "For over 50 years, organizations have trusted SAP to bring out their best.",
            "With more than 135 years of financial experience and over 24,000 partners, we serve clients.",
            "One of the largest lenders in the world, with over 40 years of experience and more than 250 clients.",
            "Candidates below 25 years of age are preferred.",
            "Experience: 58 Years",
        ):
            with self.subTest(text=text):
                self.assertEqual(experience_requirements(text, "Analyst"), (None, None))

    def test_real_requirements_survive(self):
        for text, years in (
            ("For over 50 years, organizations have trusted SAP. 5+ years of experience required.", 5),
            ("REQ 39118- 8+ years of relevant QA/testing experience.", 8),
            ("Minimum 18 years of experience is required", 18),
            ("25+ years of experience in VLSI", 25),
            ("We need someone with over 20 years of experience in banking", 20),
            ("more than 5 years of experience in Java", 5),
        ):
            with self.subTest(text=text):
                self.assertEqual(experience_requirements(text, "Analyst")[0], years)

    def test_saved_values_are_rechecked_once_without_undismissing(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            storage.init_db(conn)
            conn.executemany("INSERT INTO jobs (id, experience_years, dismissed) VALUES (?,?,?)",
                             [("sap", 50, 1), ("ok", 3, 0), ("none", -1, 0)])
            self.assertEqual(storage.requeue_suspect_experience(conn), 1)
            self.assertEqual(conn.execute("SELECT id, experience_years, dismissed FROM jobs ORDER BY id").fetchall(),
                             [("none", -1, 0), ("ok", 3, 0), ("sap", None, 1)])
            conn.execute("UPDATE jobs SET experience_years = 12 WHERE id='sap'")
            self.assertEqual(storage.requeue_suspect_experience(conn), 0)


class LocationTests(unittest.TestCase):
    def test_foreign_forms_are_rejected(self):
        for text in ("GB-London", "AU-Sydney", "FutureSite-DE-Berlin", "Hybrid - London", "SF, NYC", "Dublin/London",
                     "Central, HK, HK", "Zagreb, HRV", "Viet Nam", "Armenia, Armenia", "10101 Lusaka, Zambia"):
            with self.subTest(text=text):
                self.assertFalse(is_india_or_unknown(text))

    def test_possible_india_postings_are_kept(self):
        for text in ("IN-Pune", "Bangalore, Dubai, London", "Delhi", "CH-Chandigarh", "Koregaon Park", "Remote"):
            with self.subTest(text=text):
                self.assertTrue(is_india_or_unknown(text))
        self.assertEqual(parse_country("Indianapolis, IN"), "United States")

    def test_indian_city_forms_collapse(self):
        for text in ("IN - Bengaluru, India", "Bengaluru, Karnātaka, India", "India, Bangalore, RMZ", "India - Bangalore",
                     "MUFG Global Service Private Ltd. - Bengaluru (BCIT), India", "IN-Bangalore-MSO"):
            with self.subTest(text=text):
                self.assertEqual(clean_location(text), "Bengaluru, Karnataka, India")
        self.assertEqual(clean_location("Chennai, Tamil Nadu, India, Bengaluru, Karnataka, India"),
                         "Chennai, Tamil Nadu, India; Bengaluru, Karnataka, India")
        for unchanged in ("Bengaluru, India - Remote", "London, New York, Bangalore, India", "Karnataka, India"):
            self.assertEqual(clean_location(unchanged), unchanged)


if __name__ == "__main__":
    unittest.main()
