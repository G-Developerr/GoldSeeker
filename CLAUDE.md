# GoldSeeker — notes for coding agents

Read docs/RULES.md first. Non-negotiable:
- Rule #1: nothing may cost money without an owner-approved budget. Any billable call goes
  through `backend/app/services/spend_guard.py` (`guarded_spend` around the call, `record_spend(..., held)` after).
- Capital-protection limits live in `services/protection.py` and `services/finance_engine.py`.
  AI output must never raise them.
- Never fabricate data. Unknown = NULL/"unknown"; fees unknown -> no estimate.
- Financial data stays encrypted (`EncryptedJSON`/`EncryptedText`); never log it or send it
  to AI providers. Agents get computed limits only.
- UI text is Greek. Timestamps stored UTC, shown Europe/Athens.

Commands:
- Backend: `cd backend && ruff check . && pytest` (set GOLDSEEKER_DATABASE_URL to run on Postgres)
- New migration: `alembic revision --autogenerate -m "..."`; `tests/test_migrations.py` must pass
- Frontend: `cd frontend && npm run lint && npm run typecheck && npm run build`
- Screens: `cd frontend && GOLDSEEKER_DESKTOP=1 NEXT_PUBLIC_GOLDSEEKER_DESKTOP=1 npm run build && npm run e2e -- --trace off`
  (starts the real app with made-up data, `backend/tests/ui_server.py`; `python` must have the backend's packages)
- Next.js 16 differs from older versions: check `frontend/node_modules/next/dist/docs/` before
  using unfamiliar APIs.
