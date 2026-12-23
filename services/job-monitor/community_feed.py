"""ONS neighbourhood-belonging statistics for English local authorities.

Read-only, independently cached data. Never infer safety or personal outcomes
from a survey estimate, and never substitute a deprivation proxy for it.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

ONS_URL = "https://www.ons.gov.uk/explore-local-statistics/api/v1/data/neighbourhood-and-community.csv?time=all"
SOURCE_URL = "https://www.ons.gov.uk/explore-local-statistics/indicators/neighbourhood-and-community"
POSTCODE_URL = "https://api.postcodes.io/postcodes/"
CACHE_SECONDS = 86400
FAILURE_SECONDS = 300
MAX_BYTES = 2 * 1024 * 1024
DISTRICT = re.compile(r"E0[6789]\d{6}")
POSTCODE = re.compile(r"(?:GIR0AA|[A-Z]{1,2}\d[A-Z\d]?\d[A-Z]{2})")
PERIOD = re.compile(r"(\d{4}-\d{2}-\d{2})/P([1-9]\d*)[MY]")


class CommunityUnavailable(Exception):
    def __init__(self, reason: str, retry_after: int = FAILURE_SECONDS):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = max(1, retry_after)


class InvalidPostcode(ValueError):
    pass


def _get(url: str, accept: str, max_bytes: int, timeout: int) -> bytes:
    request = Request(url, headers={"Accept": accept, "User-Agent": "UniTAD-AreaStats/1.0"})
    try:
        with urlopen(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise CommunityUnavailable("response_too_large")
            return data
    except HTTPError as error:
        if error.code == 404 and url.startswith(POSTCODE_URL):
            raise InvalidPostcode("Postcode not found") from None
        if error.code == 429:
            raw = error.headers.get("Retry-After", "")
            delay = max(FAILURE_SECONDS, int(raw)) if raw.isdecimal() and len(raw) <= 9 else FAILURE_SECONDS
            raise CommunityUnavailable("upstream_rate_limited", delay) from None
        raise CommunityUnavailable("upstream_http_error") from None
    except (URLError, TimeoutError, OSError):
        raise CommunityUnavailable("upstream_unreachable") from None


def normalize_postcode(raw: str) -> str:
    pc = "".join(raw.upper().split())
    if not POSTCODE.fullmatch(pc):
        raise InvalidPostcode("Enter a full UK postcode")
    return pc


def _district_for_postcode(postcode: str) -> tuple[str | None, str | None]:
    try:
        result = json.loads(_get(POSTCODE_URL + quote(postcode), "application/json", 64 * 1024, 4))["result"]
        country = result.get("country")
        codes = result.get("codes")
        code = codes.get("admin_district") if isinstance(codes, dict) else None
        if not isinstance(country, str):
            raise ValueError("country missing")
        if country != "England":
            return country, None
        return country, code if isinstance(code, str) and DISTRICT.fullmatch(code) else None
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        if isinstance(exc, InvalidPostcode):
            raise
        raise CommunityUnavailable("invalid_postcode_response") from None


def _percentage(raw: str | None) -> float | None:
    try:
        value = float(raw)
        return value if math.isfinite(value) and 0 <= value <= 100 else None
    except (ValueError, TypeError):
        return None


def parse_dataset(data: bytes) -> dict[str, dict]:
    """Select each district's most recent published period, including suppressed rows."""
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        required = {"areacd", "areanm", "period", "value", "lci_95", "uci_95"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("unexpected schema")
        rows: dict[str, dict] = {}
        for row in reader:
            code = row.get("areacd", "").strip()
            if not DISTRICT.fullmatch(code):
                continue
            period = row.get("period", "")
            match = PERIOD.fullmatch(period)
            if not match:
                raise ValueError("invalid reference period")
            start = date.fromisoformat(match.group(1)).isoformat()
            if code in rows and rows[code]["period_start"] > start:
                continue
            value, lower, upper = (_percentage(row.get(key)) for key in ("value", "lci_95", "uci_95"))
            if value is None or lower is None or upper is None or not lower <= value <= upper:
                value = lower = upper = None
            entry = {"district_code": code, "district_name": row["areanm"].strip(),
                     "period": period, "period_start": start,
                     "community_score": value, "confidence_interval_95": (
                         {"lower": lower, "upper": upper} if value is not None else None)}
            if code in rows and rows[code]["period_start"] == start and rows[code] != entry:
                raise ValueError("ambiguous duplicate observation")
            rows[code] = entry
        if not rows:
            raise ValueError("no local authority observations")
        return rows
    except (ValueError, KeyError, TypeError, AttributeError, csv.Error, UnicodeError):
        raise CommunityUnavailable("invalid_ons_dataset") from None


def _download() -> dict[str, dict]:
    return parse_dataset(_get(ONS_URL, "text/csv", MAX_BYTES, 8))


class CommunityFeed:
    def __init__(self):
        self.lock = threading.Lock()
        self.rows: dict[str, dict] | None = None
        self.fetched_at: str | None = None
        self.next_attempt = 0.0
        self.failure = "upstream_unavailable"

    def lookup(self, district_code: str) -> dict:
        if not DISTRICT.fullmatch(district_code):
            raise ValueError("Expected an English lower-tier or unitary local authority code")
        if not self.lock.acquire(blocking=False):
            raise CommunityUnavailable("refresh_in_progress", 10)
        try:
            if time.monotonic() >= self.next_attempt:
                self.rows = None
                try:
                    self.rows = _download()
                    self.fetched_at = datetime.now(timezone.utc).isoformat()
                    self.next_attempt = time.monotonic() + CACHE_SECONDS
                except CommunityUnavailable as error:
                    self.failure = error.reason
                    self.next_attempt = time.monotonic() + error.retry_after
            if self.rows is None:
                raise CommunityUnavailable(self.failure, math.ceil(self.next_attempt - time.monotonic()))
            row = self.rows.get(district_code)
            if row is None:
                return response("no_observation", district_code=district_code, fetched_at=self.fetched_at)
            return response("available" if row["community_score"] is not None else "no_observation",
                            fetched_at=self.fetched_at, **row)
        finally:
            self.lock.release()


class PostcodeCache:
    """Bounded short-lived lookup cache; only stores geography, not address details."""
    def __init__(self):
        self.lock = threading.Lock()
        self.values = OrderedDict()
        self.next_fetch = 0.0

    def lookup(self, postcode: str) -> tuple[str | None, str | None]:
        pc = normalize_postcode(postcode)
        if not self.lock.acquire(blocking=False):
            raise CommunityUnavailable("postcode_lookup_in_progress", 2)
        try:
            hit = self.values.get(pc)
            now = time.monotonic()
            if hit and hit[0] > now:
                self.values.move_to_end(pc)
                return hit[1]
            if now < self.next_fetch:
                raise CommunityUnavailable("postcode_lookup_rate_limited", 2)
            try:
                result = _district_for_postcode(pc)
            except CommunityUnavailable as error:
                self.next_fetch = time.monotonic() + min(error.retry_after, 300)
                raise
            finally:
                self.next_fetch = max(self.next_fetch, time.monotonic() + 0.2)
            self.values[pc] = (now + 3600, result)
            self.values.move_to_end(pc)
            while len(self.values) > 512:
                self.values.popitem(last=False)
            return result
        finally:
            self.lock.release()


def response(status: str, **data) -> dict:
    return {"status": status, "community_score": None, "confidence_interval_95": None,
            "country": "England", "geography": "local_authority", "unit": "percent",
            "source": "ONS Explore Local Statistics / DCMS Community and Engagement Survey",
            "source_url": SOURCE_URL, "licence": "Open Government Licence v3.0",
            "interpretation": "Share of surveyed residents aged 16+ reporting a sense of belonging to their immediate neighbourhood. "
                              "Council-area estimate, not postcode-level sentiment or a safety rating. "
                              "Confidence intervals reflect sampling uncertainty.",
            **data}


community_feed = CommunityFeed()
postcode_cache = PostcodeCache()


def community_for_postcode(postcode: str) -> dict:
    country, code = postcode_cache.lookup(postcode)
    if country != "England":
        return response("not_covered", country=country)
    if code is None:
        return response("no_observation")
    return community_feed.lookup(code)
