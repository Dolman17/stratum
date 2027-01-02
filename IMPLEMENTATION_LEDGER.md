# Implementation ledger
Status values: NOT_STARTED / IN_PROGRESS / TESTED / BLOCKED. TESTED means that automated tests pass on synthetic data. It does not mean ready for real client data.
Branches `claude/stratum-build` and `claude/desktop-backup` and `claude/integrations-in-app` (all merged), and `claude/erase-and-find`. See [specification validation](docs/SPEC_VALIDATION.md), [decisions](docs/adr) and [threat model](docs/THREAT_MODEL.md).

## Where it stands
Every module in the specification is built. What remains needs things that the build machine does not have: your accounts, your server with its graphics card, a real Windows computer, and your decisions on governance. Those are marked BLOCKED below and listed as steps in [LIVE_CHECKLIST.md](docs/LIVE_CHECKLIST.md).

**Next action:** follow [OPERATIONS.md](docs/OPERATIONS.md) to install on the server, then work through LIVE_CHECKLIST.md.

## Stages

| Stage | Status | Commits | Main files | Outstanding |
|---|---|---|---|---|
| 0 Inspection, decisions, threat model | TESTED | 53ede37 | docs/SPEC_VALIDATION.md, docs/adr | |
| 1 Platform, sign-in, screens, CI | TESTED | 4b724c5, 3239450, ebaf78f | stratum/{models,auth,jobs,crypto,storage}, apps/web, .github |   |
| 2 Clients, matters, advisory, assignments | TESTED | eb177bc | routers/{clients,matters,intake}, services/workflow.py | |
| 3 Gmail, Calendar, Dropbox, ingestion, search | TESTED with simulated providers; live use BLOCKED | 0bff0ca | integrations, services/{ingestion,search}.py, converter | Your Google and Dropbox applications |
| 4 AI routing, queue, GPU lease, handoff | TESTED, and run with a real local model on a processor; GPU and outside providers BLOCKED | 4003c89, 03e644d | ai | Target graphics card; API keys if wanted |
| 5 Meetings, Teams, Windows capture, transcription | TESTED, with a real speech model; device capture and Teams BLOCKED | bf22654, c930e29 | services/{meetings,transcribe}.py, apps/desktop | Windows computer; Microsoft consent |
| 6 Evidence, findings, bundles, documents | TESTED | 4d58ea9, 03e644d | services/{evidence,bundles,documents}.py | Your approved templates |
| 7 Settlement and legal | TESTED; legislation.gov.uk checked live | 021c28e | services/{settlement,legal}.py | You enter and verify statutory rates. Other legal sites not reached |
| 8 Time, reports, CPD, My Day, schedules | TESTED | c0d1907 | services/{timekeeping,reports,schedule}.py | |
| 9 Security, retention, backups, accessibility, installer | TESTED; Windows installer unsigned; installed, opened and removed on a GitHub Windows machine | c03508a, ebaf78f, 27d2f95 | services/ops.py, infra, apps/desktop | Signing certificate |
| 11 Daily reminder and backups to a Windows computer (requested 27 December 2026) | TESTED; reminder and sleep on a real computer BLOCKED | branch `claude/desktop-backup` | capture-core/src/{reminder,backup}.rs, src-tauri/src/backup.rs, routers/operations.py, desktop-backups.tsx | The Backups list in docs/DESKTOP.md, on a real Windows computer |
| 12 Integrations set up in the app, without a terminal (requested 27 December 2026) | TESTED with simulated providers, and with a real Ollama and huggingface.co; Google, Dropbox, Microsoft and AI keys BLOCKED | branch `claude/integrations-in-app` | connections.py, ai/install.py, connections.tsx, settings-ai.tsx, host.rs | Your applications and keys; Connect on a real Windows computer |
| 13 Stability and reliability (requested 27 December 2026) | TESTED here and in CI; server and a real Windows computer BLOCKED | branch `fix/stability-reliability` | db.py, pool.py, health.py, readiness.py, live.ts, system-health.tsx, tests/reliability | docs/RELIABILITY.md has its own ledger. Upgrade and observe with docs/LIVE_CHECKLIST.md |
| 10 Regression, guides, synthetic demo | TESTED | bab9370 and the last two commits | tests, docs, services/demo.py | Governance sign-off |

