"""Failures found in the 24 December 2026 full run."""
import unittest
from unittest.mock import patch

import backend.config as config
from backend.core.collector import PLATFORMS
from backend.fetchers import employer_portals, icims, oracle, servicenow, workday, zepto

ICIMS = {"company": "cvent", "jobs_domain": "careers.example.com", "api_path": "/api/jobs"}
ORACLE = {"company": "jpmc", "tenant": "jpmc", "site": "CX_1"}


class FailedListingTests(unittest.TestCase):
    def test_failed_first_page_is_not_an_empty_board(self):
        good = {"company": "good", "jobs_domain": "good.example.com"}
        page = {"totalCount": 1, "jobs": [{"req_id": "1", "title": "Engineer", "country": "India", "description": "Python"}]}
        with patch.object(icims, "get_json", side_effect=lambda s, url, **k: page if "good" in url else None):
            result = icims.collect([ICIMS, good])
        self.assertEqual((len(result), result.status), (1, "partial"))
        self.assertEqual(result.companies["cvent"]["status"], "failed")
        self.assertEqual(result.companies["good"]["status"], "ok")

    def test_icims_verified_empty_is_ok(self):
        with patch.object(icims, "get_json", return_value={"totalCount": 0, "jobs": []}):
            self.assertEqual(icims.collect([ICIMS]).status, "ok")

    def test_oracle_failed_first_page_is_reported(self):
        with patch.object(oracle, "_get", return_value=None):
            result = oracle.collect([ORACLE])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.companies["jpmc"]["status"], "failed")

    def test_oracle_later_failure_keeps_jobs(self):
        first = {"items": [{"TotalJobsCount": 150, "requisitionList": [{"Id": "1", "Title": "US", "PrimaryLocation": "Boston, United States"}]}]}
        with patch.object(oracle, "_get", side_effect=[first, None]):
            result = oracle.fetch_oracle(ORACLE)
        self.assertEqual((len(result), result.status), (1, "partial"))


class WorkdayIdTests(unittest.TestCase):
    def test_office_label_is_not_used_as_the_id(self):
        path = "/job/Gurgaon-Office/FTC---Process-Associate_J70329-1"
        self.assertEqual(workday.requisition_id(path, ["Gurgaon Office", "J70329 FTC (Open)"]), "J70329")

    def test_other_tenants_keep_their_ids(self):
        for bullets, path in [(["R0138332"], "/job/Chennai/Engineer_R0138332-1"), (["SR-46751"], "/job/x/Y_SR-46751"),
                              (["Req 123"], "/job/x/Y_123")]:
            self.assertEqual(workday.requisition_id(path, bullets), bullets[0])
        self.assertEqual(workday.requisition_id("/job/x/Y_R1", []), "/job/x/Y_R1")

    def test_jobs_in_one_office_stay_separate(self):
        rows = [dict(title="Analyst", externalPath=f"/job/Gurgaon-Office/Analyst_J{i}", bulletFields=["Gurgaon Office", f"J{i} Analyst (Open)"]) for i in (70001, 70002)]
        info = lambda b, t, s, path, r: {"jobReqId": path.rsplit("_", 1)[1], "jobDescription": "Python", "country": {"descriptor": "India"}, "location": "Gurgaon Office"}
        with patch.object(workday, "_post", return_value={"total": 2, "jobPostings": rows}), patch.object(workday, "fetch_job_info", side_effect=info):
            result = workday.fetch_workday(dict(company="fidelity", tenant="fil", wd_server="wd3", site="001", fetch_details=True))
        self.assertEqual(result.status, "ok")
        self.assertEqual([j["source_id"] for j in result], ["J70001", "J70002"])
        self.assertTrue(all(j["description"] == "Python" and "India" in j["location"] for j in result))


class DarwinboxTests(unittest.TestCase):
    def test_company_id_is_sent_like_the_site_does(self):
        empty = {"status": "success", "data": [], "job_counts": 0}
        with patch.object(zepto, "get_text", return_value="page"), patch.object(zepto, "post_json", return_value=empty) as post:
            zepto.collect()
        self.assertEqual(post.call_args.kwargs["params"], {"companyId": "main"})
        with patch.object(employer_portals, "get_text", return_value="page"), patch.object(employer_portals, "post_json", return_value=empty) as post:
            employer_portals.fetch_darwinbox(dict(company="porter", host="porter.darwinbox.in"))
        self.assertEqual(post.call_args.kwargs["params"], {"companyId": "main"})


JOB = """<job><title><![CDATA[{title}]]></title><referencenumber><![CDATA[{sid}]]></referencenumber>
<url><![CDATA[https://careers.servicenow.com/jobs/{sid}/x/]]></url><city><![CDATA[Hyderabad]]></city><state></state>
<country><![CDATA[{country}]]></country><description><![CDATA[{body}]]></description></job>"""


class ServiceNowTests(unittest.TestCase):
    def feed(self, *jobs):
        return '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<source><publisher>ServiceNow</publisher>' + "".join(JOB.format(**j) for j in jobs) + "</source>"

    def test_india_jobs_with_full_text(self):
        xml = self.feed(dict(sid="JBR1", title="Engineer", country="India", body="<p>" + "word " * 1500 + "</p><p>TAIL</p>"),
                        dict(sid="JBR2", title="Engineer", country="Japan", body="x"))
        with patch.object(servicenow, "get_text", return_value=xml):
            result = servicenow.collect()
        self.assertEqual((result.status, len(result)), ("ok", 1))
        self.assertEqual(result[0]["location"], "Hyderabad, India")
        self.assertIn("TAIL", result[0]["description"])
        self.assertEqual(result.source_counts["reported"], 2)

    def test_unavailable_or_changed_feed_fails(self):
        for reply in (None, "<html><body>Sorry</body></html>", "<source></source>", "not xml"):
            with self.subTest(reply=reply), patch.object(servicenow, "get_text", return_value=reply), self.assertRaises(RuntimeError):
                servicenow.collect()


class ConfigurationTests(unittest.TestCase):
    def test_moved_boards(self):
        self.assertIn("servicenow", dict(PLATFORMS))
        self.assertNotIn("servicenow", [row["company_id"] for row in config.SMARTRECRUITERS])
        self.assertIn("abnormal.ai", config.ASHBY)
        for key in ("abnormalsecurity", "coursera", "thoughtworks"):
            self.assertNotIn(key, config.GREENHOUSE)
        for key in ("coursera", "thoughtworks"):
            self.assertIn(key, config.DISABLED_CAREER_SOURCES)


if __name__ == "__main__":
    unittest.main()
