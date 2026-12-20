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
