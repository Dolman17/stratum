# ADR-0011 Database connections and operational health
**One connection for each request or job.** A request owns one session. Code called inside it reads through that session (`read_session`) and never opens a second one. Before waiting for anything outside, such as Ollama, a provider, ClamAV or the converter, it calls `outside()`, which gives the connection back. That happens only if nothing has been written or locked, so no existing transaction is cut in two. The session closes when the endpoint finishes, not when the last byte has been sent.

**The size of the pool is unchanged** (8, and 8 more when busy, for each process). The fault was use, not size. What changed is waiting: 5 seconds rather than 30, then a 503 with `Retry-After`. Requests, but not jobs, also have a limit of 60 seconds for one statement and 120 seconds for an idle transaction.

**Nothing is repeated blindly.** The app repeats reads after a 503. It never repeats a change by itself. If a change has been stored but its reply could not be kept for repeats, the same key is refused with 409 rather than done twice.

**Liveness and readiness are separate.** Liveness needs no thread and no connection. Readiness has its own two threads and one direct connection, answers within about 3 seconds, and depends on PostgreSQL, Redis and a free place in the pool. Ollama, ClamAV and the converter are reported but do not fail readiness.

**Health records are kept in Redis**, which every process already uses, with limits on age and number: samples for 24 hours, hourly figures for 30 days, up to 500 incidents for 90 days. PostgreSQL is not needed to write or read them. Redis keeps nothing on disk, so the scheduler copies the hourly figures and incidents into the existing `settings` table once an hour. No migration, new container, new service on the server or new endpoint was needed: `/ops/status` gained one field, `health`, and an optional `range`. The cost of this choice: if Redis restarts, the samples of the last day and up to an hour of the rest are lost. Incidents are also written to the container logs at once.

Considered and not done: a separate database for diagnostics, a monitoring stack, and a health container with access to Docker. Each adds something to secure and keep running, and the last would hold control of the server.
