> **Superseded (10 Nov 2026).** The route plan, placeholder screens and visual tokens here are replaced by the approved UI designs (<link removed>) and [`requirements/situation-room-v1.md`](requirements/situation-room-v1.md). Reuse individual ideas (e.g. honest empty/unavailable states, server-only API client) only where they fit the v1 spec.

## Ballot Insight: Phase 1 Frontend Implementation Package

Every path is under `src/` unless stated otherwise. `@/` is assumed to map to `src/`. **Confirm this in `tsconfig.json`.** Items marked `PROVISIONAL` are my proposals and need product-owner or designer confirmation. Items marked `UNCONFIRMED` depend on a FastAPI or auth decision that has not been made.

---

### 0. Guardrails and conflict protocol

#### 0.1 What Phase 1 delivers and withholds

| Delivers                                                    | Withholds (do not build)                                       |
| ----------------------------------------------------------- | -------------------------------------------------------------- |
| Tokens, fonts, surface densities                            | Authentication, sessions, `proxy.ts`, the `(auth)` route group |
| UI primitives and trust-ladder domain components            | Offline engine, IndexedDB, outbox, PWA manifest                |
| Three surface shells with real navigation                   | SSE/realtime client, TanStack Query                            |
| Route skeletons with honest empty and unavailable states    | Maps, charts beyond `TierBreakdown`, virtualised tables        |
| Typed API layer with an endpoint registry marked `proposed` | Any data fetching that assumes the endpoints exist             |
| Tests, a dev-only fixture gallery, lint guards              | i18n, saved views, exports                                     |

**Phase 1 adds zero runtime dependencies.** Accessible overlays use native `<dialog>`. Icons are inline SVG. Add only dev dependencies for testing, and only if absent: `vitest`, `@testing-library/react`, `@testing-library/jest-dom`, `jsdom`, and `@axe-core/playwright` (or `vitest-axe`). `server-only` is also acceptable if `import 'server-only'` doesn’t resolve.

#### 0.2 Inventory first, then conflict rules

Before writing any file, run these and paste the results into the PR description:

bash

```bash
git ls-files 'src/app/**' 'src/components/**' 'src/lib/**' 'src/styles/**' | sort
ls tailwind.config.* postcss.config.* components.json 2>/dev/null
grep -n "paths" -A4 tsconfig.json
cat package.json | grep -E '"(next|react|react-dom|tailwindcss|@tailwindcss/postcss|clsx|tailwind-merge|class-variance-authority|lucide-react|vitest|jest|@playwright/test|storybook)"'
grep -rn "cacheComponents\|rewrites\|output:" next.config.*
```

| If this already exists         | Action                                                                                                                                                                                                                                                          |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `app/layout.tsx`               | **Merge.** Add the font variable, skip link, metadata template, and `lang`. Preserve existing providers and analytics.                                                                                                                                          |
| `app/page.tsx`                 | Both it and `(public)/page.tsx` resolve to `/`. If it is create-next-app boilerplate, delete it and create `(public)/page.tsx`. If it holds real content, `git mv` it to `(public)/page.tsx` and record that in the PR. If the intent is unclear, stop and ask. |
| `app/globals.css`              | **Append** the token block below. Do not delete existing rules. Report any `--color-*` name collisions.                                                                                                                                                         |
| `tailwind.config.*`            | Leave in place. Tokens go in CSS `@theme`. If the config defines overlapping colours, report them.                                                                                                                                                              |
| shadcn/ui or `components/ui/*` | Reuse and extend existing primitives instead of duplicating them. Where this package names a primitive that already exists, adapt this spec to the existing API and list the deviations.                                                                        |
| `lib/utils.ts` exporting `cn`  | Reuse it and skip `lib/cn.ts`.                                                                                                                                                                                                                                  |
| `middleware.ts` / `proxy.ts`   | Do not touch it. Report what it does.                                                                                                                                                                                                                           |
| Storybook                      | Add stories there instead of creating the dev gallery route (§9, step 8).                                                                                                                                                                                       |
| Any file listed in §9          | Show `git diff` before and after. Never overwrite.                                                                                                                                                                                                              |

Where the plan below says **CREATE**, it means “create if absent, otherwise MERGE and report.”

#### 0.3 Environment variables (`.env.example`, MERGE)

bash

```bash
# FastAPI base URL including any version prefix. UNCONFIRMED: prefix is not known.
API_BASE_URL=
# Phase 1 default is false. Endpoints marked 'proposed' are never called unless this is "true".
API_ENABLE_PROPOSED=false
# Stopgap, NOT authorisation. Hides /ops and /agent (404) until the auth decision lands.
ENABLE_PRIVATE_SURFACES=false
NEXT_PUBLIC_SITE_URL=http://localhost:3000
```

#### 0.4 Auth decision gate (Supabase vs FastAPI session)

Phase 1 creates only display types in `lib/auth/types.ts` and no functions. When the decision lands, each option changes the same four places:

- **Supabase session:** `@supabase/ssr` cookie client, `proxy.ts` session refresh, and FastAPI verifying the Supabase JWT.
- **FastAPI session:** a same-origin `rewrites` proxy, a FastAPI-issued httpOnly cookie, and a `getSession()` helper that calls `/auth/me` (`UNCONFIRMED`).
- **Both options change:** `(auth)/login`, `lib/auth/session.ts`, `proxy.ts`, and the `ENABLE_PRIVATE_SURFACES` gate, which is then deleted.
- **Neither option changes:** any component, layout, or token in this package.

---

### 1. Design tokens (`app/globals.css`)

Notes before the CSS:

- Given brand values are `#14243A`, `#16845B`, `#F7F8FA`, `#FFFFFF`, `#182230`, `#667085`, `#D99A27`, and `#C83D45`. Everything else is **derived and PROVISIONAL**.
- **Green is reserved.** It means *verified* or *live/healthy* only. Do not use it for generic buttons, links, or progress fills. Coverage fills use navy so they never imply verification.
- Warning amber `#D99A27` is about 2.4:1 on white. Use it for fills, borders, and icons only. Amber text uses `--color-warn-text`.
- Error `#C83D45` is about 5:1 on white but only about 4.4:1 on its own tint. Text on tinted error surfaces uses `--color-danger-text`.
- **Correction to my earlier note:** AA depends on ratio, not size. Muted text `#667085` is about 5:1 on white and about 4.7:1 on `#F7F8FA`. It may be used at 12–13px on those two surfaces only, never on tinted or navy surfaces. All ratios are hand-computed, so **re-verify with a tool** (a CI check is in §9).

css

