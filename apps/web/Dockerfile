# Situation room + agent app (Next.js). Build context: repo root.
FROM node:22-slim

RUN corepack enable
WORKDIR /repo
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/
RUN pnpm install --frozen-lockfile --filter web

COPY apps/web apps/web
COPY packages packages
# /api/v1 is forwarded to API_URL, fixed at build time (next.config.ts).
ARG API_URL
RUN test -n "$API_URL" || (echo "API_URL is not set: set it on the web service" && exit 1)
# The public live site's address for the sign-in page's "See live results"
# (e.g. https://live.voteneering.ng); unset: the room host's own /live.
ARG NEXT_PUBLIC_LIVE_URL
ENV API_URL=$API_URL NEXT_PUBLIC_LIVE_URL=$NEXT_PUBLIC_LIVE_URL NEXT_TELEMETRY_DISABLED=1
RUN pnpm --filter web build

WORKDIR /repo/apps/web
CMD ["sh", "-c", "exec node node_modules/next/dist/bin/next start -H 0.0.0.0 -p ${PORT:-3000}"]
