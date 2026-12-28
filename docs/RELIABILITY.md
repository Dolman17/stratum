# Stability and reliability release
Requested on 27 December 2026 after the API stopped answering while PostgreSQL was healthy. How to operate it is in OPERATIONS.md, and the design is in ADR-0011.

## Root cause
**Confirmed on the server** (from the incident record, not seen again here): the API was marked unhealthy, with 42 failed checks in a row, each timing out at about 4 seconds. The API logged `QueuePool limit of size 8 overflow 8 reached, connection timed out, timeout 30.00`. PostgreSQL, name resolution and the network were healthy, and processor and memory use were low.

**Confirmed defects in the code**

| Defect | Effect |
|---|---|
| The Windows app asked for updates every 5 seconds whether or not the last answer had come | Slow answers piled up, so load rose exactly when the server was struggling |
| `/events/poll` took a second connection while holding its first | Each poll needed two. With all 16 held by polls waiting for their second, none could finish until one gave up after 30 seconds |
| Reading saved keys and addresses took a second connection in the same way | The same, for AI, Connections and System health pages and for jobs |
| A download that did not start at the first byte held its connection until the end | One connection for each slow or resumed download |
| Connections were held while waiting for Ollama, providers, ClamAV and the converter | Up to 9 seconds for each opening of System health if Ollama did not answer |
| Both health checks needed a worker thread, and readiness needed the pool | When 40 requests waited for a connection, no thread was left, so even liveness failed |
| A full pool was reported as an internal error (500) after 30 seconds | Neither the app nor a person could tell that waiting would help |
| A browser whose live updates were refused once never asked again | Screens stayed old until the page was reloaded |

**Reproduced here** with the original code, by `tests/reliability/reproduce.py`: 8 polls at once used 15 or 16 connections. Of 40 polls at once, 15 to 34 failed with the server's exact error after 30 seconds, and both health checks gave no answer in 4 seconds. When the load stopped, no connection was left in use. So this was starvation, not a permanent leak.

**Contributing**: the 30-second wait, one pool shared by requests and health checks, and 40 threads shared by everything. Docker does not restart a container for being unhealthy, so nothing ended the state.

**Not established**: which requests filled the pool on that day, why the state lasted for 42 checks without clearing, and what caused the shutdown at 21:50:37 UTC and the start at 21:51:41. Those times fit a stack that was recreated, but nothing available here shows who or what started that. The files in `~/stratum-diagnostics` may answer this.

## Before and after
The same script, the same computer and the same pool of 16:

| | Before | After |
|---|---|---|
| 8 polls at once: connections used | 15 to 16 | 8 |
| 40 polls at once: failed | 15 to 34 | 0 |
| 40 polls at once: slowest answer | 30.3 s | 0.3 s |
| Liveness with a full pool and 45 checks waiting | No answer in 4 s | 0.01 s |
| Readiness in the same state | No answer in 4 s | 503 in 0.02 s |
| Connections held by a slow, partial download | 1 | 0 |

## Who holds a connection
Every use of `new_session`, `get_db` and `connect` was read, and the whole test suite was run with a probe that reports a second connection, or an outside call made while holding one.

| Where | Finding |
|---|---|
| Requests (`get_db`) | One session. Now closed before the reply is sent, and rolled back on any error |
| Finishing a repeatable change (`finish_idempotent`) | Own short session, after the request's has closed. Now tried again briefly, and it no longer turns a finished change into an error |
| Live events | A short session once a second for each browser, none held between. A moment without the database no longer ends the stream |
| Worker | One session for each job, released before slow outside work. The heartbeat and the hold on the graphics card use short ones of their own on purpose: they must work while the job is busy |
| Scheduler | One permanent connection for its lock, now outside the pool |
| Restore, restore drill and command line | Their own short-lived connections |
| Still held during an outside call | Where something was written or locked first: choosing the local model for a new AI request (3 seconds at most), and parts of synchronisation and email sending in the workers. Releasing there would change what is stored together, so it was left |

## Tests
| | |
|---|---|
| Lifecycle, contract, isolation, overload and recovery | `services/api/tests/test_reliability.py` |
| Counts, states, incidents, history, permissions, privacy | `services/api/tests/test_health_history.py` |
| Polling, live stream, targeted refresh | `apps/web/src/lib/live.test.ts` |
| System health | `apps/web/src/screens/system-health.test.tsx` |
| In a real browser: overload keeps what was typed, updates return | `tests/e2e/reliability.spec.ts` |
| Real containers: every process reports, PostgreSQL is stopped and started, the API is not restarted | `tests/install.py` |
| Incident, failures and long runs | `tests/reliability/` |

Long runs of mixed use (`endurance.py`), on a development computer with made-up data:

| | 30 minutes | 2 hours, lighter load |
|---|---|---|
| Ran for | 30 min, completed | Stopped by the test session's time limit after the reading at 1 h 59 min, before its closing checks |
| Requests | 90,323 | 218,395 at the last reading |
| Failed | 0 | None in the server's log. The requesters' own count was lost |
| Connections in use | Peak 16 of 16, 0 at the end | 0 to 3 at each ten-minute reading, 0 at the last reading. Not checked after the end |
| Gave up waiting for a connection | 0, longest wait 0.27 s | Not reported |
| Memory, including the load generator | 321 MiB at 5 min, 350 MiB at 30 min | 299 MiB at 10 min, 319 MiB at 1 h, 329 MiB at the last reading |

An earlier 30-minute run had 5 false "not ready" answers in 87,335 requests: readiness failed whenever the pool was full for an instant. That was corrected, with a test, before the runs above. Memory of the server alone, without the load generator, levelled off as it did with the old code. No overnight run was done.

`recovery.py` cuts and refuses connections, restarts PostgreSQL, locks a table and stops Redis while nine readers carry on. In every case liveness kept answering, refused requests got a 503, everything was back as soon as the fault ended, and no connection was left in use. A slow Ollama and slow providers are covered by the tests that show no connection is held while waiting for them.

## Ledger
| Work | Status |
|---|---|
| Reproduction and root cause | Verified here. Unknowns are listed above |
| Session lifecycle, pool settings, 503 | Tested |
| Polling in the Windows app | Tested in the web layer that the app contains. On a real Windows computer: Blocked, needs yours |
| Live updates in the browser | Tested, also in Chromium |
| Liveness and readiness | Tested |
| Pool counts, history, incidents, System health | Tested |
| Failure and recovery | Tested here, and with real containers in CI |
| 30-minute run, and a 2-hour run stopped just before its end | See above |
| Overnight run | Not done |
| Server: upgrade, checks and observation | Blocked. Needs your approval and your server |

## Limits
- Redis keeps nothing on disk. After it restarts, the samples of the last day are gone, and up to an hour of the longer history.
- When PostgreSQL is down nobody can sign in, so System health cannot be opened. `stratum health` on the server still works.
- If the API process itself hangs, the scheduler records it. Nothing restarts it: see OPERATIONS.md.
- The figures here come from a small test computer, not from your server.
