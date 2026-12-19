# UniTAD — student lifestyle platform

Website: https://tadorg.com

UniTAD brings student accommodation, employment and everyday student support into one platform. This repository is a public technical overview, not the production application or an open-source release.

## Product areas

The supplied source includes modules for accommodation search, jobs, events, budgeting, meals, student networking, settlement checklists, CV support and visa guidance. The presence of a module does not establish that it is currently deployed.

## Engineering overview

- Web: Next.js 16, React 19 and TypeScript.
- Mobile: Expo and React Native.
- API: Python and FastAPI.
- Persistence: PostgreSQL and SQLAlchemy.
- Payments: Stripe integration.
- Development: Docker, automated workflows and test suites.

The web and mobile clients interact with a backend that separates API handlers, data models and business services. Production implementation, security configuration and commercial integrations are intentionally excluded.

## Public architecture

```mermaid
flowchart TD
  U["Student"] --> W["Web client (Next.js / React)"]
  U --> M["Mobile client (Expo / React Native; source architecture)"]
  W --> A["FastAPI backend"]
  M --> A
  A --> S["Application services: listings, profile, budgeting, checklist"]
  S --> D["PostgreSQL data layer"]
  S --> I["External service and data integrations"]
  S --> P["Payment integration (Stripe)"]
```

This is a deliberately simplified logical view based on the technical overview, not a production network diagram. It excludes private endpoints, credentials, internal topology and proprietary algorithms. The mobile/client and integration relationships describe the source architecture; they are not independent verification of production deployment.

## Verified live public website screenshots

Captured from [the public website](https://www.tadorg.com/) on 20 December 2026, without signing in. The examples displayed on the public landing page illustrate the product proposition; they are not proof of individual student outcomes or live matching results.

| Light mode | Dark mode |
| --- | --- |
| ![Live homepage in light mode](screenshots/home-light.jpg) | ![Live homepage in dark mode](screenshots/home-dark.jpg) |

![Live public how-it-works section](screenshots/how-it-works.jpg)

The accommodation route requires an account. Authenticated feature screens and underlying data have not been independently verified here. No student account data is included.

## Attribution and access

This overview was prepared from the supplied TAD-Ai source archive. It does not establish individual authorship of the underlying code. Production source is not distributed here. No open-source licence is granted by this overview.
