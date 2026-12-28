# API contract
All endpoints under /api/v1; authenticated except health and login; CSRF for cookie mutations, desktop short-lived tokens via approved login flow. JSON errors {code,message,request_id,field_errors}; 401/403/404/409/422/429/503 semantics. Cursor pagination, allowlisted filters, If-Match/version on edits, idempotency keys for side effects. OpenAPI generates frontend types. Never expose raw credentials or local filesystem paths.
| Resource | Operations |
|---|---|
| auth | POST login/logout/refresh, GET me, MFA enrol/verify |
| clients, contacts, matters, tasks, deadlines, commitments | list/create/read/update/archive; matter convert, handover, close/reopen |
| intake | list, classify, link/unlink, convert, draft, approve/send |
| meetings | list/create/update, prepare, import, capture-session, complete, transcript versions, speaker corrections, bookmarks |
| sources | upload, list, version, stream, search, verify hash, link, bundle |
| allegations, findings, chronology | CRUD with versioned correction, evidence links, review |
| documents, templates | create, edit, versions, compare, render, export, approve, publish |
| settlements | terms, calculate, validate, draft, approve |
| research, knowledge | query, sources, refresh, notes, change review |
| ai | jobs, cancel/retry, context preview, export/import, provider capabilities, budgets, benchmark |
| time | start/stop, suggest, approve, edit, report/export |
| cpd | entries, review, export |
| integrations | connect/callback/disconnect, scopes, sync, status |
| approvals | preview, approve/reject, execute with payload hash |
| ops | health, jobs, metrics, audit, backup/restore plan, retention preview |
| events | SSE authenticated stream, reconnect cursor |
Specify concrete request/response schemas before implementation; upload multipart with limits and resumable recording chunks. Scope all object reads by authorised client/matter. External send/publish uses exact approved payload and one-use approval; uncertain delivery reconciles before retry.

503 has the code `busy` (no free database connection) or `unavailable` (the database did not answer), and a `Retry-After` in seconds. A read can be sent again after that. Send a change again only with the same idempotency key. `GET /ops/status` takes an optional `range` (`15m`, `1h`, `24h`, `7d`) and returns `health`: pools, services, incidents and history. Times in it are seconds since 1970, UTC.
