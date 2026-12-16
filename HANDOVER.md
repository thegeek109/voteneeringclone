# Hand-over

This is a clean copy of the project's code, taken from the `staging` branch on 16 Dec 2026, with a fresh git history. It holds no passwords, keys, connection strings, real phone numbers or agent names. You set up every outside service with **your own accounts**.

## What the project is

**PDP Plateau Situation Room**: a private election situation room. About 7,000 polling-unit agents use an installable phone web app to:
- check in;
- photograph Form EC8A, the result sheet;
- type the figures by hand.

OCR reads the sheet only to check it, and never fills in or changes an agent's figures. The situation room watches results, agents and incidents from State down to LGA, Ward and Polling Unit. Every figure is **agent-reported**, never official.

- `apps/web`: Next.js 16 (App Router), TypeScript, Tailwind v4. It holds the situation room and the agent app.
- `apps/api`: FastAPI, SQLAlchemy 2 and Alembic on PostgreSQL with PostGIS. Managed with `uv`.
- `docs/requirements/situation-room-v1.md` is **the source of truth**. Read it before changing a feature.
- `CLAUDE.md` describes the architecture and rules in detail. It was written for an AI coding assistant, but it is the best map of the code.
- `docs/backlog.md` lists open work.

## Running it locally

You need:
- Docker;
- Node 22+ and pnpm (the version in `package.json`);
- Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
pnpm install                                  # repo root
docker compose up -d --wait test-db           # Postgres 18 + PostGIS on 127.0.0.1:55432 (no password, data in memory)
```

### API (`apps/api`)
```bash
cp .env.example .env    # then edit
uv sync
uv run alembic upgrade head
uv run python -m app.cli create-superadmin --email you@example.org --name "Your Name"
uv run python -m app.cli load-election --file tests/sample-data/test-election.json
uv run uvicorn app.main:app --reload          # http://127.0.0.1:8000, routes under /api/v1
uv run python -m app.worker                   # background jobs (photo checks, OCR, SMS); run alongside the API
```

For local work, point `DATABASE_URL` at a database of your own. You can create a second database on the Docker server for this, because the tests wipe `ballot_test`. Keep these development stand-ins in `.env`:

| Setting | Local value | What it does |
|---|---|---|
| `SMS_PROVIDER` | `console` | SMS text goes to the server log, nothing is sent (PIN sending is refused) |
| `STORAGE_PROVIDER` | `local` | Photos are kept in `apps/api/var/uploads`, with signed links that behave like R2's |
| `OCR_PROVIDER` | `fake` | Returns a canned reading (`OCR_FAKE_FILE` to change it) |
| `COOKIE_SECURE` | `false` | Cookies work over plain http |

With `ENVIRONMENT=production`, the API refuses to start while any of these stand-ins is on.

### Web (`apps/web`)
```bash
pnpm dev:web          # from the repo root; forwards /api/v1 to API_URL (default http://127.0.0.1:8000)
```

### Tests
- **API, fast:** `uv run pytest --local-db`, on the Docker `test-db`. The tests **drop every table** in their database, so never point them at anything real.
- **API, against a Neon test branch:** `uv run pytest` with `TEST_DATABASE_URL` set. This is slow; use it for migration changes.
- **Web:** `pnpm typecheck`, `pnpm lint`, `pnpm test`, `pnpm build` (in `apps/web`).
- **End-to-end:** `e2e/`. `e2e/stack.sh` starts a throw-away stack on its own ports with a **fake eBulkSMS** (`e2e/fake_ebulksms.py`). `node walk.mjs` then drives the browser through the whole flow. Read the headers of both files first.

## Services you must set up with your own accounts

Nothing from the previous deployment comes with this copy. Create each of these yourself, and keep every secret in the host's settings, never in git.

| Service | What it's for | Settings |
|---|---|---|
| **GitHub** (or any git host) | the code; push this copy to a new private repository of yours | none |
| **Railway** (or any Docker host) | two services from the Dockerfiles, `apps/api` and `apps/web`, built with the repo root as context (`railway.json` in each app) | API: all of `apps/api/.env.example`. Web: `API_URL` |
| **Neon** (or any Postgres 18 + PostGIS) | the database: one main branch, plus a separate empty test branch | `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL` |
| **Cloudflare R2** | a private bucket for result-sheet photos (never public) | `STORAGE_PROVIDER=r2`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` |
| **eBulkSMS** | agent PIN SMS, with **your own approved sender ID** | `SMS_PROVIDER=ebulksms`, `EBULKSMS_USERNAME`, `EBULKSMS_API_KEY`, `EBULKSMS_SENDER` |
| **An AI key for OCR** | a vision model reads the sheet: Anthropic (default), Qwen or DeepSeek | `OCR_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` (or the Qwen/DeepSeek settings) |