```css
@import "tailwindcss";

@theme {
  /* ---------- Typography ---------- */
  --font-sans: var(--font-inter), ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;

  /* ---------- Navy (900 = brand #14243A) ---------- */
  --color-navy-50:  #F2F5F9;
  --color-navy-100: #E3E8F0;
  --color-navy-200: #C5CFDE;
  --color-navy-300: #9AABC4;
  --color-navy-400: #6F86A8;
  --color-navy-500: #4A6590;
  --color-navy-600: #36507A;
  --color-navy-700: #2A4468;
  --color-navy-800: #1C3250;
  --color-navy-900: #14243A;
  --color-navy-950: #0D1827;

  /* ---------- Leaf green (600 = brand #16845B). Reserved: verified / live. ---------- */
  --color-leaf-50:  #E7F4EE;
  --color-leaf-100: #C9E8DA;
  --color-leaf-200: #9DD3BC;
  --color-leaf-600: #16845B;
  --color-leaf-700: #0F6B49;
  --color-leaf-800: #0D563B;

  /* ---------- Neutrals ---------- */
  --color-canvas:         #F7F8FA;  /* brand background */
  --color-surface:        #FFFFFF;  /* brand surface */
  --color-surface-sunken: #F2F4F7;
  --color-line:           #E4E7EC;
  --color-line-strong:    #D0D5DD;
  --color-ink:            #182230;  /* brand main text */
  --color-ink-secondary:  #344054;
  --color-ink-muted:      #667085;  /* brand secondary text. Only on canvas/white. */
  --color-ink-subtle:     #98A2B3;  /* NON-TEXT only: disabled, decorative rules */

  /* ---------- Warning ---------- */
  --color-warn:        #D99A27;     /* brand. Fills, borders, icons. NEVER text. */
  --color-warn-50:     #FBF3E2;
  --color-warn-100:    #F6E2B5;
  --color-warn-text:   #8A5A00;     /* text on warn-50/white (about 5:1) */

  /* ---------- Error ---------- */
  --color-danger:       #C83D45;    /* brand */
  --color-danger-50:    #FBEBEC;
  --color-danger-100:   #F5CDD0;
  --color-danger-700:   #A5303A;
  --color-danger-text:  #A5303A;    /* text on danger-50 (about 5.9:1) */

  /* ---------- Interaction ---------- */
  --color-focus:         #14243A;   /* on light surfaces */
  --color-focus-on-dark: #FFFFFF;   /* on navy surfaces (ops rail) */

  /* ---------- Shape & elevation ---------- */
  --radius-sm: 4px;
  --radius-md: 6px;
  --radius-lg: 10px;
  --shadow-popover: 0 4px 16px rgb(20 36 58 / 0.14);  /* the only shadow in the system */

  /* ---------- Breakpoints (Tailwind defaults kept; ops rail appears at lg) ---------- */
}

/* ===== Surface densities and type scale =====
   Components use `h-(--row-h)`, `h-(--control-h)`, and the text-* utilities below. */
:root {
  color-scheme: light;
  --rail-w: 13.75rem;
  --bottom-bar-h: 4.5rem;
}

[data-surface="public"] {
  --row-h: 48px;  --pad-x: 16px;  --control-h: 44px;
  --fs-title: 2rem;      --lh-title: 2.5rem;
  --fs-section: 1.25rem; --lh-section: 1.75rem;
  --fs-body: 1rem;       --lh-body: 1.625rem;
  --fs-data: 0.875rem;   --lh-data: 1.25rem;
  --fs-meta: 0.8125rem;  --lh-meta: 1.125rem;
}
[data-surface="ops"] {
  --row-h: 32px;  --pad-x: 12px;  --control-h: 32px;
  --fs-title: 1.25rem;   --lh-title: 1.75rem;
  --fs-section: 0.9375rem; --lh-section: 1.25rem;
  --fs-body: 0.8125rem;  --lh-body: 1.25rem;
  --fs-data: 0.8125rem;  --lh-data: 1.125rem;
  --fs-meta: 0.75rem;    --lh-meta: 1rem;
  font-variant-numeric: tabular-nums;
}
[data-surface="agent"] {
  --row-h: 56px;  --pad-x: 16px;  --control-h: 52px;
  --fs-title: 1.375rem;  --lh-title: 1.75rem;
  --fs-section: 1.125rem; --lh-section: 1.5rem;
  --fs-body: 1rem;       --lh-body: 1.5rem;   /* 16px minimum: prevents iOS focus zoom */
  --fs-data: 1rem;       --lh-data: 1.5rem;
  --fs-meta: 0.875rem;   --lh-meta: 1.25rem;
}

@utility text-title   { font-size: var(--fs-title);   line-height: var(--lh-title);   font-weight: 600; letter-spacing: -0.01em; }
@utility text-section { font-size: var(--fs-section); line-height: var(--lh-section); font-weight: 600; }
@utility text-body    { font-size: var(--fs-body);    line-height: var(--lh-body); }
@utility text-data    { font-size: var(--fs-data);    line-height: var(--lh-data); }
@utility text-meta    { font-size: var(--fs-meta);    line-height: var(--lh-meta); }

@layer base {
  html { background: var(--color-canvas); color: var(--color-ink); -webkit-text-size-adjust: 100%; }
  body { font-family: var(--font-sans); }
  :focus-visible { outline: 2px solid var(--color-focus); outline-offset: 2px; border-radius: 2px; }
  .on-dark :focus-visible { outline-color: var(--color-focus-on-dark); }
  ::selection { background: var(--color-navy-100); }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      animation-duration: 0.01ms !important; animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important; scroll-behavior: auto !important;
    }
  }
}
```

Usage notes for the agent:

- Tailwind 4 syntax is `h-(--control-h)`, not `h-[var(--control-h)]`.
- Numeric table cells use `tabular-nums`. Ops gets it globally, and public and agent apply it per cell.
- If `tailwind.config.*` exists and defines `colors`, keep it. Do not set `--color-*: initial`.

---

### 2. Foundation modules

#### 2.1 `lib/cn.ts` (skip if `cn` exists)

ts

```ts
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(' ');
}
```

#### 2.2 `lib/format/number.ts`

ts

```ts
export const EM_DASH = '—'; // the ONLY representation of "unknown". Never render 0 for unknown.
const nf = new Intl.NumberFormat('en-NG');

export function formatCount(n: number | null | undefined): string {
  return n == null || !Number.isFinite(n) ? EM_DASH : nf.format(n);
}

/** Floors to 1 dp using integer math so 99.96% never displays as 100.0%. */
export function formatShare(part: number | null, whole: number | null): string {
  if (part == null || whole == null || whole <= 0) return EM_DASH;
  return `${(Math.floor((part * 1000) / whole) / 10).toFixed(1)}%`;
}
```

