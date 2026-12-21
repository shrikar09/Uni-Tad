"""Read-only Jobicy UK remote vacancy feed, with a bounded per-process cache."""
from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

UTC = timezone.utc
URL = "https://jobicy.com/api/jobs?geo=uk&count=50"
CACHE_SECONDS = 3600
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
# Geo slug verified against https://jobicy.com/api/jobs?get=locations.
# The UK filter can include unrestricted or wider-region remote roles.


class FeedUnavailable(Exception):
    def __init__(self, reason: str, retry_after: int = CACHE_SECONDS):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = max(1, retry_after)


def _retry_after(value: str | None) -> int:
    if value:
        try:
            return max(CACHE_SECONDS, int(value))
        except ValueError:
            try:
                return max(CACHE_SECONDS, math.ceil(
                    (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()))
            except (ValueError, TypeError, OverflowError):
                pass
    return CACHE_SECONDS


def _download() -> dict:
    request = Request(URL, headers={"Accept": "application/json", "User-Agent": "UniTAD-JobFeed/1.0"})
    try:
        with urlopen(request, timeout=12) as response:
            if response.headers.get_content_type() != "application/json":
                raise FeedUnavailable("invalid_content_type")
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise FeedUnavailable("response_too_large")
            data = json.loads(body)
    except HTTPError as error:
        raise FeedUnavailable("upstream_rate_limited" if error.code == 429 else "upstream_http_error",
                              _retry_after(error.headers.get("Retry-After"))) from None
    except (URLError, TimeoutError, OSError):
        raise FeedUnavailable("upstream_unreachable") from None
    except (ValueError, UnicodeError):
        raise FeedUnavailable("invalid_response") from None
    if not isinstance(data, dict) or data.get("success") is not True or not isinstance(data.get("jobs"), list):
        raise FeedUnavailable("invalid_response")
    return data


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _text(value, max_length=200):
    return value.strip()[:max_length] if isinstance(value, str) else ""


def _job_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        url = urlparse(value)
        if url.scheme == "https" and url.netloc.lower() in ("jobicy.com", "www.jobicy.com"):
            return value
    except ValueError:
        pass
    return None


def normalize_jobs(data: dict) -> tuple[list[dict], int, int]:
    jobs, seen = [], set()
    rejected = duplicates = 0
    for raw in data["jobs"][:50]:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        job_id = raw.get("id")
        title, company = _text(raw.get("jobTitle")), _text(raw.get("companyName"))
        location, url = _text(raw.get("jobGeo")), _job_url(raw.get("url"))
        if type(job_id) is not int or not 0 < job_id <= 9007199254740991 or not all([title, company, location, url]):
            rejected += 1
            continue
        if job_id in seen:
            duplicates += 1
            continue
        seen.add(job_id)
        expiry = _timestamp(raw.get("expiryDate"))
        published = _timestamp(raw.get("pubDate"))
        supplied_types = raw.get("jobType")
        if isinstance(supplied_types, str):
            supplied_types = [supplied_types]
        types = [_text(x, 80) for x in supplied_types[:10] if _text(x, 80)] if isinstance(supplied_types, list) else []
        jobs.append({"provider": "jobicy", "source": "Jobicy", "source_id": str(job_id),
                     "title": title, "company": company, "location": location,
                     "employment_type": ", ".join(types)[:80] or None,
                     "url": url, "published_at": published.isoformat() if published else None,
                     "expires_at": expiry.isoformat() if expiry else None,
                     "status": "unknown", "remote": True})
    return jobs, rejected, duplicates


class JobicyFeed:
    def __init__(self):
        self.lock = threading.Lock()
        self.cached = None
        self.next_attempt = 0.0
        self.failure = None

    def get(self):
        if not self.lock.acquire(blocking=False):
            raise FeedUnavailable("refresh_in_progress", 15)
        try:
            current = time.monotonic()
            if current >= self.next_attempt:
                self.next_attempt = current + CACHE_SECONDS
                self.cached = None
                try:
                    data = _download()
                    jobs, rejected, duplicates = normalize_jobs(data)
                    if data["jobs"] and not jobs:
                        raise FeedUnavailable("no_valid_records")
                    self.cached = {"source": "Jobicy", "fetched_at": datetime.now(UTC).isoformat(),
                                   "upstream_count": len(data["jobs"]), "rejected_count": rejected,
                                   "duplicate_count": duplicates, "jobs": jobs,
                                   "has_more": data.get("hasMore") is True}
                    self.failure = None
                    self.next_attempt = time.monotonic() + CACHE_SECONDS
                except FeedUnavailable as error:
                    self.failure = error.reason
                    self.next_attempt = time.monotonic() + error.retry_after
            if self.cached is None:
                raise FeedUnavailable(self.failure or "upstream_unavailable",
                                      max(1, math.ceil(self.next_attempt - time.monotonic())))
            snapshot = self.cached
            at = datetime.now(UTC)
            eligible = [j for j in snapshot["jobs"] if not j["expires_at"] or _timestamp(j["expires_at"]) > at]
            return {**snapshot, "jobs": eligible, "returned_count": len(eligible),
                    "expired_excluded": len(snapshot["jobs"]) - len(eligible),
                    "filter": {"geo": "uk", "mode": "remote", "limit": 50},
                    "cache_seconds": CACHE_SECONDS,
                    "notice": "UK-filtered remote listings may include wider regions. "
                              "Confirm location, right to work, availability and hours with the employer. "
                              "An absent expiry date or a missing feed entry does not establish closure."}
        finally:
            self.lock.release()


feed = JobicyFeed()
