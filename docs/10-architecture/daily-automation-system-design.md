# Daily automation system design

## State windows (IST)

| Window | Automatic action |
|---|---|
| Before 08:30 | Idle; zero broker traffic |
| 08:30–09:00 | Ask the broker login service for the token and validate it, at the configured cadence |
| 09:10–15:40 | Start/resume capture when the daily session is capture-ready; keep asking for a token while there is none |
| From 15:40 | Stop and await writers; idempotent EOD compression from 15:42 (`EOD_TAIL_SECONDS`) |

Weekends and configured holidays do not authenticate or capture, unless the operator entered
a special session on `/calendar`; that day follows its own times. A startup after close
may run EOD to repair raw files left by an interrupted prior process.

## Session readiness

The broker login service holds the Kite token. Asked again, it normally returns the same one
until the account is logged in anew. Daily session state records `risk_free_rate_as_of`
alongside the locally cached token. The risk-free rate is fetched once per trading day from
the calspread broker (env `RISK_FREE_RATE` is the fallback), so there is no freshness/expiry
rule or operator update step.

## Failure policy

The login service's network errors and malformed responses are redacted. If a previously
validated cached token still works, an outage of the service degrades the session source but
does not stop capture. If no usable token exists, the system waits for the service rather than
starting a downloader-owned password/TOTP flow.

An explicit Kite rejection enters `AUTH_BLOCKED`: the same token remains blocked regardless of
how often it is retrieved. Operator status instructs an administrator to log in again through
the broker login service; a different token must validate before capture resumes. A feed failure
never discards a working token. Capture and EOD are serialized; an EOD failure retains the raw
file. See [[broker-session-authentication]].