#### 2.3 `lib/format/datetime.ts`

ts

```ts
import { EM_DASH } from './number';
const TZ = 'Africa/Lagos';
const fmt = new Intl.DateTimeFormat('en-NG', {
  timeZone: TZ, day: 'numeric', month: 'short', year: 'numeric',
  hour: '2-digit', minute: '2-digit', hour12: false, timeZoneName: 'short',
});

/** "2 Nov 2026, 14:05 WAT". Input is ISO-8601 UTC from the API. */
export function formatDateTimeLagos(iso: string | null | undefined): string {
  if (!iso) return EM_DASH;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? EM_DASH : fmt.format(d);
}

export function formatAge(iso: string, nowMs: number): string {
  const s = Math.max(0, Math.round((nowMs - Date.parse(iso)) / 1000));
  if (s < 60) return 'just now';
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
}
```

#### 2.4 `lib/config/*`

ts

```ts
// lib/config/surfaces.ts
export function privateSurfacesEnabled(): boolean {
  return process.env.ENABLE_PRIVATE_SURFACES === 'true';
}

// lib/config/freshness.ts  (PROVISIONAL thresholds. Product owner to confirm.)
export const STALE_AFTER_SECONDS = { public: 900, ops: 120, agent: 300 } as const;

// lib/config/site.ts
export const SITE = {
  name: 'Ballot Insight',
  nav: [
    { label: 'Elections', href: '/elections' },
    { label: 'Find a polling unit', href: '/polling-units' },
    { label: 'Methodology', href: '/methodology' },
    { label: 'Sources', href: '/sources' },
  ],
  footerLinks: [
    { label: 'Methodology', href: '/methodology' },
    { label: 'Sources', href: '/sources' },
    { label: 'Corrections', href: '/corrections' },
    { label: 'About', href: '/about' },
  ],
  // PROVISIONAL. Confirm legal wording. Contact address and data licence are open items.
  independenceStatement:
    'Ballot Insight is an independent election monitoring platform. It is not part of any electoral commission, government body or political party.',
} as const;
```

#### 2.5 `lib/auth/types.ts` (types only, no functions)

ts

```ts
export type Role = 'field_agent' | 'verification_officer' | 'coordinator' | 'administrator'; // UNCONFIRMED names
export interface UserSummary { displayName: string; role: Role; }
```

#### 2.6 Domain types

ts

```ts
// lib/domain/geo.ts
export type GeoLevel = 'country' | 'state' | 'lga' | 'ward' | 'polling_unit';
export interface GeoRef { level: GeoLevel; code: string; name: string; }

// lib/domain/source.ts
export type SourceKind = 'agent' | 'observer' | 'bi_verified' | 'electoral_commission';
export interface SourceRef { kind: SourceKind; name: string; ref?: string; }

// lib/domain/election.ts   // SHAPES PROVISIONAL: replace with openapi-typescript output
export type ElectionPhase = 'upcoming' | 'in_progress' | 'concluded';
export interface ElectionSummary { id: string; slug: string; name: string; date: string; phase: ElectionPhase; }
export interface ResultsSummary {
  electionId: string; geo: GeoRef;
  /** Units whose HIGHEST available tier is X. Mutually exclusive: backend must guarantee sum <= totalUnits. */
  tierCounts: TierCounts;
  totalUnits: number | null;
  updatedAt: string | null;
}
export interface PollingUnitSummary { code: string; name: string; geoPath: GeoRef[]; highestTier: ResultStatus | null; }
export interface Paginated<T> { items: T[]; nextCursor: string | null; total: number | null; updatedAt: string | null; }
```

#### 2.7 API layer (typed, server-only, honest about missing endpoints)

**`lib/api/endpoints.ts`**

ts

```ts
export type EndpointStatus = 'proposed' | 'confirmed';
export interface EndpointDef {
  method: 'GET' | 'POST' | 'PATCH';
  path: string;                      // {param} placeholders
  status: EndpointStatus;
  note?: string;
}

/** Every endpoint the frontend consumes. Flip to 'confirmed' ONLY after verifying against /openapi.json. */
export const ENDPOINTS = {
  electionsList:      { method: 'GET', path: '/elections',                      status: 'proposed' },
  electionDetail:     { method: 'GET', path: '/elections/{slug}',               status: 'proposed' },
  electionResults:    { method: 'GET', path: '/elections/{electionId}/results', status: 'proposed',
                        note: 'Needs tier counts, totalUnits, updatedAt. Counts must be mutually exclusive by highest tier.' },
  pollingUnitsSearch: { method: 'GET', path: '/polling-units',                  status: 'proposed', note: 'q, state, lga, ward, cursor' },
  pollingUnitDetail:  { method: 'GET', path: '/polling-units/{code}',           status: 'proposed' },
  geoChildren:        { method: 'GET', path: '/geo/{level}',                    status: 'proposed', note: 'parent query param' },
} as const satisfies Record<string, EndpointDef>;
export type EndpointKey = keyof typeof ENDPOINTS;

export function buildPath(key: EndpointKey, params: Record<string, string> = {}): string {
  return ENDPOINTS[key].path.replace(/\{(\w+)\}/g, (_, k: string) => {
    if (!(k in params)) throw new Error(`Missing path param "${k}" for ${key}`);
    return encodeURIComponent(params[k]);
  });
}
```

**`lib/api/errors.ts`**

ts

```ts
import type { EndpointKey } from './endpoints';
export type ApiErrorKind = 'not_implemented' | 'not_configured' | 'network' | 'timeout' | 'http' | 'invalid_response';
export interface ApiError {
  kind: ApiErrorKind; endpoint: EndpointKey; message: string;
  status?: number; correlationId?: string;
}
export type ApiResult<T> = { ok: true; data: T; fetchedAt: string } | { ok: false; error: ApiError };
```

**`lib/api/client.ts`**

ts

