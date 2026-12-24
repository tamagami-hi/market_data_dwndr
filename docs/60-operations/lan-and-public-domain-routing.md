# LAN & public domain routing

How to make TickVault reachable by name — first on a private LAN/tailnet, later on the
public internet — and the codebase changes that supports it. This captures the design
discussion and the decisions taken.

## The decisive fact: the browser talks to the backend (Case B)

The frontend is a Next.js app. Its backend origin comes from `NEXT_PUBLIC_BACKEND_URL`,
which Next **inlines into the browser JavaScript at build time** (see `frontend/Dockerfile`
— it is a build `ARG`, not a runtime env). Two things confirm the browser (not the
frontend server) calls the backend directly:

- `frontend/lib/api.ts` is a `"use client"` module; every REST call
  (`fetch(`${getBackendUrl()}${path}`)`) runs in the browser.
- `frontend/lib/wsTopicConnection.ts` opens `new WebSocket(`${getBackendWsUrl()}/ws/…`)`
  — a WebSocket can only be created client-side — and there is **no** proxy in
  `next.config.ts`.

All backend consumers (`login`, `monitor`, `stocks`, `option-chain` pages, `SessionBadge`,
`ConnectionDot`, `NavBar`) are `"use client"`. There are **no server-side backend fetches**.

Consequence: no DNS/proxy trick alone can route the app, because a hostname change does not
touch a URL already compiled into the JS the phone downloads.

## Chosen architecture: single host, same-origin, path-based routing

Expose **one** hostname; the reverse proxy splits by path:

```
tickvault.<domain>/           → frontend:3789   (pages, /_next static, /login, /monitor…)
tickvault.<domain>/api/*      → backend:9000
tickvault.<domain>/ws/*       → backend:9000    (WebSocket upgrade enabled)
```

The browser only ever knows the one origin; nginx on the host forwards `/api` and `/ws` to the
backend **over the host's loopback** (`127.0.0.1:9000`, see [[nginx-vhost-guide]]). The backend
needs **no public and no LAN endpoint of its own** on either network — both containers publish
to loopback only, and the reverse proxy is the only exposed surface.

This is superior to a two-hostname (`api.tickvault.*`) scheme because it keeps the backend
private and, combined with the code change below, makes the frontend image
**domain- and scheme-agnostic** (no rebuild when the hostname or http/https changes).

### Why not Next.js rewrites
Next `rewrites()` cannot proxy WebSocket upgrades, and `/ws/*` is required. The reverse
proxy does the path split instead, so `next.config.ts` stays unchanged.

## Codebase changes for same-origin support — IMPLEMENTED

1. ✅ `frontend/lib/config.ts` — when `NEXT_PUBLIC_BACKEND_URL` is empty/unset:
   - `getBackendUrl()` returns `""` so `apiFetch` issues **same-origin relative** requests
     (`fetch("/api/…")`).
   - `getBackendWsUrl()` derives from the page: `(https→wss, else ws)://window.location.host`
     (guarded with `typeof window !== "undefined"`; only called client-side).
   - The absolute-URL path still works when the env var **is** set (dev/tunnel).
2. ✅ `frontend/Dockerfile` — the hard `RUN test -n "${NEXT_PUBLIC_BACKEND_URL}"` guard is
   removed, so an empty value (same-origin mode) builds.
3. ✅ Build pipeline unblocked for an empty value:
   - `compose.yaml` frontend build arg `${NEXT_PUBLIC_BACKEND_URL:?…}` → `${NEXT_PUBLIC_BACKEND_URL-}`.
   - `release_manager/lib/ops_export.sh` builds with an empty `NEXT_PUBLIC_BACKEND_URL`
     unless `--backend-url` is given.
4. Backend runtime `.env` — `FRONTEND_URL` **must include the browser origin**. This is the
   allow-list for both CORS and the WebSocket `Origin` check in `app/ws/routes.py`. It is
   comma-separated, so both can coexist, e.g.
   `FRONTEND_URL=http://localhost:3789,http://tickvault.beonedge.internal`.
   Runtime only — edit `.env`, restart backend; no rebuild.
5. ✅ Docs/templates updated (`frontend/.env.local.example`, `frontend/README.md`).

**Build vs runtime env:** the *build-time* `NEXT_PUBLIC_BACKEND_URL` of a release comes from
the export, which leaves it empty (same-origin), not from `frontend/.env.local`; keep that file
absolute for local `next dev` (which has no proxy). The deployed
stack's `.env` (`/srv/dev_stack/DATA_DOWNLOADER/.env`) is *runtime* only (`FRONTEND_URL`,
ports, secrets).

**Rebuild reality:** one rebuild to ship the same-origin image; after that it's domain-
agnostic and future domain/scheme changes need **zero** rebuilds.

### Path-collision caveat
Both the frontend and backend serve `/monitor`. Route **only** `/api` and `/ws` to the
backend — never `/monitor` (it would shadow the frontend page). `/api` does not collide
(there is no `frontend/app/api` route).

## Phase 1 — private LAN / tailnet (`.internal`)

- **Name:** `tickvault.beonedge.internal`. `.internal` is ICANN's reserved private-use TLD
  (2024) and is cleaner than `.local` (no mDNS/Bonjour ambiguity).