Stages 2 to 9 were committed by subject from one tested tree. The full suite needs the later commits, so an earlier commit does not run alone.

## Last full run: 27 December 2026

| Check | Command | Result |
|---|---|---|
| API, services, isolation, security | `pytest -q -n 4` | 213 passed, 1 skipped: the test with a real Whisper model, which passed in the previous run and whose code is unchanged |
| Python style and types | `ruff check services tests infra`, `mypy services/api/stratum services/worker` | Clean |
| Web unit tests, types, style | `npm run test`, `typecheck`, `lint`, `build` | 35 passed, clean |
| Browser: seven workflows, WCAG 2 AA in both themes and at each width, every button on 47 screens, keyboard, offline | `npx playwright test` | 74 passed. The one-time owner setup is a separate test, passed at server start |
| Recording, reminder and backup core | `cargo test -p capture-core`, `clippy`, `fmt` | 47 passed, clean |
| Reminder dialog and startup entry | Small program with the same dialog, under Wine | Three buttons shown; entry quoted correctly |
| Backup made, downloaded and checked by the app's own code against the real API | tests/e2e/desktop.spec.ts | Passed |
| Windows app | `cargo clippy --target x86_64-pc-windows-gnu`, `tauri build --bundles nsis` | Clean; installer built |
| Interrupted recording upload against the real API | tests/e2e/desktop.spec.ts | Passed, checksum matched |
| Clean installation, restart, backup, restore, key change | `python tests/install.py <folder>` | 11 of 11 checks. It now restores a backup that was downloaded as the Windows app does |
| Restore drill inside the app | `ops.restore_drill` | Passed |
| Stopping worker noticed by `stratum.sh up` | Worker broken on purpose | Noticed |
| Published API contract | `stratum openapi` and `git diff` | No difference |
| Security scan | `bandit` | 0 high, 0 medium, 46 low (reviewed subprocess use and similar) |
| Known vulnerabilities | `pip-audit`, `npm audit` | Python: 1 accepted (Pillow, see DEPENDENCIES.md). Web: 0 |

## Acceptance gates

| Gate | Status | Evidence, or what is missing |
|---|---|---|
| A01 Sign-in and isolation | TESTED | test_auth, test_isolation |
| A02 Gmail | TESTED simulated; live BLOCKED | test_gmail |
| A03 Advisory to case, four workstreams | TESTED | test_evidence, casework.spec |
| A04 Independent investigator | TESTED | test_evidence, casework.spec |
| A05 Calendar and Teams fallback | TESTED simulated; live BLOCKED | test_gmail, test_dropbox_teams, test_meetings |
| A06 Windows capture | **BLOCKED** | Core and upload tested. The gate requires a real Windows test: docs/DESKTOP.md |
| A07 Transcripts | TESTED | test_meetings; real recorded and live transcription run |
| A08 Dropbox | TESTED simulated; live BLOCKED | test_dropbox_teams |
| A09 Search, citations, bundles | TESTED | test_isolation, test_ai, test_evidence |
| A10 Documents | TESTED with synthetic templates | test_documents. Repeat with your approved templates |
| A11 Settlement | TESTED | test_settlement |
| A12 Legal research | TESTED | test_legal; legislation.gov.uk live |
| A13 AI controls | TESTED; paid providers BLOCKED | test_ai, meetings-ai.spec |
| A14 GPU | **BLOCKED** | Lease, fallback and INT8 rule tested. GPU image builds and its CUDA libraries load. No card to benchmark |
| A15 Time and reports | TESTED | test_time_cpd |
| A16 CPD | TESTED | test_time_cpd, test_isolation |
| A17 My Day and schedules | TESTED | test_time_cpd |
| A18 Audit, retention, backup | TESTED | test_ops, tests/install.py |
| A19 Accessibility and screens | TESTED | quality.spec |
| A20 Installation | TESTED for Compose. Windows installer (NSIS) installed, opened and removed on Windows Server; MSI built | tests/install.py |