```ts
import 'server-only';
import { ENDPOINTS, buildPath, type EndpointKey } from './endpoints';
import type { ApiResult } from './errors';

export interface GetOptions<T> {
  params?: Record<string, string>;
  query?: Record<string, string | undefined>;
  revalidate?: number | false;   // undefined => no-store (Phase 1 default: never cache failures)
  tags?: string[];
  timeoutMs?: number;
  parse?: (raw: unknown) => T;   // throw to yield invalid_response. Add zod parsers once types are generated.
}

export async function apiGet<T>(key: EndpointKey, o: GetOptions<T> = {}): Promise<ApiResult<T>> {
  const def = ENDPOINTS[key];
  const fail = (kind: Parameters<typeof mk>[0], message: string, extra = {}) => ({ ok: false as const, error: mk(kind, message, extra) });
  const mk = (kind: import('./errors').ApiErrorKind, message: string, extra: object = {}) =>
    ({ kind, endpoint: key, message, ...extra });

  if (def.status === 'proposed' && process.env.API_ENABLE_PROPOSED !== 'true')
    return fail('not_implemented', `Endpoint "${key}" (${def.method} ${def.path}) is proposed and not confirmed.`);
  const base = process.env.API_BASE_URL;
  if (!base) return fail('not_configured', 'API_BASE_URL is not set.');

  const url = new URL(base.replace(/\/$/, '') + buildPath(key, o.params));
  for (const [k, v] of Object.entries(o.query ?? {})) if (v) url.searchParams.set(k, v);

  try {
    const res = await fetch(url, {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(o.timeoutMs ?? 8000),
      ...(o.revalidate === undefined ? { cache: 'no-store' as const } : { next: { revalidate: o.revalidate, tags: o.tags } }),
    });
    const correlationId = res.headers.get('x-request-id') ?? undefined;
    if (!res.ok) return fail('http', `HTTP ${res.status}`, { status: res.status, correlationId });
    const raw: unknown = await res.json();
    const data = o.parse ? o.parse(raw) : (raw as T);
    return { ok: true, data, fetchedAt: new Date().toISOString() };
  } catch (e) {
    const timeout = e instanceof DOMException && e.name === 'TimeoutError';
    return fail(timeout ? 'timeout' : e instanceof SyntaxError ? 'invalid_response' : 'network',
                e instanceof Error ? e.message : 'Unknown error');
  }
}
```

(Tidy the helper ordering and types as the repo’s lint requires. The behaviour above is the contract.)

**`lib/api/resources/{elections,results,polling-units}.ts`**: one thin function per endpoint, for example:

ts

```ts
export const getElections = () => apiGet<Paginated<ElectionSummary>>('electionsList', { revalidate: 300, tags: ['elections'] });
export const searchPollingUnits = (q: string, cursor?: string) =>
  apiGet<Paginated<PollingUnitSummary>>('pollingUnitsSearch', { query: { q, cursor } });
```

In Phase 1 every call returns `not_implemented`, which is correct. Routes render that state.

---

### 3. Result Trust Ladder

#### 3.1 Exact status mapping

| API value (`UNCONFIRMED`) | Rank | Label (exact)            | Icon shape        | Badge treatment                                                                       | Bar segment            | In bar                 |
| ------------------------- | ---- | ------------------------ | ----------------- | ------------------------------------------------------------------------------------- | ---------------------- | ---------------------- |
| `official`                | 4    | **Officially declared**  | Shield with check | Solid navy `#14243A`, white text                                                      | Solid navy             | Yes                    |
| `verified`                | 3    | **Verified**             | Check mark        | Solid green `#16845B`, white text                                                     | Solid green            | Yes                    |
| `pending_verification`    | 2    | **Pending verification** | Clock             | Amber tint bg, 1px amber border, `warn-text`                                          | Solid amber            | Yes                    |
| `reported`                | 1    | **Reported**             | Dashed circle     | White bg, 1px `ink-muted` border, `ink-secondary` text                                | Diagonal-striped slate | Yes                    |
| `rejected`                | 0    | **Rejected**             | Circle with ✕     | Sunken grey bg, `line-strong` border, muted text. Figures in rows get `line-through`. | n/a                    | No (listed separately) |
| overlay `hasDiscrepancy`  | n/a  | **Discrepancy**          | Flag              | Red border, `danger-50` bg, `danger-text`, a second chip beside the tier badge        | n/a                    | n/a                    |

Rules enforced in code and tests:

- A discrepancy may combine only with `reported`, `pending_verification`, or `verified`. The prop type forbids it on `official` and `rejected`.
- Tier is never conveyed by colour alone. Every tier has a distinct icon shape and label.
- Solid badges keep a 1px border (`border-transparent forced-colors:border-[CanvasText]`) so they stay visible in Windows High Contrast.
- Unknown API strings are never rendered as a tier. `parseResultStatus` returns `null`, and the API boundary converts that to `invalid_response`.

#### 3.2 `lib/domain/status.ts`

ts

```ts
export const RESULT_STATUSES = ['official', 'verified', 'pending_verification', 'reported', 'rejected'] as const;
export type ResultStatus = (typeof RESULT_STATUSES)[number];
export type DiscrepancyEligible = 'reported' | 'pending_verification' | 'verified';
/** Tiers shown in breakdown bars and tables, highest trust first. */
export const TIER_DISPLAY_ORDER = ['official', 'verified', 'pending_verification', 'reported'] as const;
export type Tier = (typeof TIER_DISPLAY_ORDER)[number];
export type TierCounts = Record<Tier, number | null> & { rejected?: number | null };
export type StatusIconName = 'reported' | 'pending' | 'verified' | 'official' | 'rejected' | 'discrepancy';

export interface StatusMeta {
  key: ResultStatus; rank: 0 | 1 | 2 | 3 | 4; label: string; description: string;
  icon: StatusIconName; badgeClassName: string; segmentClassName: string;
}

// description strings are PROVISIONAL: confirm against the verification policy (open question #2).
export const STATUS_META: Record<ResultStatus, StatusMeta> = {
  official: {
    key: 'official', rank: 4, label: 'Officially declared', icon: 'official',
    description: 'Declared by the electoral commission. The declaring source is shown with the figure.',
    badgeClassName: 'border-transparent bg-navy-900 text-white forced-colors:border-[CanvasText]',
    segmentClassName: 'bg-navy-900',
  },
  verified: {
    key: 'verified', rank: 3, label: 'Verified', icon: 'verified',
    description: 'Checked by Ballot Insight against the result sheet evidence.',
    badgeClassName: 'border-transparent bg-leaf-600 text-white forced-colors:border-[CanvasText]',
    segmentClassName: 'bg-leaf-600',
  },
  pending_verification: {
    key: 'pending_verification', rank: 2, label: 'Pending verification', icon: 'pending',
    description: 'Submitted and waiting for review against the result sheet.',
    badgeClassName: 'border-warn bg-warn-50 text-warn-text',
    segmentClassName: 'bg-warn',
  },
  reported: {
    key: 'reported', rank: 1, label: 'Reported', icon: 'reported',
    description: 'Submitted by an independent agent or observer. Not yet reviewed by Ballot Insight.',
    badgeClassName: 'border-ink-muted bg-surface text-ink-secondary',
    segmentClassName: 'bg-[repeating-linear-gradient(135deg,var(--color-ink-muted)_0_3px,var(--color-surface)_3px_6px)]',
  },
  rejected: {
    key: 'rejected', rank: 0, label: 'Rejected', icon: 'rejected',
    description: 'Set aside as invalid. Kept in the audit record and excluded from totals.',
    badgeClassName: 'border-line-strong bg-surface-sunken text-ink-muted',
    segmentClassName: 'bg-line-strong',
  },
};

export const DISCREPANCY_META = {
  label: 'Discrepancy', icon: 'discrepancy' as const,
  description: 'Figures from different sources or entries do not agree.',
  badgeClassName: 'border-danger bg-danger-50 text-danger-text',
};

/** Backend must confirm these strings. Identity map until then. */
const API_STATUS: Record<string, ResultStatus> = Object.fromEntries(RESULT_STATUSES.map((s) => [s, s]));
export const parseResultStatus = (raw: string): ResultStatus | null => API_STATUS[raw] ?? null;

/** Normalises API data for the badge: drops a discrepancy flag on tiers that cannot carry one. */
export function badgePropsFor(status: ResultStatus, hasDiscrepancy: boolean) {
  const eligible = status === 'reported' || status === 'pending_verification' || status === 'verified';
  if (hasDiscrepancy && !eligible && process.env.NODE_ENV !== 'production')
    console.warn(`[trust-ladder] discrepancy flag ignored on "${status}"`);
  return eligible ? { status, hasDiscrepancy } as const : { status } as const;
}
```

