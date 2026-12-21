import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from fastapi.testclient import TestClient

from app import app
from jobicy_feed import JobicyFeed, FeedUnavailable, normalize_jobs, _retry_after

NOW = datetime.now(timezone.utc)
EXAMPLE = {"id": 123, "jobTitle": "Data Analyst", "companyName": "Example Ltd",
           "jobGeo": "UK", "jobType": ["Part-Time"],
           "url": "https://jobicy.com/jobs/example-role", "expiryDate": (NOW+timedelta(days=2)).isoformat()}

def payload(*items):
    return {"success": True, "jobs": list(items)}

class JobicyTests(unittest.TestCase):
    def test_normalization_and_attribution(self):
        jobs, rejected, duplicate = normalize_jobs(payload(EXAMPLE))
        self.assertEqual((rejected, duplicate), (0, 0))
        self.assertEqual(jobs[0]["provider"], "jobicy")
        self.assertEqual(jobs[0]["source"], "Jobicy")
        self.assertEqual(jobs[0]["url"], EXAMPLE["url"])
        self.assertEqual(jobs[0]["status"], "unknown")

    def test_duplicate_and_bad_url(self):
        jobs, rejected, duplicate = normalize_jobs(payload(EXAMPLE, EXAMPLE, {**EXAMPLE, "id": 124, "url": "https://jobicy.com.evil.test/a"}))
        self.assertEqual((len(jobs), rejected, duplicate), (1, 1, 1))

    def test_missing_expiry_remains_unknown(self):
        jobs, _, _ = normalize_jobs(payload({**EXAMPLE, "expiryDate": None}))
        self.assertIsNone(jobs[0]["expires_at"])

    def test_expired_removed(self):
        with patch("jobicy_feed._download", return_value=payload({**EXAMPLE, "expiryDate": (NOW-timedelta(days=1)).isoformat()})):
            result = JobicyFeed().get()
        self.assertEqual(result["returned_count"], 0)
        self.assertEqual(result["expired_excluded"], 1)

    def test_cached_response(self):
        with patch("jobicy_feed._download", return_value=payload(EXAMPLE)) as fetch:
            feed = JobicyFeed()
            self.assertEqual(feed.get()["returned_count"], 1)
            self.assertEqual(feed.get()["returned_count"], 1)
            self.assertEqual(fetch.call_count, 1)

    def test_failure_backoff(self):
        feed = JobicyFeed()
        with patch("jobicy_feed._download", side_effect=FeedUnavailable("upstream_rate_limited", 7200)) as fetch:
            for _ in range(2):
                with self.assertRaises(FeedUnavailable) as caught: feed.get()
                self.assertGreaterEqual(caught.exception.retry_after, 7199)
            self.assertEqual(fetch.call_count, 1)

    def test_concurrent_refresh(self):
        feed = JobicyFeed()
        self.assertTrue(feed.lock.acquire(blocking=False))
        try:
            with self.assertRaises(FeedUnavailable) as caught: feed.get()
            self.assertEqual(caught.exception.reason, "refresh_in_progress")
        finally:
            feed.lock.release()

    def test_invalid_records_not_reported_as_empty_success(self):
        with patch("jobicy_feed._download", return_value=payload({"bad": "record"})):
            with self.assertRaises(FeedUnavailable): JobicyFeed().get()

    def test_empty_feed_valid(self):
        with patch("jobicy_feed._download", return_value=payload()):
            self.assertEqual(JobicyFeed().get()["returned_count"], 0)

    def test_retry_after(self):
        self.assertEqual(_retry_after("7200"), 7200)
        self.assertGreaterEqual(_retry_after("3"), 3600)

    def test_public_endpoint_and_coverage(self):
        with patch("app.feed", JobicyFeed()), patch("jobicy_feed._download", return_value=payload(EXAMPLE)):
            result = TestClient(app).get("/v1/jobs/uk-remote")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["quality"]["jobicy"]["unique_source_records"], 1)

    def test_endpoint_failure_not_health_failure(self):
        with patch("app.feed", JobicyFeed()), patch("jobicy_feed._download", side_effect=FeedUnavailable("upstream_unreachable")):
            client = TestClient(app)
            self.assertEqual(client.get("/v1/jobs/uk-remote").status_code, 503)
            self.assertEqual(client.get("/healthz").status_code, 200)

if __name__ == "__main__": unittest.main()
