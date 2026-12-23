# UniTAD Job Intelligence & Monitoring

Project owner: UniTAD (Shrikar Wagh).

Standalone, additive service for job-data quality and sync telemetry. It is designed
to live in its own directory and branch, deployed as a distinct Render web service.
It does not replace the live UniTAD backend, contact suppliers, import production
credentials, or mutate production databases.

## Architecture

```mermaid
flowchart LR
  A[Existing job sync] -->|Authorised telemetry, when connected| B[Monitoring API]
  C[Normalised vacancy batch] -->|Authenticated POST| D[Quality analysis]
  D --> E[Duplicate candidates / validity / coverage]
  B --> F[Latest provider state / alerts]
  B --> G[Render health endpoint]
```

## Endpoints

| Endpoint | Function |
|---|---|
| GET /healthz | Public service liveness; does not claim provider availability |
| POST /v1/quality/analyze | Normalised records; duplicate candidates, explicit expiry and closure, field coverage |
| POST /v1/sync/report | Accept genuine per-provider sync telemetry |
| GET /v1/monitor/status | Latest reported provider availability and missing/stale/failure alerts |
| GET /docs | Interactive API schema |
| GET /v1/jobs/uk-remote | Public, read-only Jobicy UK-filtered remote vacancies with source links and quality coverage |

Set `MONITOR_TOKEN` to an independently generated secret (24+ characters) using
the deployment platform's environment settings. Send it in `X-Monitor-Token` on
protected requests. Never commit or include it in screenshots.

### Job validation and reporting

* Detect cross-provider duplicate **candidates** using normalized title, company,
  location and employment type; record repeated source IDs separately.
* Explicit closure and timestamp-based expiry are separate; feed absence or an
  unknown expiry is not treated as proof of closure.
* Return per-provider field availability and input coverage, without storing the
  submitted job batch.
* Provider health reflects **reported** sync outcomes; without telemetry it is
  unknown. Failure produces a structured alert and sanitized warning log.
* Staleness is flagged after 26 hours, accommodating two 12-hour scheduled runs
  plus grace. No notification recipient has been configured.
* In-memory latest sync state is bounded to three providers and resets on restart.
  Persistent history and external alerts require an approved storage/notification
  integration. The free deployment may sleep.

## Run locally

```bash
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
# set MONITOR_TOKEN in your environment using your secret manager
uvicorn app:app --host 127.0.0.1 --port 8000 --no-access-log
```

Health check: `curl http://127.0.0.1:8000/healthz`

The multi-stage Dockerfile runs the automated tests during image build;
a failing test stops the build before the runtime image is produced.

Deploy with the included Dockerfile and health check path `/healthz`. Use a
separate Render service, an isolated feature branch, and the directory containing
this Dockerfile as the root. Do not point the existing production service at it.

## Validation and integration status

The 20 local unit/API tests exercise normalisation, duplicate detection, missing
and expired vacancies, coverage, authentication, validation, stale reports and
failure alerts using controlled fixtures. Real provider monitoring requires the
existing sync worker to send genuine telemetry via the authenticated endpoint.
No production integration, external alert delivery or live provider health is
claimed from these local tests.

## Collaboration

This standalone module is hosted in the UniTAD GitHub repository. It is separate
from the production application and contains no production source or credentials.

## UK remote job feed (Jobicy)
 
The free public Jobicy API permits normal commercial integrations with source attribution.
The location parameter is `geo=uk`, verified from Jobicy's published location taxonomy.
A single fixed query returns up to 50 remote listings in the current feed window.
Each result keeps Jobicy attribution and its original link, normalized vacancy fields and
published/expiry timestamps where supplied. A known past expiry is excluded, duplicate IDs
are removed, and quality coverage is returned. Descriptions and employer logos are not copied.
Unknown vacancy status, location eligibility, right-to-work permission and visa sponsorship
are not inferred from feed presence.

Requests are made on demand, never on startup or during the Render health check. Successful
and failed requests are cached/throttled for at least an hour per service process, concurrent
refreshes are rejected, response size is bounded and the 429 Retry-After interval is respected.
No stale results are returned as live jobs after a failed refresh. Free-tier restarts reset
the in-memory cache. No production database or existing provider credentials are used.

Documentation: https://jobicy.com/jobs-rss-feed and https://github.com/Jobicy/remote-jobs-api.
The new endpoint is isolated in the existing `unitad 2` service. A production UI integration
remains a separate change.

## Community belonging (ONS)

The additional read-only endpoint retrieves the official ONS Explore Local
Statistics API indicator for the share of people aged 16+ reporting that they
feel a sense of belonging to their immediate neighbourhood.

- GET /v1/areas/community?postcode=LS2%209JT
- GET /v1/areas/community?district_code=E08000035
- GET /community — browser lookup for the same data.

The service resolves full UK postcodes using Postcodes.io's district GSS code
and matches English local authorities by their code, not by name. The most
recent published survey period and its 95% confidence interval accompany the
score. A missing or suppressed estimate is returned as null, not substituted
with a deprivation score. Coverage is England only; the measure is neither a
postcode-level estimate nor a personal or crime safety prediction. The dataset
is cached for 24 hours, requests are bounded, and failures are returned as
unavailable with retry guidance. No production data is accessed.

Source: https://www.ons.gov.uk/explore-local-statistics/indicators/neighbourhood-and-community
(DCMS Community and Engagement Survey; Open Government Licence v3.0).

```mermaid
flowchart LR
  U[Postcode or council code] --> P[Postcodes.io district lookup]
  P --> M[Match English local authority GSS code]
  O[ONS neighbourhood and community API] --> C[Bounded daily dataset cache]
  C --> M
  M --> R[Belonging percentage / period / 95% interval]
```

The endpoint is exposed on the separate service, not yet on the production app.
