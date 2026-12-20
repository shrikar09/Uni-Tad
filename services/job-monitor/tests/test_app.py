import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import app, evaluate_quality, monitoring_state, reports, Vacancy

TOKEN = "test-secret-for-local-tests-only"
BASE = {"title":"Data Analyst", "company":"Example Ltd", "location":"Leeds",
        "employment_type":"part-time", "status":"active"}
AT = datetime(2026, 12, 21, tzinfo=timezone.utc)

def job(provider="adzuna", source_id="one", **changes):
    return Vacancy(provider=provider, source_id=source_id, **{**BASE, **changes})

class QualityTest(unittest.TestCase):
    def test_deduplicates_cross_provider_candidates(self):
        result = evaluate_quality([job(), job("reed","two",title="DATA ANALYST")], AT)
        self.assertEqual(len(result["candidate_duplicate_groups"]), 1)
        self.assertEqual(result["unique_source_count"], 2)

    def test_distinct_locations_not_duplicates(self):
        self.assertEqual(evaluate_quality([job(), job("reed","two",location="London")], AT)
                         ["candidate_duplicate_groups"], [])

    def test_repeated_source_id_counted_once(self):
        result = evaluate_quality([job(), job()], AT)
        self.assertEqual(result["unique_source_count"], 1)
        self.assertEqual(result["repeated_source_ids"][0]["occurrences"], 2)

    def test_missing_type_not_guessed_duplicate(self):
        result = evaluate_quality([job(employment_type=None), job("reed","two",employment_type=None)], AT)
        self.assertEqual(result["candidate_duplicate_groups"], [])

    def test_explicit_expiry(self):
        result = evaluate_quality([job(expires_at=AT-timedelta(seconds=1))], AT)
        self.assertEqual(result["past_expiry"], [{"provider":"adzuna","source_id":"one"}])

    def test_closed_vacancy_excluded(self):
        result = evaluate_quality([job(status="closed"), job("reed","two")], AT)
        self.assertEqual(len(result["explicitly_closed"]), 1)
        self.assertEqual(result["candidate_duplicate_groups"], [])

    def test_missing_expiry_unknown_not_closed(self):
        result = evaluate_quality([job()], AT)
        self.assertEqual(len(result["missing_expiry"]), 1)
        self.assertEqual(result["past_expiry"], [])

    def test_coverage(self):
        result = evaluate_quality([job(), job("adzuna","two",company=None)], AT)
        self.assertEqual(result["coverage_by_provider"]["adzuna"]["field_coverage_percent"]["company"],50)

    def test_empty_batch(self):
        self.assertEqual(evaluate_quality([], AT)["unique_source_count"],0)


class APITest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"MONITOR_TOKEN":TOKEN})
        self.env.start()
        self.addCleanup(self.env.stop)
        reports.clear()
        self.client = TestClient(app)
        self.headers = {"X-Monitor-Token":TOKEN}

    def test_health_is_public(self):
        self.assertEqual(self.client.get("/healthz").json()["status"], "ok")

    def test_status_requires_secret(self):
        self.assertEqual(self.client.get("/v1/monitor/status").status_code, 401)

    def test_service_without_token_refuses(self):
        with patch.dict(os.environ, {"MONITOR_TOKEN":""}):
            self.assertEqual(self.client.get("/v1/monitor/status",headers=self.headers).status_code,503)

    def test_no_reports_unknown(self):
        self.assertTrue(all(x["state"]=="unknown" for x in self.client.get(
            "/v1/monitor/status",headers=self.headers).json()["providers"]))

    def test_failure_alert_and_stale_state(self):
        stamp = datetime.now(timezone.utc) - timedelta(minutes=1)
        report = {"provider":"reed","observed_at":stamp.isoformat(),"outcome":"failure",
                  "http_status":503,"error_kind":"http_error"}
        self.assertEqual(self.client.post("/v1/sync/report",json=report,headers=self.headers).status_code,200)
        self.assertEqual(monitoring_state()["providers"][1]["state"],"failed")
        self.assertEqual(monitoring_state(stamp+timedelta(hours=27))["providers"][1]["state"],"stale")

    def test_rejects_older_report(self):
        stamp = datetime.now(timezone.utc)
        payload={"provider":"reed","observed_at":stamp.isoformat(),"outcome":"success","http_status":200}
        self.assertEqual(self.client.post("/v1/sync/report",json=payload,headers=self.headers).status_code,200)
        self.assertEqual(self.client.post("/v1/sync/report",json=payload,headers=self.headers).status_code,409)

    def test_inconsistent_sync_rejected(self):
        report={"provider":"jooble","observed_at":datetime.now(timezone.utc).isoformat(),
                "outcome":"success","http_status":500}
        self.assertEqual(self.client.post("/v1/sync/report",json=report,headers=self.headers).status_code,422)

    def test_bad_timestamp_rejected(self):
        report={"provider":"jooble","observed_at":"2026-12-21T00:00:00","outcome":"success"}
        self.assertEqual(self.client.post("/v1/sync/report",json=report,headers=self.headers).status_code,422)

    def test_success_healthy(self):
        report={"provider":"adzuna","observed_at":datetime.now(timezone.utc).isoformat(),
                "outcome":"success","http_status":200,"records_received":18}
        self.client.post("/v1/sync/report",json=report,headers=self.headers)
        state=self.client.get("/v1/monitor/status",headers=self.headers).json()
        self.assertEqual(state["providers"][0]["state"],"reported_healthy")

    def test_validate_batch(self):
        bad={"jobs":[{"provider":"reed","source_id":"x","expires_at":"2026-12-21T00:00:00"}]}
        self.assertEqual(self.client.post("/v1/quality/analyze",json=bad,headers=self.headers).status_code,422)

    def test_quality_endpoint(self):
        req={"jobs":[job().model_dump(mode="json"),job("reed","two").model_dump(mode="json")]}
        response=self.client.post("/v1/quality/analyze",json=req,headers=self.headers)
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.json()["candidate_duplicate_groups"]),1)

if __name__=="__main__": unittest.main()