Also:
- Set `SECRET_KEY` to a long random string. It encrypts MFA secrets: generate one, and never reuse one from elsewhere.
- **Production database role:** the API must connect as a role that does **not own** the tables. Use the scripts in `infrastructure/db-roles/` and fill in your own password. Migrations run separately as the owner.
- **Sender ID in messages:** the PIN SMS text starts with the previous sender name, "Kefiano" (`app/services/sms.py`, `pin-slips.tsx`, the tests and the spec). Change it to your sender ID in all those places together.
- **Product name and domain:** the product name "Voteneering" and the public live-site domain `live.voteneering.ng` appear in the UI, the spec and the tests. Change them to yours, and set `LIVE_HOSTS` and `NEXT_PUBLIC_LIVE_URL` to match.
- **INEC IReV mirror:** `irev_api_base` in `app/core/config.py` points at a third-party mirror. Confirm you may use it, or point it elsewhere. Set `IREV_USER_AGENT` to name your organisation.
- The links to the approved UI designs were private and have been removed (`<link removed>`). Ask the project owner for an export.

## Working rules (from CLAUDE.md)

**Domain rules: do not break.**
- Form EC8A has 8 numbered fields in form order, a party table (figures and words), total valid votes repeated under the table, and the S/N. The agent's confirm screen follows the form's order.
- Tracked parties are PDP, APC, ADC, LP and NDC, plus one combined "All other parties". Party lists are per-election configuration, never hard-coded.
- PU codes are strings like `31-12-02-006`, with leading zeros kept. Never store them as numbers.
- The original photo is never modified: the phone uploads the camera's original JPEG bytes. The only exception is a photo over the size limit, which is shrunk and recorded as shrunk. Photos come from the phone's own camera app. A photo older than about 2 minutes is refused.
- OCR values and agent figures are stored separately. OCR never overwrites, approves or publishes figures, and nothing is pre-filled on the phone.
- Failed arithmetic checks never change a figure; they flag the result for a person.
- A correction makes a new version. Earlier versions and every review action stay in the audit log. The append-only triggers must never be loosened.
- Every figure shown is **agent-reported**, never "official" or INEC, and the UI says so.
- Dashboard totals count each polling unit once and show how many PUs they cover.
- Submissions carry an idempotency key, so a retry never creates a duplicate.
- Whether an agent may submit for a PU is decided only by `assignment_at_capture` in `app/services/agents.py`. The phone's clock is not trusted. Never widen this rule.
- The EC8A checks exist in three places that must change together: `apps/api/app/services/checks.py`, `apps/web/src/lib/ec8a/checks.ts` and `packages/ec8a-checks/vectors.json`.
- Enforce role and area scope on the server, on every request.

**UI rules**
- Fonts: Schibsted Grotesk for text, IBM Plex Mono for all figures.
- Colours: PDP deep green (`#0A3D24`, `#0B6B3A`) carries the UI. The tricolour appears only as a thin stripe. Warnings are amber; danger is a separate alert red.
- Situation room: light and dark mode. Agent app: light only and high contrast, with one primary action per screen, 56 px primary buttons and touch targets of at least 44 px.
- Every status has a text label. No gradients, emoji, decorative charts or generic card grids.

**Process**
- Before each push, run web typecheck, lint, tests and build; the full API suite locally (also as the non-owner app role); check there is one Alembic head; run the Neon tests when a migration changes; and do the e2e walk for user-facing changes.
- A start-up crash takes the deployed API down: run migrations and a smoke test before you push.
- Never commit `.env` files, real agent lists, real phone numbers or any secret. Print only the last 4 digits of a phone number in logs and reports.
- Tests drop every table in their database: never point `TEST_DATABASE_URL` at a real database.
- Prefer simple, robust solutions; election days are fixed deadlines.