#### 3.3 `components/domain/StatusIcon.tsx`

Server component, 16×16, `fill="none"`, `stroke="currentColor"`, `strokeWidth={1.5}`, `strokeLinecap="round"`, `strokeLinejoin="round"`, always `aria-hidden="true"` and `focusable="false"`.

| name        | SVG children                                                                                              |
| ----------- | --------------------------------------------------------------------------------------------------------- |
| reported    | `<circle cx="8" cy="8" r="6" strokeDasharray="2.5 2.5"/>`                                                 |
| pending     | `<circle cx="8" cy="8" r="6"/><path d="M8 4.5V8l2.5 1.5"/>`                                               |
| verified    | `<path d="M3.5 8.5l3 3 6-6.5"/>` (stroke 2)                                                               |
| official    | `<path d="M8 1.75l5 1.75v4c0 3-2.1 5.2-5 6.5-2.9-1.3-5-3.5-5-6.5v-4z"/><path d="M5.75 8l1.6 1.6 3-3.2"/>` |
| rejected    | `<circle cx="8" cy="8" r="6"/><path d="M5.75 5.75l4.5 4.5M10.25 5.75l-4.5 4.5"/>`                         |
| discrepancy | `<path d="M4 14V2.5M4 3h7.5L10 6l1.5 3H4"/>`                                                              |

#### 3.4 `components/domain/StatusBadge.tsx`

tsx

```tsx
import { cn } from '@/lib/cn';
import { STATUS_META, DISCREPANCY_META, type DiscrepancyEligible } from '@/lib/domain/status';
import { StatusIcon } from './StatusIcon';

type Common = { size?: 'sm' | 'md'; className?: string };
export type StatusBadgeProps =
  | (Common & { status: DiscrepancyEligible; hasDiscrepancy?: boolean })
  | (Common & { status: 'official' | 'rejected'; hasDiscrepancy?: never });

const SIZE = { sm: 'h-5 px-1.5 text-xs gap-1', md: 'h-6 px-2 text-meta gap-1.5' } as const;
const CHIP = 'inline-flex shrink-0 items-center rounded-sm border font-medium whitespace-nowrap';

export function StatusBadge(props: StatusBadgeProps) {
  const { status, size = 'md', className } = props;
  const meta = STATUS_META[status];
  const flagged = 'hasDiscrepancy' in props && props.hasDiscrepancy === true;
  return (
    <span className={cn('inline-flex flex-wrap items-center gap-1', className)} data-status={status}>
      <span className={cn(CHIP, SIZE[size], meta.badgeClassName)}>
        <StatusIcon name={meta.icon} className="size-3.5" />
        {meta.label}
      </span>
      {flagged && (
        <span className={cn(CHIP, SIZE[size], DISCREPANCY_META.badgeClassName)}>
          <StatusIcon name="discrepancy" className="size-3.5" />
          {DISCREPANCY_META.label}
        </span>
      )}
    </span>
  );
}
```

Responsibilities: render only; no data access; server-safe; text is the accessible name, so no `aria-label` is needed.

#### 3.5 `components/domain/TierBreakdown.tsx`

ts

```ts
export interface TierBreakdownProps {
  counts: TierCounts;                  // null = unknown → "—", never 0
  denominator: number | null;          // units in scope; null = unknown
  unitLabel: string;                   // "polling units"
  scopeLabel?: string;                 // "Lagos State · Presidential"
  headingLevel?: 2 | 3 | 4;            // default 3
  selectedTier?: Tier | 'all';
  hrefForTier?: (tier: Tier | 'all') => string;   // links, not callbacks: works in Server Components
}
```

Behaviour (exact):

1. `withResult` is the sum of the four tier counts, computed **only if all four are non-null**. Otherwise it is `null`.
2. Summary line: `"{withResult} of {denominator} {unitLabel} have a result at any tier."` (via `formatCount`). If either number is unknown, it reads `"Totals are not available."`.
3. If `withResult > denominator`, render an inline `ErrorState` (compact) reading “Counts are inconsistent and cannot be shown,” and **suppress the bar and shares**. Log it in development.
4. The bar is a flex row (`h-2 gap-px rounded-sm`, `aria-hidden`). Each tier with `count > 0` is a `<span style={{ flexGrow: count }} className={segmentClassName}>` with a `min-w-0.5`. A trailing “no result yet” segment (`bg-surface-sunken`) is present only when `denominator - withResult` is known and positive.
5. The adjacent `<table>` is the accessible equivalent, with a `<caption className="sr-only">`. Columns are Tier (`StatusBadge`, wrapped in `Link` when `hrefForTier` is given, with `aria-current="true"` if selected), Count, and Share (`formatShare(count, denominator)`). A final row, “No result yet”, is shown only if computable.
6. `rejected` appears below the table as “Rejected submissions (excluded from the counts above): N”. It is omitted if `undefined`.
7. Shares are floored. Totals are never summed across tiers except in the summary line, which is labelled “at any tier.”

#### 3.6 `components/domain/FreshnessIndicator.tsx` (client)

ts

