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

## Screenshots

Live screenshots have not yet been captured or verified.

## Attribution and access

This overview was prepared from the supplied TAD-Ai source archive. It does not establish individual authorship of the underlying code. Production source is not distributed here. No open-source licence is granted by this overview.
