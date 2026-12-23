import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import app
from community_feed import (
    CommunityFeed, CommunityUnavailable, InvalidPostcode, PostcodeCache,
    normalize_postcode, parse_dataset, response,
)

HEADER = "areacd,areanm,period,value,lci_95,uci_95\n"
DATA = (HEADER
        + "E08000035,Example Council,2024-10-01/P6M,58,55,61\n"
        + "E08000035,Example Council,2025-10-01/P6M,60,57,63\n"
        + "E08000003,Other Council,2025-10-01/P6M,55,52,59\n"
        + "E92000001,England,2025-10-01/P6M,61,61,61\n").encode()


class CommunityTest(unittest.TestCase):
    def test_latest_district_and_interval(self):
        rows = parse_dataset(DATA)
        self.assertEqual(rows["E08000035"]["community_score"], 60)
        self.assertEqual(rows["E08000035"]["confidence_interval_95"], {"lower": 57, "upper": 63})
        self.assertNotIn("E92000001", rows)

    def test_latest_missing_not_replaced_with_old_value(self):
        data = (HEADER + "E08000035,Example,2024-10-01/P6M,58,55,61\n"
                + "E08000035,Example,2025-10-01/P6M,,,\n").encode()
        self.assertIsNone(parse_dataset(data)["E08000035"]["community_score"])

    def test_schema_errors(self):
        with self.assertRaises(CommunityUnavailable):
            parse_dataset(b"unexpected,columns\nx,y\n")

    def test_invalid_interval_not_an_estimate(self):
        data = (HEADER + "E08000035,Example,2025-10-01/P6M,70,40,60\n").encode()
        self.assertIsNone(parse_dataset(data)["E08000035"]["community_score"])

    def test_cache_avoids_repeated_fetches(self):
        feed = CommunityFeed()
        with patch("community_feed._download", return_value=parse_dataset(DATA)) as download:
            self.assertEqual(feed.lookup("E08000035")["status"], "available")
            self.assertEqual(feed.lookup("E08000003")["community_score"], 55)
            self.assertEqual(feed.lookup("E08000099")["status"], "no_observation")
            self.assertEqual(download.call_count, 1)

    def test_failure_backoff_does_not_return_fake_score(self):
        feed = CommunityFeed()
        with patch("community_feed._download", side_effect=CommunityUnavailable("upstream_rate_limited", 900)) as download:
            for _ in range(2):
                with self.assertRaises(CommunityUnavailable) as caught:
                    feed.lookup("E08000035")
                self.assertGreaterEqual(caught.exception.retry_after, 899)
            self.assertEqual(download.call_count, 1)

    def test_postcode_format(self):
        self.assertEqual(normalize_postcode("  ls2 9jt "), "LS29JT")
        with self.assertRaises(InvalidPostcode):
            normalize_postcode("https://somewhere.example")

    def test_postcode_cache(self):
        cache = PostcodeCache()
        with patch("community_feed._district_for_postcode", return_value=("England","E08000035")) as lookup:
            self.assertEqual(cache.lookup("LS2 9JT"), ("England","E08000035"))
            self.assertEqual(cache.lookup("ls29jt"), ("England","E08000035"))
            self.assertEqual(lookup.call_count, 1)

    def test_non_english_area_not_covered(self):
        from community_feed import community_for_postcode
        with patch("community_feed.postcode_cache.lookup", return_value=("Scotland",None)):
            self.assertEqual(community_for_postcode("EH1 1AA")["status"], "not_covered")
            self.assertIsNone(community_for_postcode("EH1 1AA")["community_score"])

    def test_endpoint_with_district_code(self):
        with patch("app.community_feed", CommunityFeed()), patch("community_feed._download", return_value=parse_dataset(DATA)):
            res = TestClient(app).get("/v1/areas/community", params={"district_code":"E08000035"})
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.json()["community_score"],60)
            self.assertEqual(res.json()["geography"],"local_authority")

    def test_endpoint_postcode_and_validation(self):
        client = TestClient(app)
        with patch("app.community_for_postcode", return_value=response("available", community_score=60)):
            self.assertEqual(client.get("/v1/areas/community?postcode=LS2+9JT").json()["community_score"],60)
        self.assertEqual(client.get("/v1/areas/community").status_code,422)
        self.assertEqual(client.get("/v1/areas/community?district_code=invalid").status_code,422)
        self.assertEqual(client.get("/v1/areas/community?postcode=LS2+9JT&district_code=E08000035").status_code,422)

    def test_upstream_failure_does_not_fail_health(self):
        with patch("app.community_feed", CommunityFeed()), patch("community_feed._download", side_effect=CommunityUnavailable("upstream_unreachable")):
            client = TestClient(app)
            res = client.get("/v1/areas/community?district_code=E08000035")
            self.assertEqual(res.status_code,503)
            self.assertIn("Retry-After",res.headers)
            self.assertEqual(client.get("/healthz").status_code,200)
            self.assertEqual(client.get("/community").status_code,200)

if __name__ == "__main__":
    unittest.main()
