---
title: Failure Modes & Recovery
area: operations
type: spec
status: locked
tags: [area/operations, type/spec, status/locked]
up: "[[Operations-MOC]]"
related: ["[[operations-runbook]]", "[[session-state]]", "[[live-data-pipeline]]", "[[bin-structure-spec]]"]
---

# Failure Modes & Recovery

How the capture service behaves when things go wrong. The guiding rule: **never
corrupt an existing `.bin`; a clean restart is better than a process that no longer
captures.**

> **Implementation status:** The table describes current behavior. The distributed target,
> with its credential revisions, is in [[broker-session-authentication]].

| Failure | Detection | Response |
|---|---|---|
| **WS disconnect / stall** | no message or stale content beyond the configured threshold | the ticker reconnects; after 10 s without fresh data the socket is replaced in process, with the same token; after 60 s the process exits and Docker restarts it, once it has asked whether there is a different token ([[live-data-pipeline]]) |
| **Explicit Kite authentication rejection** | typed auth error from Kite's REST API or ticker | stop capture, flush the writers, drop today's saved token and ask the broker login service again; the same token means `AUTH_BLOCKED` until an administrator logs the account in again, while a different validated token resumes capture |
| **Broker login service unavailable** | timeout, network, malformed response | keep using a cached token that Kite has validated; if no usable token exists, fail closed and ask again at the next poll—never log in to Kite by itself |
| **Disk full / write error** | `write()`/`flush()` error | the capture task fails, the other writers flush, and the process exits so that Docker restarts it; the last good frame is already flushed |
| **Truncated frame** (crash mid-write) | reader: declared `len` overruns EOF | reader stops at the last **complete** frame and ignores the trailing partial (matches `algo_engine` reader behavior) |
| **Corrupt `.zst`** | zstd decode error | fall back to a raw `.bin` if present; otherwise flag the file; never delete raw until compression verified |
| **Unmatched ticks** | token not in map | increment an `unmatched` counter (surfaced on the monitor); ignore — not fatal |
| **Process restart mid-day** | startup finds today's session + files | reuse token + risk-free rate, **append** to today's files (header only if empty) ([[session-state]]) |
| **Clock skew** | — | timestamps are the seconds of the server's 1 Hz grid (`exchange_timestamp` is not stored); files keyed by IST trading date |

## Invariants

- Header is written **only** when a file is empty → restarts never duplicate it.
- Compression **verifies** the `.zst` before removing the raw `.bin`.
- Writers flush after each 1 Hz frame, so at most the in-flight frame is at risk.
- A slow file is **isolated** (per-file writer) and never stalls others; a failed one ends
  the capture task, as above.
- Credential retrieval is idempotent: observing the same token never counts as a refresh.

See [[operations-runbook]] for the recovery from `AUTH_BLOCKED`.
