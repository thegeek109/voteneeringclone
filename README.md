# PDP Plateau Situation Room

Private election situation room for the Peoples Democratic Party, Plateau State (repository: `ballot-insight`).

PDP polling-unit agents photograph Form EC8A, the system reads the figures (OCR), the agent confirms them on their phone, and the situation room follows results, agent activity and incidents live from State → LGA → Ward → Polling Unit.

**Specification:** [`docs/requirements/situation-room-v1.md`](docs/requirements/situation-room-v1.md) (source of truth)

## Key dates

- 16 Jan 2027 — Presidential election (live rehearsal)
- 6 Feb 2027 — **Plateau governorship election (go-live)**

## Components

- Situation room web app (light/dark): results, drill-down, agents, incidents, review, setup
- Agent app: installable mobile web app, wrapped for Android
- Central API (FastAPI) with PostgreSQL/PostGIS and Cloudflare R2 photo storage

## Scope

- All 17 LGAs of Plateau State
- About 7,000 polling-unit agents
- Tracked parties: PDP, APC, ADC, LP, NDC + all other parties combined

## Technology

- Web: Next.js 16, TypeScript, Tailwind CSS
- Backend: Python, FastAPI, SQLAlchemy, Alembic
- Database: PostgreSQL with PostGIS
- Storage: Cloudflare R2
- OCR: vision model behind a swappable provider adapter

## Principles

- The original EC8A photo is never modified.
- OCR figures and agent-confirmed figures are stored separately; OCR never overwrites the agent.
- Failed checks flag a result for a human; they never change figures.
- Corrections create new versions; all reviews are audited.
- Polling-unit codes are strings (e.g. `031-12-02-006`).
- All figures are agent-reported, not official INEC results.