- **Hard limit:** `.internal` never resolves on the public internet and public CAs
  (Let's Encrypt) will **not** issue certs for it. For TLS you need a **private CA**
  (`mkcert` / `step-ca` / NPM self-signed) that your devices trust, or run plain `http://`
  internally.
- **DNS:** an internal resolver (e.g. AdGuard Home) rewrites `*.beonedge.internal` →
  the host IP; the reverse proxy (e.g. Nginx Proxy Manager) does the path routing above.
  AdGuard/`.internal` are only needed for this private phase.
- Tailscale here is only the **admin/SSH path** to the VPS, not how end-user devices reach
  the app.

## Phase 2 — public internet via static IP (~within 45 days)

Thanks to same-origin, most of this is ops, not code:

1. **Real public domain** (e.g. `tickvault.beonedge.com`); public DNS `A` record → static
   IP. Drop `.internal`/AdGuard — public DNS handles resolution. Do **not** expose a DNS
   resolver publicly.
2. **TLS/HTTPS** on the proxy (Let's Encrypt), 443, 80→443 redirect, HSTS. `wss://` is
   auto-derived by `config.ts` — **no rebuild**.
3. **`FRONTEND_URL` = the `https://` origin** (runtime).
4. **Keep the app private; expose only the proxy.** Leave `HOST_BIND_ADDRESS=127.0.0.1`
   and let the proxy on the host reach ports 9000 and 3789 there. Never publish 9000/3789 to
   `0.0.0.0` on a public IP.
5. **Firewall:** allow 443 (+80 redirect) and locked-down SSH (ideally Tailscale-only);
   block everything else.

Optionally use **split-horizon DNS**: one public FQDN, resolved to the static IP on the
internet and to the internal IP on the LAN.

### The mandatory gap before public exposure: authentication

The app is unauthenticated **by design** — `app/ws/routes.py`: *"private VPS access control
is handled by the host network rather than a second application authentication layer."*
That assumption breaks on the public internet.

- The WS `Origin` check is **CSRF mitigation, not authentication** — the `Origin` header is
  only honoured by browsers; a script/`curl`/`websocat` can send any value and pass straight
  through.
- Exposed today with no real auth: `GET /api/auth/status` (operational disclosure),
  `/api/capture/status`, `/api/capture/history`, stock depth, `/api/stats*`, `/api/status`,
  `GET /api/calendar`, `/health`, `/monitor`, and all `/ws/*` market data.
- The login state machine (`/api/auth/login*`), changes to the calendar and the release lease
  need `X-Release-Maintenance-Token`, and stay closed while `RELEASE_MAINTENANCE_TOKEN` is unset.
- The login state machine is **not** unlimited-guess, contrary to an earlier note here.
  `LoginCoordinator` (`app/kite/login_flow.py`) permits **one** concurrent attempt, applies
  a `LOGIN_START_COOLDOWN_MS` (5 s) cooldown between starts, expires attempts after
  `LOGIN_ATTEMPT_TTL_MS` (3 min), and **consumes the attempt on a wrong TOTP** — so a
  6-digit code gets one guess per attempt, i.e. ≤1 guess / 5 s. No response returns the
  access token. The server submits its stored `KITE_PASSWORD` to Zerodha only with
  `KITE_PASSWORD_LOGIN_ENABLED=true`, and then at most three times an hour.

Options, cheapest → most robust:
- **Proxy gate:** NPM Access List (HTTP Basic Auth and/or IP allow-list) on the host.
- **App-level auth:** cookie/session login gating `/api` + `/ws` (needs `Secure`+`SameSite`
  over HTTPS) with a frontend login screen.
- **Identity proxy:** Cloudflare Access / Authelia / oauth2-proxy in front of everything.

Decide this **before** the public cutover.

### Hardening for public
Rate-limiting / fail2ban (especially while legacy login routes remain), TOTP lockout,
security headers,
request-size limits, logging/alerting.

## Kite static IP — NOT this project's concern

Per Zerodha (Oct 2025) the SEBI static-IP mandate (effective **1 Apr 2026**) applies **only
to order-placement endpoints**. Market-data/WebSocket streaming, quotes, instruments,
and token validation are unaffected. The token comes from the **broker login service**, which
knows this server by a Cloudflare service token and a one-time code, not by its IP.

The broker login service is the sole Kite login/session authority. The downloader's own
login/TOTP routes are legacy; do not expose them as a second
broker-login surface. See [[broker-session-authentication]].

Therefore:
- **TickVault (this project) does not need a static IP.** It only downloads market data and
  serves it. The `KITE_STATIC_IP` / `KITE_HTTP_PROXY` settings and their egress-binding
  code have been **removed** from this project.
- The static-IP requirement belongs to **`algo_engine`** — the separate, upcoming
  Rust order-placement service, whose *outbound* egress IP must be whitelisted with Kite.

### Data boundary to `algo_engine`
TickVault streams market data to `algo_engine` over **ZMQ**. As both run on the same
machine, keep that link **internal only** (an `ipc://` socket, or `tcp://` bound to the
Docker network / loopback) — it carries no auth and must never be published to the LAN or
the public internet. `algo_engine` therefore gets its market data from TickVault (not a
second Kite WebSocket) and needs Kite only for orders — exactly what the static IP covers.

## Summary

- The app is **Case B** (browser ↔ backend), so name-based routing needs the same-origin
  code change, not just DNS/proxy.
- One host, path-routed; backend stays private on the host's loopback on both LAN and public.
- `.internal` for the private phase (private-CA TLS); a real domain + LE TLS + auth for the
  public phase.
- Static IP is `algo_engine`'s concern; it has been removed from TickVault.
