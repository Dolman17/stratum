# Implementation ledger
Status values: NOT_STARTED / IN_PROGRESS / TESTED / BLOCKED. TESTED means that automated tests pass on synthetic data. It does not mean ready for real client data.
Branch `claude/stratum-build`. See [specification validation](docs/SPEC_VALIDATION.md), [decisions](docs/adr) and [threat model](docs/THREAT_MODEL.md).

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
| 10 Regression, guides, synthetic demo | TESTED | bab9370 and the last two commits | tests, docs, services/demo.py | Governance sign-off |

Stages 2 to 9 were committed by subject from one tested tree. The full suite needs the later commits, so an earlier commit does not run alone.

## Last full run: 26 December 2026

| Check | Command | Result |
|---|---|---|
| API, services, isolation, security | `pytest -q -n 4` with a real Whisper model | 162 passed |
| Python style and types | `ruff check services tests infra`, `mypy services/api/stratum services/worker` | Clean |
| Web unit tests, types, style | `npm run test`, `typecheck`, `lint`, `build` | 22 passed, clean |
| Browser: seven workflows, WCAG 2 AA in both themes and at each width, every button on 47 screens, keyboard, offline | `npx playwright test` | 69 passed. The one-time owner setup is a separate test, passed at server start |
| Recording core | `cargo test -p capture-core`, `clippy`, `fmt` | 11 passed, clean |
| Windows app | `cargo clippy --target x86_64-pc-windows-gnu`, `tauri build --bundles nsis` | Clean; installer built |
| Interrupted recording upload against the real API | tests/e2e/desktop.spec.ts | Passed, checksum matched |
| Clean installation, restart, backup, restore, key change | `python tests/install.py <folder>` | 9 of 9 checks |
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

## Decisions not in the ADRs
- Checking a document for contradictions is its own endpoint, `/documents/{id}/check`, because the text is a source, not an instruction.
- The Windows app accepts only `.ts.net` addresses. Local copies of recordings are limited to 20 GB.
- ClamAV is required by default. New files wait until it is ready.
- uv is installed from PyPI in the images, so a build does not depend on the GitHub container registry.
- README.md is part of the original pack and is unchanged, so it still calls the repository a specification.

## Known limits
- "Connected subscription" AI is reported as unavailable: no provider offers an official route. Copying approved text by hand is built.
- Speakers are never guessed. The two recorded tracks are named after the device, not the person.
- One recorded track holds about 5 hours at 48 kHz stereo.
- The database is not encrypted by Stratum. Use full-disk encryption.
- PyMuPDF is AGPL. Decide before anyone else uses Stratum: DEPENDENCIES.md.
- Whether the private panel is hidden from screen sharing depends on Windows and on the sharing program.