Permanent removal and the search for a person's data (ADR-0010) are TESTED with synthetic data, not yet used on a real installation.

Release gates still open: live providers, Windows capture, GPU benchmark, governance sign-off, approved templates, verified legal sources and rates.

## Faults that real runs found
Kept because automated tests with stand-ins had missed them.

| Fault | Fix |
|---|---|
| Every transcription failed: the speech library and the newest PyAV do not work together | FFmpeg decodes. A test now uses a real model |
| A local model ran over 25 times slower than it should: six threads were requested on four cores | Ollama chooses |
| Newer Ollama can list models that run on ollama.com | Refused in code, and turned off in Compose |
| The Quotation button did nothing inside a list, silently | Switched off there, with the reason shown |
| Secret files could not be edited by the person who installed Stratum | Writable by that person, in a folder closed to others |
| True transcript quotations were rejected because the model copied the line time | The time is ignored. Words and speaker must still match |
| legislation.gov.uk: the date and pending changes were those of the whole Act, not the section | Read from the provision itself |
| Restoring a backup failed for a database role without superuser rights | Extension comments are left out |
| The worker could not start after a dependency was removed, and `stratum.sh up` still reported success | Dependency declared; restarting services are detected |
| A Dropbox file removed under the retention schedule came back when Dropbox listed everything again | Removed files are skipped |
| Outside AI answers were limited to 1,500 or 2,000 tokens. Newer models think first, and that counts, so an answer could be cut off and still be charged | The limit is 8,000, the caps allow for all of it, and a cut-off answer says so. Found by reading the providers' documentation, not by a live request |
| Connect did nothing in the Windows app: its window rightly refuses to leave Stratum, and Google refuses sign-in inside an app | The person's own browser opens. It ends on a page that needs no Stratum sign-in |
| The API stopped answering with a healthy database: overlapping polls each needed two connections, and the health checks needed one too | One connection for each request, one poll at a time, health checks outside the pool. See docs/RELIABILITY.md |

## Decisions not in the ADRs
- Checking a document for contradictions is its own endpoint, `/documents/{id}/check`, because the text is a source, not an instruction.
- The Windows app accepts only `.ts.net` addresses. Local copies of recordings are limited to 20 GB.
- ClamAV is required by default. New files wait until it is ready.
- uv is installed from PyPI in the images, so a build does not depend on the GitHub container registry.
- README.md is part of the original pack and is unchanged, so it still calls the repository a specification.

- Backups for a computer reuse the archive format, job and `backup_runs` table. No migration was needed: checked copies are listed in the existing `verification` field.
- A second backup request joins the one that is running. On the server, backups for a computer have their own limit of 3, so they never push out the 14 scheduled ones.
- The reminder is a native dialog, not a notification, because Windows can hide notifications. Closing it means Later. It waits while a meeting is being recorded.
- The app stays near the clock instead of using a scheduled task, and compares clock times, so sleep and clock changes need no special case.
- A backup finished before the reminder time does not cancel that day's reminder. One finished after it does.

- Connection details entered in the app are kept in the existing `settings` table, encrypted with the master key, and win over the server's files. No migration was needed. They are read for each use, so no restart is needed.
- An AI key is saved only after the provider accepts it. That request lists models and sends no text.
- The address of Ollama must be private or on the tailnet, because local AI needs no approval for each text.
- Only the general worker may write to the folder of speech models.
- One setting decides which AI every button uses. It can be an outside provider, so a server without a graphics card is usable. Each request still needs approval of its exact text, other people keep the local model, and Stratum never switches provider by itself.
- A request longer than the length set for an outside model is refused, because some providers charge more for the whole request past a length.

