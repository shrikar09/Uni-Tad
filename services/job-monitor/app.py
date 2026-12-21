"""Standalone UniTAD job-data quality and sync monitoring API."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import threading
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from jobicy_feed import FeedUnavailable, feed

UTC = timezone.utc
PROVIDERS = ("adzuna", "reed", "jooble")
MAX_RECORDS = 500
STALE_HOURS = 26  # Allows two 12-hour sync intervals plus a short grace period.
log = logging.getLogger("uvicorn.error")
app = FastAPI(title="UniTAD Job Intelligence & Monitoring", version="0.2.0",
              description="Independent monitoring API. No production writes or provider credentials.")
lock = threading.Lock()
reports: dict[str, dict] = {}


def now() -> datetime:
    return datetime.now(UTC)


def normalize(value: str | None) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"[\w]+", value, flags=re.UNICODE))


def require_token(x_monitor_token: str | None = Header(default=None)) -> None:
    expected = os.environ.get("MONITOR_TOKEN", "")
    if len(expected) < 24:
        raise HTTPException(503, "Monitoring authentication not configured")
    if not x_monitor_token or not secrets.compare_digest(x_monitor_token, expected):
        raise HTTPException(401, "Monitoring token required")


class Vacancy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["adzuna", "reed", "jooble", "jobicy", "other"]
    source_id: str = Field(min_length=1, max_length=150)
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    employment_type: str | None = Field(default=None, max_length=80)
    expires_at: datetime | None = None
    status: Literal["active", "closed", "unknown"] = "unknown"

    @field_validator("expires_at")
    @classmethod
    def timezone_required(cls, value):
        if value is not None and value.utcoffset() is None:
            raise ValueError("Timestamp must contain a timezone")
        return value


class VacancyBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    jobs: list[Vacancy] = Field(max_length=MAX_RECORDS)


class SyncReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["adzuna", "reed", "jooble"]
    observed_at: datetime
    outcome: Literal["success", "failure"]
    http_status: int | None = Field(default=None, ge=100, le=599)
    records_received: int = Field(default=0, ge=0, le=10_000_000)
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    error_kind: Literal["timeout", "http_error", "parse_error", "auth_error", "other"] | None = None

    @field_validator("observed_at")
    @classmethod
    def verify_time(cls, value):
        if value.utcoffset() is None:
            raise ValueError("Timestamp must contain a timezone")
        if value > now() + timedelta(minutes=5):
            raise ValueError("Timestamp cannot be in the future")
        return value


def evaluate_quality(jobs: list[Vacancy], at: datetime | None = None) -> dict:
    at = at or now()
    providers: dict[str, Counter] = defaultdict(Counter)
    postings = defaultdict(list)
    duplicate_ids = defaultdict(list)
    expired, closed, missing_expiry = [], [], []
    identities = set()
    for job in jobs:
        key = (job.provider, job.source_id)
        duplicate_ids[key].append(key)
        if key in identities:
            continue
        identities.add(key)
        stats = providers[job.provider]
        stats["unique_source_records"] += 1
        reference = {"provider": job.provider, "source_id": job.source_id}
        for attr in ("title", "company", "location"):
            if normalize(getattr(job, attr)):
                stats[f"with_{attr}"] += 1
        if job.expires_at is None:
            stats["missing_expiry"] += 1
            missing_expiry.append(reference)
        if job.status == "closed":
            stats["explicitly_closed"] += 1
            closed.append(reference)
        elif job.expires_at is not None and job.expires_at <= at:
            stats["past_expiry"] += 1
            expired.append(reference)
        else:
            stats["not_confirmed_closed_or_expired"] += 1
            fields = tuple(normalize(getattr(job, x))
                           for x in ("title", "company", "location", "employment_type"))
            # All identity fields required before proposing a cross-feed match.
            # Candidates require review; never delete or merge provider records.
            if all(fields):
                postings[fields].append(reference)
    groups = []
    for fields, refs in postings.items():
        if len({r["provider"] for r in refs}) > 1:
            group_id = hashlib.sha256("\x1f".join(fields).encode()).hexdigest()[:16]
            groups.append({"candidate_group_id": group_id, "records": refs,
                           "basis": "normalized title, company, location and employment type"})
    repeated = [{"provider": k[0], "source_id": k[1], "occurrences": len(v)}
                for k, v in duplicate_ids.items() if len(v) > 1]
    coverage = {}
    for provider, counts in sorted(providers.items()):
        count = counts["unique_source_records"]
        fields = {field: round(100 * counts["with_" + field] / count, 1)
                  for field in ("title", "company", "location")}
        coverage[provider] = {**dict(counts), "field_coverage_percent": fields}
    return {"evaluated_at": at.isoformat(), "input_count": len(jobs),
            "unique_source_count": len(identities), "candidate_duplicate_groups": groups,
            "repeated_source_ids": repeated, "past_expiry": expired,
            "explicitly_closed": closed, "missing_expiry": missing_expiry,
            "coverage_by_provider": coverage,
            "interpretation": "Duplicate candidates are not confirmed identical vacancies. "
                              "Missing expiry or feed absence is not proof of closure."}


def record_sync(report: SyncReport) -> dict:
    if report.outcome == "success" and (report.error_kind is not None or
            (report.http_status is not None and not 200 <= report.http_status < 300)):
        raise HTTPException(422, "Successful sync cannot have an error or non-2xx HTTP status")
    with lock:
        previous = reports.get(report.provider)
        if previous and report.observed_at <= previous["observed_at"]:
            raise HTTPException(409, "Older or repeated observation; latest state preserved")
        value = report.model_dump()
        reports[report.provider] = value
    if report.outcome == "failure":
        # Deliberately log only provider and error class: no raw response, data or credentials.
        log.warning("job_sync_failed provider=%s kind=%s", report.provider, report.error_kind or "other")
    return value


def monitoring_state(at: datetime | None = None) -> dict:
    at = at or now()
    with lock:
        snapshot = {provider: reports.get(provider) for provider in PROVIDERS}
    alerts = []
    providers = []
    for provider, report in snapshot.items():
        if report is None:
            state = "unknown"
            alerts.append({"provider": provider, "type": "no_telemetry", "severity": "info"})
        elif at - report["observed_at"] > timedelta(hours=STALE_HOURS):
            state = "stale"
            alerts.append({"provider": provider, "type": "sync_stale", "severity": "warning"})
        elif report["outcome"] == "failure":
            state = "failed"
            alerts.append({"provider": provider, "type": "sync_failure", "severity": "error"})
        else:
            state = "reported_healthy"
        providers.append({"provider": provider, "state": state, "latest_report": report})
    return {"checked_at": at.isoformat(), "providers": providers, "alerts": alerts,
            "source": "Authenticated sync telemetry; no synthetic provider health",
            "storage": "In memory; state resets on service restart."}


@app.get("/healthz")
def health():
    return {"service": "unitad-job-monitor", "status": "ok",
            "version": app.version, "provider_availability": "see authorised monitor status"}


@app.get("/")
def index():
    return {"service": "UniTAD Job Intelligence & Monitoring",
            "purpose": "Standalone job-quality and sync observation service",
            "dashboard": "/dashboard", "health": "/healthz", "docs": "/docs", "uk_remote_jobs": "/v1/jobs/uk-remote",
            "production_backend": "No changes made to the existing UniTAD backend"}


@app.post("/v1/quality/analyze", dependencies=[Depends(require_token)])
def analyze(batch: VacancyBatch):
    return evaluate_quality(batch.jobs)


@app.post("/v1/sync/report", dependencies=[Depends(require_token)])
def sync_report(report: SyncReport):
    return record_sync(report)


@app.get("/v1/monitor/status", dependencies=[Depends(require_token)])
def status():
    return monitoring_state()

@app.get("/v1/jobs/uk-remote")
def uk_remote_jobs():
    """Retrieve public Jobicy UK-filtered remote jobs without production data or credentials."""
    try:
        snapshot = feed.get()
    except FeedUnavailable as error:
        log.warning("jobicy_feed_unavailable kind=%s", error.reason)
        raise HTTPException(503, {"source": "Jobicy", "reason": error.reason},
                            headers={"Retry-After": str(error.retry_after)}) from None
    fields = Vacancy.model_fields
    records = [Vacancy.model_validate({k: v for k, v in job.items() if k in fields})
               for job in snapshot["jobs"]]
    snapshot["quality"] = evaluate_quality(records)["coverage_by_provider"]
    return snapshot


@app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard():
    return """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>UniTAD Job Monitor</title>
<style>
body{margin:0;background:#edf1ff;color:#22243a;font:1rem/1.6 system-ui,sans-serif}
main{max-width:680px;margin:3rem auto;padding:1.5rem}
h1{font-size:clamp(2rem,7vw,4rem);line-height:1.05}
ul{list-style:none;padding:0}li{background:white;border-radius:12px;margin:1rem 0;padding:1rem}
a{color:#3029a3;font-weight:700}
</style></head>
<body><main>
<h1>UniTAD Job Monitor</h1>
<p>Check service health, inspect the UK remote feed and find the API documentation.</p>
<ul>
<li><a href="/healthz">Service health</a><br>Confirms the monitoring service responds.</li>
<li><a href="/v1/jobs/uk-remote">UK remote jobs</a><br>See the recent Jobicy feed and the source link for each vacancy. This feed covers a limited window, separate from the main UniTAD job inventory.</li>
<li><a href="/docs">API documentation</a><br>View the job-quality and sync telemetry endpoints. Protected endpoints require a token.</li>
</ul></main></body></html>"""
