#!/usr/bin/env bash
# Local stack for the end-to-end walk: a throwaway Postgres + PostGIS, the API
# and worker running as a non-owner role (like production), and a production
# build of the web app. Development only; nothing here touches staging.
#
#   e2e/stack.sh up [--build]   fresh database, base data, start API, worker, web
#   e2e/stack.sh down           stop everything and delete the database
#
# Ports (127.0.0.1 only): database 55436, API 8031, web 3031, fake eBulkSMS 8039.
# PY: the API's Python (default: "uv run python" in apps/api).
# E2E_WORK: scratch folder (default: $TEMP/ballot-e2e): logs, uploads, accounts.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${E2E_WORK:-${TEMP:-/tmp}/ballot-e2e}"
# Windows (Git Bash): give Python C:/... paths, not /c/... ones.
if command -v cygpath >/dev/null; then ROOT="$(cygpath -m "$ROOT")"; WORK="$(cygpath -m "$WORK")"; fi
PY="${PY:-uv run python}"
DB=ballot-e2e-db
OWNER_URL="postgresql://e2e_owner@127.0.0.1:55436/e2e"
APP_URL="postgresql://ballot_app@127.0.0.1:55436/e2e"
export MSYS_NO_PATHCONV=1

stop() {
  for f in "$WORK"/*.pid; do
    [ -f "$f" ] || continue
    pid=$(cat "$f"); taskkill //F //T //PID "$pid" >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true
    rm -f "$f"
  done
}

case "${1:-}" in
down)
  stop
  docker rm -f "$DB" >/dev/null 2>&1 || true
  echo "stopped; database deleted"
  exit 0 ;;
up) ;;
*) echo "usage: $0 up [--build] | down"; exit 2 ;;
esac

stop
# Another stack (another work folder) on the same ports would answer the walk with old code and data.
for port in 3031 8031 8039; do
  if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$port/"; then
    echo "port $port is in use (another e2e stack?): run 'E2E_WORK=<its folder> bash stack.sh down' first"; exit 1
  fi
done
mkdir -p "$WORK"
rm -rf "$WORK/uploads" "$WORK/shots" "$WORK"/profile-* "$WORK/findings.json" "$WORK/ward-incident.json" && mkdir -p "$WORK/uploads" "$WORK/shots"

# 1. Database: Postgres 18 + PostGIS 3.6 like Neon, in memory, local only, no password.
docker rm -f "$DB" >/dev/null 2>&1 || true
docker run -d --name "$DB" -p 127.0.0.1:55436:5432 --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e PGDATA=/var/lib/postgresql/data/pgdata \
  postgis/postgis:18-3.6 postgres -c fsync=off -c synchronous_commit=off >/dev/null
# The image starts Postgres once to set up, then restarts it: wait for the restart, not the first start.
for _ in $(seq 1 120); do docker logs "$DB" 2>&1 | grep -q "PostgreSQL init process complete" && break; sleep 1; done
for _ in $(seq 1 60); do docker exec "$DB" psql -U postgres -qtAc "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
psql_su() { docker exec "$DB" psql -v ON_ERROR_STOP=1 -U postgres -d "$1" -qtAc "$2"; }
psql_su postgres "CREATE ROLE e2e_owner LOGIN; CREATE ROLE ballot_app LOGIN NOINHERIT;"
psql_su postgres "CREATE DATABASE e2e OWNER e2e_owner;"
psql_su e2e "CREATE EXTENSION postgis; CREATE EXTENSION pgcrypto; GRANT CONNECT ON DATABASE e2e TO ballot_app;
  GRANT USAGE ON SCHEMA public TO ballot_app;
  ALTER DEFAULT PRIVILEGES FOR ROLE e2e_owner IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ballot_app;
  ALTER DEFAULT PRIVILEGES FOR ROLE e2e_owner IN SCHEMA public GRANT SELECT, USAGE ON SEQUENCES TO ballot_app;"

# 2. Migrations and base data as the owner.
cd "$ROOT/apps/api"
DATABASE_URL="$OWNER_URL" $PY -m alembic upgrade head 2>&1 | tail -1
DATABASE_URL="$OWNER_URL" $PY "$ROOT/e2e/seed_base.py" "$WORK"

# 3. A fake eBulkSMS (e2e/fake_ebulksms.py) on 127.0.0.1:8039: PINs by SMS go
#    there, never to the real eBulkSMS. Two staff-style numbers on the TEST
#    list are allowlisted; every other walk number is synthetic (never texted).
SMS_KEY="e2e-fake-key-$(date +%s)"
$PY "$ROOT/e2e/fake_ebulksms.py" "$WORK" 8039 walk.sms@example.org "$SMS_KEY" > "$WORK/fake-sms.log" 2>&1 & echo $! > "$WORK/fake-sms.pid"

# 4. API and worker as the app role (owns nothing), local photo store, fake OCR.
#    The fake OCR reads a Presidential title on the Governorship walk, with no code
#    boxes: the result is flagged as the wrong sheet and noted "Sheet not verified".
echo '{"title": "2027 GENERAL ELECTION - PRESIDENTIAL ELECTION"}' > "$WORK/fake-ocr.json"
cat > "$WORK/env.sh" <<EOF
export DATABASE_URL="$APP_URL" MIGRATION_DATABASE_URL="$OWNER_URL" ENVIRONMENT=development
export STORAGE_PROVIDER=local STORAGE_LOCAL_DIR="$WORK/uploads" OCR_PROVIDER=fake OCR_FAKE_FILE="$WORK/fake-ocr.json"
export SMS_PROVIDER=ebulksms EBULKSMS_BASE_URL=http://127.0.0.1:8039 EBULKSMS_USERNAME=walk.sms@example.org
export EBULKSMS_API_KEY="$SMS_KEY" EBULKSMS_SENDER=Kefiano EBULKSMS_DND=1 EBULKSMS_LOW_BALANCE=500
export SMS_TEST_ALLOWLIST="08030008103,08030008199" SMS_MIN_INTERVAL_MS=100
export SECRET_KEY="e2e-local-only-$(date +%s)-not-a-real-secret-xxxxxxxxxxxx" COOKIE_SECURE=false
EOF
# shellcheck disable=SC1091
. "$WORK/env.sh"
$PY -m uvicorn app.main:app --host 127.0.0.1 --port 8031 > "$WORK/api.log" 2>&1 & echo $! > "$WORK/api.pid"
$PY -m app.worker > "$WORK/worker.log" 2>&1 & echo $! > "$WORK/worker.pid"

# 5. Web: a production build pointed at the local API (API_URL is read at build time).
cd "$ROOT/apps/web"
if [ "${2:-}" = "--build" ] || [ ! -f .next/BUILD_ID ] || [ "$(cat .next/e2e-api 2>/dev/null)" != "8031" ]; then
  API_URL=http://127.0.0.1:8031 pnpm build > "$WORK/build.log" 2>&1
  echo 8031 > .next/e2e-api
fi
# The live site's own host for the walk's live phase (requests carry Host: live.walk.test).
LIVE_HOSTS=live.walk.test pnpm start -p 3031 > "$WORK/web.log" 2>&1 & echo $! > "$WORK/web.pid"

for _ in $(seq 1 60); do
  curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3031/api/v1/health 2>/dev/null | grep -q 200 && break; sleep 1
done
echo "stack up: web http://127.0.0.1:3031 (API behind it); work folder $WORK"
