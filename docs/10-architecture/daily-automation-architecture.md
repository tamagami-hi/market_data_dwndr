# Daily automation architecture

`DailyAutomationService` is a single FastAPI-lifespan background task. A pure decision
function maps the current IST time plus persisted state to one action; side effects stay
in injected broker, session, capture, and EOD adapters.

```text
TradingCalendar
      │
      ▼
DailyAutomationService ── token request to the login service ── validated token
      │                         │
      ├── CaptureController ◀── capture-ready token + risk-free rate
      │
      └── stop/flush ── EOD compressor ── verified HDD archive
```

`TradingCalendar` applies timezone, open/close bounds, weekends, the env-driven
`MARKET_HOLIDAYS` set, and the holidays and special sessions the operator entered on
`/calendar` before any broker, capture, or EOD action is emitted.

The broker login service logs the Kite account in each morning and holds its token
([[broker-session-authentication]]). The bounded `httpx` client (`app/token_service/`) only
asks for that token; it does not log in, exchange a request token, or rotate credentials.
Asked again, the service normally returns the same token. Calspread supplies only the daily
risk-free rate. No shell subprocess receives a secret.

One process owns automation. `CaptureController` locking serializes scheduler and release-
maintenance lifecycle changes; the browser has no manual Start/Stop control. A stalled feed
first gets a new socket with the same cached token; the login service is asked again only just
before a restart. A Kite authentication failure stops capture, waits for writer cleanup, sets
the rejected session aside and returns to polling. A token from the login service that Kite
refuses is reported as `AUTH_BLOCKED` until one validates; that needs a new login in the
service. Non-auth capture failures remain sticky so disk/writer faults cannot be mistaken for
token expiry. EOD work runs outside the event loop and remains safe to repeat after a restart.

Password login by this server is off by default (`KITE_PASSWORD_LOGIN_ENABLED`); `md-login`
and the browser route remain for recovery. See [[broker-session-authentication]].