```ts
export interface FreshnessIndicatorProps {
  updatedAt: string | null;
  staleAfterSeconds: number;                               // from STALE_AFTER_SECONDS[surface]
  connection?: 'none' | 'live' | 'reconnecting' | 'paused' | 'not_connected';
  className?: string;
}
```

- Initial render (server and hydration) has no clock: `"Last updated 2 Nov 2026, 14:05 WAT"` inside `<time dateTime>`. It makes **no freshness claim**.
- After mount, `now` is set and refreshed every 30s. Text becomes `"Last updated 2 Nov 2026, 14:05 WAT (3 min ago)"`.
- If age exceeds the threshold, it shows a warn-tinted clock icon and `"Stale · last updated … (23 min ago)"`.
- If `updatedAt` is null: `"Update time not available"` in the same stale style.
- Connection is a separate fact appended as `" · Live updates connected"` / `"Reconnecting…"` / `"Paused"` / `"Live updates not connected"`. Never display “Live” unless `connection === 'live'`.
- Not an ARIA live region; it is quiet metadata.

#### 3.7 Other trust-ladder components

ts

```ts
// SourceAttribution.tsx (server)
export interface SourceAttributionProps {
  audience: 'public' | 'ops';
  source: SourceRef;                        // public: for kind 'agent' | 'observer', NEVER render source.name
  submittedAt: string | null;
  verifiedAt?: string | null;
  evidenceCount?: number;
  evidenceHref?: string;                    // caller passes only when policy permits (verified/official)
  layout?: 'inline' | 'stacked';
}
// Output e.g. "Source: Field agent · Submitted 2 Nov 2026, 14:05 WAT · Verified 2 Nov 2026, 15:12 WAT · 2 evidence images"
// Kind labels: agent → "Field agent"; observer → "Independent observer";
// bi_verified → "Ballot Insight verification"; electoral_commission → "Electoral commission" + source.name (+ ref).

// CoverageMeter.tsx (server)
export interface CoverageMeterProps {
  reporting: number | null; total: number | null; unitLabel: string; label?: string;
}
// Text first: "1,204 of 176,846 polling units (0.6%)". Unknown → "Coverage not available".
// total === 0 → "No polling units in scope". Bar is aria-hidden, fill bg-navy-600 (NOT green).

// GeoBreadcrumb.tsx (server)
export interface GeoBreadcrumbProps { items: Array<{ label: string; href?: string }>; }
// <nav aria-label="Location"><ol>…; last item aria-current="page"; wraps on small screens (no truncation).

// StatusFilter.tsx (server): link-based segmented control for tier views
export interface StatusFilterProps {
  options: Array<{ value: Tier | 'all'; label: string; href: string }>;
  selected: Tier | 'all';
}
// <nav aria-label="Result status view"> of links, aria-current="true" on selected. Min height 44px (public).

// StatusLegend.tsx (server)
export interface StatusLegendProps { includeRejected?: boolean; includeDiscrepancy?: boolean; }
// <dl> built from STATUS_META: badge + description. Single source of truth for "how to read badges".
```

---

### 4. Shared UI primitives (`components/ui/`)

All are server-compatible unless marked `client`. React 19: `ref` is a normal prop (`ComponentPropsWithRef`), so do not use `forwardRef`. Surface density comes from CSS variables, so components never branch on surface.

ts

```ts
// Button.tsx + buttonVariants.ts
type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'destructive';
export interface ButtonProps extends React.ComponentPropsWithRef<'button'> {
  variant?: ButtonVariant;        // default 'primary'
  size?: 'default' | 'sm';        // 'sm' = h-7 (ops dense toolbars only)
  loading?: boolean;              // sets aria-busy + aria-disabled, ignores clicks, KEEPS focus (never `disabled`)
  fullWidth?: boolean;
}
export function buttonVariants(o: { variant?: ButtonVariant; size?: 'default' | 'sm'; fullWidth?: boolean }): string;
// LinkButton.tsx: <Link> using buttonVariants; same variant props + Next <Link> props.
// Colours: primary bg-navy-900 text-white hover:bg-navy-800 · secondary border-line-strong bg-surface hover:bg-surface-sunken ·
//          ghost text-navy-900 hover:bg-navy-50 · destructive bg-danger text-white hover:bg-danger-700. Height h-(--control-h).

// IconButton.tsx: Button for icon-only. `label: string` is REQUIRED (→ aria-label); min 24px ops / 44px public / 48px agent.

// TextField.tsx (uses useId; RSC-safe)
export interface TextFieldProps extends Omit<React.ComponentPropsWithRef<'input'>, 'id'> {
  label: string; hint?: string; error?: string; hideLabel?: boolean;   // hideLabel → sr-only, never omitted
}
// Wires label[for], aria-describedby (hint then error), aria-invalid, role="alert" on error text.

// SelectField.tsx: native <select>, same label/hint/error contract. Native for mobile and a11y; Combobox deferred to Phase 2.

// Banner.tsx
export interface BannerProps {
  tone: 'info' | 'warning' | 'danger';
  title?: string; children: React.ReactNode;
  role?: 'status' | 'alert' | 'none';     // default 'none' (static). Use 'alert' only for failures that just occurred.
}
// Always icon + text; warning uses warn-50 bg / warn border / warn-text.

// Skeleton.tsx
export interface SkeletonProps { shape?: 'text' | 'row' | 'block'; lines?: number; className?: string; }
// aria-hidden; bg-surface-sunken; animate-pulse (neutralised by reduced-motion base rule).

// Table.tsx (styling shell; real <table> semantics. No TanStack in Phase 1)
export function TableWrap(p: { children: React.ReactNode; label: string; stickyFirstCol?: boolean }): JSX.Element;
// <div role="region" aria-label={label} tabIndex={0} className="overflow-x-auto"> so scroll is keyboard reachable.
export const Table, THead, TBody, Tr, Th, Td; // Th: scope + optional aria-sort via `sort?: 'ascending'|'descending'|'none'`
// Row height h-(--row-h); numeric cells: `numeric` prop → text-right tabular-nums.

// Drawer.tsx (client): native <dialog>
export interface DrawerProps {
  open: boolean; onClose: () => void; label: string; side?: 'left' | 'right'; children: React.ReactNode;
}
// showModal()/close() in an effect; Esc and backdrop click close; returns focus to the opener (store document.activeElement);
// `inert` is provided by modal dialog. Close button first in DOM order.

// Panel.tsx (ops): bordered section, no shadow, no radius > md
export interface PanelProps { title?: string; actions?: React.ReactNode; headingLevel?: 2 | 3; children: React.ReactNode; }

// PageHeader.tsx
export interface PageHeaderProps { title: string; description?: string; actions?: React.ReactNode; eyebrow?: React.ReactNode; }
// Renders the page's single <h1> using text-title.

// Containers (public): PageContainer (max-w-6xl px-4 sm:px-6 lg:px-8) · Band (full-width bg-surface border-y border-line, wraps PageContainer) · ProseColumn (max-w-[68ch]).
```

