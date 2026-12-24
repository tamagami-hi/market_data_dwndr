---
title: Quality-MOC
area: map
type: moc
status: living
tags: [area/map, type/moc, area/quality]
up: "[[Home]]"
related: ["[[build-guide]]", "[[Build-Status]]", "[[Code-Map]]"]
---

# 🗺️ Quality — MOC

> [!note] Test strategy mapped to build DoD gates. **About 100 pytest modules, about 1,500 tests.**

## Notes
| Note | Purpose | Status |
|------|---------|:------:|
| [[testing-strategy]] | unit / integration / acceptance tests vs DoD gates | done |
| [[dhan-candles-tests-2026-12-25]] | what was tested of the candle job, and what only real answers can show | record |
| [[cleanup-candidates-2026-12-25]] | what could be removed, with the reason; waits for the operator | living |

## Implemented in
- `backend/tests/` — about 100 modules (see [[Code-Map]] for the spec → test mapping)
- `backend/tests/conftest.py` — deterministic frame/tick builders
- Lint/format: `ruff` (backend), `eslint` + `next build` (frontend)

## How to run
```bash
cd backend && pytest -q          # about 1,500 tests
cd backend && ruff check app tests
cd frontend && npm run build && npm run lint
```

Related: [[build-guide]] · [[Build-Status]] · [[Data-Storage-MOC]]
