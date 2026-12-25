import json
import unittest
from unittest.mock import MagicMock, patch

from backend.core.closing_date import extract_closing_date, is_expired
from backend.core.experience import experience_requirements
from backend.core.location import clean_location
from backend.core.text_clean import clean_title
from backend.core.storage import job_id
from backend.fetchers import apple, deutsche_bank, eightfold, goldman_sachs, indiamart


def response(text="", payload=None, status=200):
    r = MagicMock(status_code=status, text=text)
    r.json.return_value = payload
    return r


class DescriptionFetcherTests(unittest.TestCase):
    def test_goldman_reads_next_data(self):
        page = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
            {"props": {"pageProps": {"role": {"descriptionHtml": "<p>Build things</p><ul><li>SQL</li></ul>"}}}}) + "</script>"
        with patch.object(goldman_sachs.SESSION, "get", return_value=response(page)):
            self.assertEqual(goldman_sachs.fetch_description("1").split(), ["Build", "things", "SQL"])

    def test_goldman_failure_is_empty(self):
        with patch.object(goldman_sachs.SESSION, "get", return_value=response(status=404)):
            self.assertEqual(goldman_sachs.fetch_description("1"), "")

    def test_deutsche_bank_reads_jobhtml(self):
        with patch.object(deutsche_bank.SESSION, "get", return_value=response(payload={"html": "<h2>Role</h2><p>Analyse data</p>"})):
            self.assertIn("Analyse data", deutsche_bank.fetch_description("9"))

    def test_apple_joins_detail_sections(self):
        info = {"jobSummary": "Intro", "description": "Desc", "responsibilities": "Resp",
                "minimumQualifications": "3+ years", "preferredQualifications": "MS"}
        blob = json.dumps({"loaderData": {"jobDetails": {"jobsData": info}}})
        page = 'window.__staticRouterHydrationData = JSON.parse("' + json.dumps(blob)[1:-1] + '");'
        with patch.object(apple.SESSION, "get", return_value=response(page)):
            text = apple.fetch_description("https://jobs.apple.com/x", "short")
        self.assertIn("Minimum Qualifications\n3+ years", text)
        self.assertTrue(text.startswith("Intro"))

    def test_eightfold_position_details(self):
        payload = {"data": {"jobDescription": "Real description"}}
        with patch.object(eightfold.SESSION, "get", return_value=response(payload=payload)):
            text = eightfold.fetch_position_description({"host": "h", "domain": "d"}, {"source_id": "5"})
        self.assertEqual(text, "Real description")

    def test_indiamart_description_merge(self):
        with patch.object(indiamart.requests, "get", return_value=response(payload={"positions": [{"id": "a", "description": "<p>Sell</p>"}]})):
            self.assertEqual(indiamart._position_descriptions("indiamart", {"a"}), {"a": "Sell"})


class CleanupTests(unittest.TestCase):
    def test_title(self):
        self.assertEqual(clean_title("  Data &amp;amp; AI   Lead "), "Data & AI Lead")

    def test_location(self):
        self.assertEqual(clean_location("Jaipur"), "Jaipur, Rajasthan, India")
        self.assertEqual(clean_location("Campus, Tower B, 3rd Floor, Bagmane Tech Park, Bengaluru"), "Bengaluru, Karnataka, India")
        self.assertEqual(clean_location("Pune; Noida"), "Pune, Maharashtra, India; Noida, Uttar Pradesh, India")

    def test_amazon_id_keeps_legal_entity(self):
        self.assertEqual(job_id({"company": "amazon", "id_company": "Adci - Karnataka", "source_id": "7"}), "Adci - Karnataka:7")

    def test_closing_date(self):
        self.assertEqual(extract_closing_date("Apply by 30 Jan 2027."), "2027-01-30")
        self.assertIsNone(extract_closing_date("Posted on 30 Jan 2027"))
        self.assertEqual(extract_closing_date("Last date to apply: 12 Dec 2026"), "2026-12-12")
        self.assertTrue(is_expired("2020-01-01"))

    def test_experience_fallback(self):
        self.assertEqual(experience_requirements("Looking for 5+ years building distributed systems across many teams.", "")[0], 5)
        self.assertIsNone(experience_requirements("Company with over 100 years of history.", "")[0])


if __name__ == "__main__":
    unittest.main()
