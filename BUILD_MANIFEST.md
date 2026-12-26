# Dependency-ordered implementation manifest
See [acceptance criteria](docs/ACCEPTANCE_CRITERIA.md) for gate definitions. All stages are required, not optional MVP phases. Maintain status NOT_STARTED/IN_PROGRESS/TESTED/BLOCKED with commit, files, commands, evidence and next action. Blocked external checks do not excuse missing adapter code or fixture tests.
| Stage | Deliverables | Gate |
|---|---|---|
| 0 | Repo inspection, ADRs, compatibility spikes, threat model, contracts | documented decisions |
| 1 | Monorepo, compose, DB migrations, auth/MFA, UI shell, CI | A01/A20 foundation |
| 2 | Clients, matters, intake/advisory, tasks, chronology, assignments | A03/A04 |
| 3 | Gmail/calendar/Dropbox adapters, source storage, ingestion/search | A02/A08/A09 |
| 4 | AI registry/router, queue, GPU lease, context handoff, optional API | A13/A14 |
| 5 | Meeting prep, Teams adapter, Windows capture, transcription, live panel | A05–A07 |
| 6 | Evidence graph/matrix, findings, bundles, document editor/templates | A09/A10 |
| 7 | Settlement, legal research/change tracker, specialist AI reviews | A11/A12 |
| 8 | Time, reports, CPD, My Day, recurring jobs and notifications | A15–A17 |
| 9 | Security hardening, retention, audit, backups, accessibility, installer | A18–A20 |
| 10 | Full regression, operator docs, synthetic demo, deployment readiness | all gates recorded |
At every stage update OpenAPI, migrations, tests and docs. Final handoff includes exact commands, environment variables, ports, data paths, backup/restore, known limitations, live integration checklist, benchmark report, dependency licences and remaining approvals. Do not claim completion from code generation alone.
