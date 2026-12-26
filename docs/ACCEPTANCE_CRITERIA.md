# Acceptance criteria and release gates
Automate unit (pytest/Vitest), integration (real test Postgres/Redis), browser (Playwright), contract and security tests. Synthetic fixtures only. Record command, pass/fail, evidence and blockers in ledger. Each P01–P15 requires working UI, API, persistence, error states and tests.
| ID | Test and expected result |
|---|---|
| A01 | Login/MFA/session revoke; unauthenticated and cross-client requests denied including search/export/AI |
| A02 | Gmail duplicate sync yields one thread; expired cursor recovers; ambiguous match asks approval; send requires exact approval and retries do not duplicate |
| A03 | Advisory converts to case retaining sources, advice and tasks; all four workstreams complete lifecycle |
| A04 | Independent investigator cannot be forced to decide sanction; findings link contrary and supporting evidence; human decision recorded |
| A05 | Calendar recurrence/timezone and Teams denied transcript fallback; manual import works |
| A06 | Windows mic/loopback capture explicit permission, pause/stop, interrupted upload resumes with matching checksum; actual Windows test required |
| A07 | Transcript correction preserves original, timestamp links seek audio; unknown speaker remains unknown; live mode degrades visibly |
| A08 | Dropbox revisions dedupe, folder scope enforced, approved writeback handles conflict; no silent overwrite |
| A09 | Search retrieves only permitted source versions; fabricated citation rejected; evidence bundle index/page links correct |
| A10 | Document draft/edit/version diff/export DOCX/PDF; missing fields flagged; approval invalidated on edit; approved template fidelity tested |
| A11 | Settlement calculations decimal and reproducible; assumptions/tax/legal review flags; no auto send/sign |
| A12 | Legal research shows authority/jurisdiction/effective date/freshness; stale or unavailable sources flagged; change review preserves history |
| A13 | Local AI works with external disabled; context preview/redaction/export/import; API approval and budget caps enforced; prompt injection cannot execute actions |
| A14 | GPU lease serialises heavy jobs; OOM recovery and CPU fallback; benchmark records actual hardware; live latency measured not assumed |
| A15 | Time timer/suggestions/overlap/chargeability and client report totals reconcile; CSV/XLSX export |
| A16 | CPD anonymisation review, notes and export; no confidential cross-client precedent |
| A17 | My Day priorities, waiting-for, notifications, scheduled packs and weekly digest; DST and duplicate scheduler tests |
| A18 | Audit, legal hold, retention preview/purge, encrypted backup and restore with hash verification |
| A19 | Dark/light, keyboard, responsive layout, accessible contrast, no dead buttons, offline/error states |
| A20 | Clean compose install, migrations, health, restart persistence, no unrelated service changes; Windows installer build |
Release gates: synthetic end-to-end suite passes; real provider tests explicitly verified or marked blocked; Windows actual capture test; GPU compatibility benchmark; governance sign-off; restore drill; approved templates and legal sources verified. Never label blocked integrations production-ready.
