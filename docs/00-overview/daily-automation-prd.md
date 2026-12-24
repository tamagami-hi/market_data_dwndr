# Daily downloader automation PRD

> **Historical (July 2026).** Built. Since then the token comes from the broker login service
> ([[broker-session-authentication]]) and capture runs 09:10–15:40.

## Outcome

Run the downloader unattended on the home VPS while preserving the selected daily
risk-free-rate source and provenance. The shared calspread.online session is the primary
and sole broker-login source. Administrators authenticate through Calspread; this downloader
only retrieves and validates the token Calspread already holds.

## Required behaviour

- Preserve all market prices as exact integer paise in BIN files. Greeks remain derived
  data and are not persisted.
- Never contact the Calspread session endpoint before 08:30 IST.
- Poll the Calspread session endpoint from 08:30 inclusive until 09:00 exclusive on trading
  days, stopping
  after a validated token is saved.
- Treat retrieval as idempotent: the same token is reused across backend, container, WS, and
  REST restarts and is not reported as refreshed.
- On a late Monday–Friday market-day start, validate the newest persisted token first;
  if it fails, continue session synchronization during market hours until capture can start.
- Start capture at 09:00 when token and risk-free rate are capture-ready; stop and flush at
  15:30, then run verified EOD compression.
- Fetch the risk-free rate once per trading day from the calspread broker (env
  `RISK_FREE_RATE` is the fallback); no freshness/expiry rule.
- Recover stale/disconnected feeds with the same token and no Calspread call. On explicit Kite
  rejection, require administrator relogin in Calspread and resume only after a different
  token validates.
- Transport and display the already-persisted five-level stock order book.
- Ship the deployable stack under `release_manager/DATA_DOWNLOADER` without Nginx.

## Acceptance

Automation exposes a redacted status and next action, survives restarts idempotently,
never logs broker secrets/tokens, never starts capture with a stale required risk-free rate, and
never compresses before capture writers have stopped.

The target downloader stores no Kite API secret, password, TOTP, or request-token exchange
path. Current local-login paths are legacy implementation drift. See
[[broker-session-authentication]].