- Connections, health checks and health records: ADR-0011.
- Live events refresh only what they can change. An event that Stratum does not recognise, or a finished job of most kinds, still refreshes everything on screen.

- Calendar and two-way synchronisation: ADR-0012 and docs/CALENDAR.md. Stages 2 to 5, 7 and 8 of 10 are built (accounts, lists of calendars, reading and writing events, synchronisation of two calendars, the Calendar screen, and meeting preparation and My Day). Stage 6, the live test, waits for the owner. Writing is switched off, works only with test calendars, and has been tested only with simulated providers.
- The week view of My Day shows times again. Before, it showed only what kind of entry each was.
- Email is sent from an account that may send it, even when that account's last synchronisation had a problem. Before, a calendar fault stopped approved email.
- Links to a next page keep their query. Before, a meeting with more than one page of transcripts asked for the first page again and again.
- The calendar period moves forward each day, missed deletions are found, and permanently removed events stay away. Before, the period was fixed at the first synchronisation.
- A client secret for Microsoft can have a last day, kept in the existing `settings` table. Reminders come 30 days before, 7 days before and after it.

- Hearings: ADR-0013 and docs/HEARING_PANEL.md. A case can have its own Dropbox folders, a document register, a script that is prepared six hours before a hearing, a panel to read it from, and a record made from the transcript. Tested only with a simulated Dropbox and a simulated model.
- Claude's review of a hearing: ADR-0014. Off until the owner turns it on. Confirming a hearing approves it for that hearing, on stated terms and up to a stated amount. Tested only with a simulated Claude.
- Claude can prepare a hearing from start to finish: ADR-0015. A setting, off until the owner chooses it. All text of the case is sent, with a stand-in for the name of the person the hearing is about. Tested only with a simulated Claude.
- A new look, more in the hearing panel and a new My Day: ADR-0016. On a large screen the panel shows everything at once and leaves the left third for the call. Only the screens changed. No database update, new address or new outside service.
- Which version of a policy applied is worked out from dates: ADR-0017. Only what the dates do not settle is asked.
- Progress of the AI work on a case and a hearing: `GET /matters/{id}/ai-progress`, services/progress.py. Reading is measured by the length of the text, and time left is estimated only from parts that were timed. Steps that cannot be measured show no number. No database update. Tested only with simulated models.
- Intake opens on what is still to assess, with three steps above each message. A message counts as assessed once it is in a matter, has a reply, or is closed; choosing its client alone does not count. A new message in a thread, an unlinked matter or a removed draft puts it back. The numbers in the menu and on My Day count the same messages. No database update or new address.
- The older folder of a client in Connections works as before. Linked case folders are separate records.
- Spreadsheet references are counted from cell A1. Before, they were wrong when the data did not start there.
- When two workers of one queue ask for a job at the same moment, one can stop early. The scheduler starts the rest within 15 seconds. This was so before, and is left as it is.

## Known limits
- Hearing preparation has not been tried with a real Dropbox account, a real local model or on Windows. How well the model finds evidence, and how long a large case takes, is not known.
- Names and sensitive passages in what Claude gets are found by their words, so some can be missed. How useful the review is with a real model is not known.
- The name of the person a hearing is about is found by the names that were entered. A name that was not entered, and circumstances that identify somebody, still reach Claude when it prepares a hearing.
- Synchronisation between calendars has not been tried with Google or Microsoft, and works only with test calendars.
- A whole client cannot be removed in one step, and one person's details are not cut out of a record that is kept. See ADR-0010.
- "Connected subscription" AI is reported as unavailable: no provider offers an official route. Copying approved text by hand is built.
- Speakers are never guessed. The two recorded tracks are named after the device, not the person.
- One recorded track holds about 5 hours at 48 kHz stereo.
- The database is not encrypted by Stratum. Use full-disk encryption.
- PyMuPDF is AGPL. Decide before anyone else uses Stratum: DEPENDENCIES.md.
- Whether the private panel is hidden from screen sharing depends on Windows and on the sharing program.