---

### 5. Layout specifications

Each surface layout (a) sets `data-surface` on its wrapper `div` (not `<html>`), (b) renders exactly one `<main id="main-content" tabIndex={-1} className="outline-none">`, and (c) renders the skip link as the first focusable element. Add this to the root layout, or to each surface layout if the root is untouchable:

tsx

```tsx
<a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-navy-900 focus:px-4 focus:py-2 focus:text-white">Skip to main content</a>
```

#### 5.0 Root layout (`app/layout.tsx`, MERGE)

tsx

```tsx
import type { Metadata } from 'next';
import { Inter } from 'next/font/google';
import './globals.css';

const inter = Inter({ subsets: ['latin', 'latin-ext'], variable: '--font-inter', display: 'swap' }); // latin-ext: Yoruba diacritics

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL ?? 'http://localhost:3000'),
  title: { default: 'Ballot Insight', template: '%s · Ballot Insight' },
  description: 'Independent election monitoring and results verification for Nigeria.',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en-NG" className={`${inter.variable} scroll-pt-24`}>
      <body className="min-h-dvh bg-canvas font-sans text-ink antialiased">{children}</body>
    </html>
  );
}
```

#### 5.1 Public layout (`app/(public)/layout.tsx`)

```
┌ SiteHeader (sticky top-0 z-30, bg-surface, border-b border-line, h-14 md:h-16) ──────┐
│ Wordmark "Ballot Insight" (text, navy-900, font-semibold; no logo asset assumed)     │
│ md+: inline <nav aria-label="Primary"> · <md: "Menu" button → Drawer(side=right)      │
├ <main id="main-content"> flex-1 ──────────────────────────────────────────────────────┤
├ SiteFooter: Band · independence statement · links · "Contact"/"Data licence" omitted   │
│ until the owner supplies them (do NOT invent an address)                              │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

- `SiteHeader` is a server component and composes `SiteNav` (client, using `usePathname` for `aria-current="page"`) and `SiteMobileMenu` (client, `Drawer`; closes on pathname change).
- Content width is `max-w-6xl`. Editorial pages use `ProseColumn`.
- Page rhythm: white `Band`s on the `canvas` page, separated by hairlines. There is no default card grid.
- Touch targets are 44px. Nav links have a 44px hit area on mobile.
- Metadata: indexable (default).

#### 5.2 Operations layout (`app/(ops)/ops/layout.tsx`)

tsx

```tsx
export const metadata = { title: { template: '%s · Operations · Ballot Insight', default: 'Operations' }, robots: { index: false, follow: false } };

export default async function OpsLayout({ children }: { children: React.ReactNode }) {
  await connection();                              // next/server: read env per request (verify against cacheComponents)
  if (!privateSurfacesEnabled()) notFound();       // STOPGAP. Not authorisation. Remove when auth lands.
  return (
    <div data-surface="ops" className="min-h-dvh lg:grid lg:grid-cols-[var(--rail-w)_minmax(0,1fr)]">
      <OpsRail className="hidden lg:flex" />                       {/* sticky top-0 h-dvh, bg-navy-900, .on-dark */}
      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-20 bg-surface">          {/* TopBar + StatusStrip stick together */}
          <OpsTopBar />                                            {/* h-12, border-b border-line */}
          <SystemStatusStrip connection="not_connected" lastEventAt={null} />   {/* h-7 */}
        </header>
        <main id="main-content" tabIndex={-1} className="min-w-0 flex-1 p-4 outline-none">{children}</main>
      </div>
    </div>
  );
}
```

- **`OpsRail`** is 220px, navy, text-only (icons and collapse are deferred). Groups, separated by a `border-navy-700` hairline:&#x20;
  - Monitor: Overview `/ops`, Results, Verification, Discrepancies, Incidents, Reports.
  - Field: Agents, Coverage, Assignments.
  - System: Audit, Admin.
  - Wordmark at top. Link text is `text-white/90`; active item gets `bg-navy-800`, a 2px white left border, and `aria-current="page"`.
  - Nav config lives in `components/ops/nav.ts`: `OPS_NAV: Array<{group; key; label; href}>`.
  - `counts?: Partial<Record<OpsNavKey, number | null>>`. The count pill renders **only for a non-null number**. A queue count of unknown is hidden, never “0”.
- **`OpsTopBar`** props: `electionSwitcher?: ReactNode`, `scopeLabel?: string`, `userMenu?: ReactNode`. In Phase 1 all are absent (no controls that do nothing). It contains `OpsMobileNav` (client; a “Menu” button that opens `Drawer` with the same `OpsRail` content) below `lg`.
- **`SystemStatusStrip`**:

ts

```ts
  interface SystemStatusStripProps {
    connection: 'live' | 'reconnecting' | 'paused' | 'not_connected';
    lastEventAt: string | null;
    oldestQueueItemAt?: string | null;
  }
```

- Phase 1 always renders `not_connected`: “Live updates not connected”.
- Each state has its own icon: filled circle for live (leaf), rotating arrows for reconnecting (amber), pause bars for paused, slashed circle for not connected.
- The text label sits in an element with `role="status"`, so changes are announced politely.
- Right side: “Last event {time}” or “—”, and “Oldest unreviewed {age}” if provided.
- **Breakpoints:** ≥1024 is rail plus workspace. 768–1023 uses the drawer, and tables scroll horizontally in `TableWrap`. <768 is supported only for Overview and Incidents later, and Phase 1 just ensures no horizontal page scroll.
- **Content primitives:** `PageHeader` (h1, `text-title`), `Panel` (1px border, no shadow).

#### 5.3 Agent layout (`app/(agent)/agent/layout.tsx`)

tsx

```tsx
export const metadata = { title: { template: '%s · Agent · Ballot Insight', default: 'Field agent' }, robots: { index: false, follow: false } };
export const viewport = { width: 'device-width', initialScale: 1, viewportFit: 'cover', themeColor: '#14243A' } as const; // zoom NOT disabled

export default async function AgentLayout({ children }: { children: React.ReactNode }) {
  await connection();
  if (!privateSurfacesEnabled()) notFound();
  return (
    <div data-surface="agent" className="mx-auto flex min-h-dvh w-full max-w-md flex-col bg-surface">
      <AgentTopBar />      {/* sticky top-0, h-14, pt-[env(safe-area-inset-top)], border-b */}
      <main id="main-content" tabIndex={-1} className="flex flex-1 flex-col px-4 py-4 outline-none">{children}</main>
    </div>
  );
}
```

- `AgentTopBar` props: `title?: string` (the polling unit name, absent in Phase 1) and a `SyncPill`.
- **`SyncPill`** (client) is **presentational with online/offline detection only** (`useSyncExternalStore` on `online`/`offline` events). It shows `Online` (leaf dot) or `Offline` (slashed icon + “Offline”), in a `role="status"` element. The prop type reserves future states:

ts

```ts
  type SyncState = 'online' | 'offline' | 'syncing' | 'failed';
  interface SyncPillProps { state?: SyncState; pendingCount?: number }  // when `state` is omitted, derives online/offline
```

Do not build an outbox or sync logic.

- **`AgentActionBar`** is a page-level component and is not rendered by the layout:

ts

```ts
  interface AgentActionBarProps { children: React.ReactNode }  // typically one primary Button, optionally one secondary
```

- Classes: `sticky bottom-0 mt-auto -mx-4 border-t border-line bg-surface px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]`.
- Buttons are `fullWidth` at 52px height. One primary action per screen.
- Single column, `max-w-md`, centred on larger screens. Min touch target 48px. Inputs are 16px minimum (via the type scale).

---

### 6. Route tree (Phase 1)

URLs are unchanged by route groups. Check for collisions in the inventory.

```
src/app/
  layout.tsx                         MERGE
  globals.css                        MERGE
  global-error.tsx                   CREATE  ('use client'; renders own <html>/<body>; plain-language failure; reset button)
  not-found.tsx                      CREATE  (generic 404)
  (public)/
    layout.tsx
    error.tsx  loading.tsx  not-found.tsx
    page.tsx                                   /
    elections/page.tsx                         /elections
    elections/[electionSlug]/page.tsx          /elections/:slug
    elections/[electionSlug]/results/page.tsx  /elections/:slug/results
    polling-units/page.tsx                     /polling-units
    polling-units/[puCode]/page.tsx            /polling-units/:code
    methodology/page.tsx   sources/page.tsx   corrections/page.tsx   about/page.tsx
  (ops)/ops/
    layout.tsx  error.tsx  loading.tsx
    page.tsx results/page.tsx verification/page.tsx discrepancies/page.tsx incidents/page.tsx
    reports/page.tsx agents/page.tsx coverage/page.tsx assignments/page.tsx audit/page.tsx admin/page.tsx
  (agent)/agent/
    layout.tsx  error.tsx  loading.tsx
    page.tsx
  (dev)/dev/components/page.tsx      dev-only gallery. notFound() in production.
```

NOT created in Phase 1: `(auth)/*`, `proxy.ts`, `results/[...geo]`, coverage and contest routes, ops detail routes, agent step routes, and `api/*` route handlers.

All `params` and `searchParams` are Promises in Next 16:

tsx

```tsx
export default async function Page({ params }: { params: Promise<{ electionSlug: string }> }) {
  const { electionSlug } = await params; ...
}
// searchParams: Promise<{ q?: string | string[] }>. Normalise arrays to the first value.
```

Each page exports `metadata` (static) or `generateMetadata` (async, awaiting `params`) with a unique `<title>`, and renders exactly one `<h1>`.

#### Phase 1 page bodies

| Route                                    | Body in Phase 1                                                                                                                                                                                                                                                                                                                                      |
| ---------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/`                                      | `PageHeader` with a one-sentence description of Ballot Insight. A GET search form (`TextField` `q` + `Button`) targeting `/polling-units`. “Current election” band: `ResourceView` over `getElections()` (unavailable state; if the API later returns data it renders an election with `TierBreakdown`). “How to read results” band: `StatusLegend`. |
| `/elections`                             | `ResourceView(getElections)`. Empty: “No elections are listed yet.” Table via `Table` once data exists.                                                                                                                                                                                                                                              |
| `/elections/[slug]`                      | `GeoBreadcrumb`, `PageHeader`, `ResourceView` placeholder for contests/coverage.                                                                                                                                                                                                                                                                     |
| `/elections/[slug]/results`              | `GeoBreadcrumb`, `StatusFilter` (options built from `?tier=` search param), `ResourceView(getElectionResults)` → `TierBreakdown` + `FreshnessIndicator`. Results table is Phase 2.                                                                                                                                                                   |
| `/polling-units`                         | Search form. With no `q`: prompt state. With `q`: `ResourceView(searchPollingUnits)`. The result list renders `StatusBadge` for `highestTier`, or the text “No result yet” when it is `null`.                                                                                                                                                        |
| `/polling-units/[puCode]`                | `GeoBreadcrumb`, `PageHeader`, `ResourceView(getPollingUnit)`.                                                                                                                                                                                                                                                                                       |
| `/sources`                               | **Real content:** `StatusLegend` (includes rejected and discrepancy), plus an “In preparation” notice for the sources list.                                                                                                                                                                                                                          |
| `/methodology`, `/corrections`, `/about` | `EditorialPending` notice: “This page is being prepared.” No invented policy text.                                                                                                                                                                                                                                                                   |
| `/ops/*` (11 routes)                     | `PageHeader` + `NotImplementedState` (“{Section} is not connected yet”). `Overview` shows the headline-strip structure with every value `—`.                                                                                                                                                                                                         |
| `/agent`                                 | `PageHeader` “Your assignments” + `NotImplementedState`.                                                                                                                                                                                                                                                                                             |
| `/dev/components`                        | Gallery of every component in every state, with fixtures. See §9, step 8.                                                                                                                                                                                                                                                                            |

`ResourceView` (`components/ui/ResourceView.tsx`, server):

tsx

```tsx
interface ResourceViewProps<T> {
  result: ApiResult<T>;
  feature: string;                                  // "Election information"
  isEmpty?: (data: T) => boolean;
  empty: React.ReactNode;                           // an <EmptyState/>
  children: (data: T, meta: { fetchedAt: string }) => React.ReactNode;
}
// ok && isEmpty → empty · ok → children · error.kind === 'not_implemented'|'not_configured' → <NotImplementedState/> · otherwise → <ErrorState error=…/>
```

Key rule: **“empty” is rendered only when the API succeeded and confirmed zero.** Unknown is never rendered as empty or as 0.

Data sections stream behind `<Suspense fallback={<…Skeleton/>}>` so page shells render immediately. Route-level `loading.tsx` is a coarse fallback.

---

### 7. Loading, empty, error, and stale states

#### 7.1 Components