# Database schema contract
UUID PK unless external key; timestamps UTC; all client-owned records carry client_id and optional matter_id; composite foreign keys enforce matching client. Use explicit enums/checks, indexes on foreign keys, status, due_at, external identifiers and vector indexes after benchmarking. Soft archive operational records; retention purge separate. Money numeric(12,2), duration integer seconds. Optimistic version integer on editable records.
| Tables | Key fields and relationships |
|---|---|
| users, sessions, settings | identity, password hash/MFA, expiry, preferences, encrypted settings references |
| clients, contacts, client_relationships | name, scope, preferences, contacts/roles, approved folder roots |
| matters | client, reference unique, type advisory/ER/assignment/retained, subtype, title, status, role, opened/closed, owner, next_action |
| participants, assignments, allegations | matter, contact or pseudonym, role; terms/scope/conflict check; allegation text and status |
| tasks, deadlines, commitments | matter, owner, due_at, basis/source, state, reminder, dependency, completed_at |
| chronology_events | matter, occurred_at, recorded_at, event type, text, source version, verification, supersedes |
| integration_accounts, sync_cursors, sync_runs | provider, encrypted token reference, scope, cursor, status, last success/error |
| emails, email_messages, attachments | account, external thread/message IDs, headers, body source, attachment source, received_at; unique provider IDs |
| calendar_events, meetings | external ID, start/end, timezone, organiser, join URL, matter, capture permission, meeting type, status |
| recordings, transcript_versions, transcript_segments, speakers | meeting, source, track, duration, checksum; version, model; start/end ms, speaker, text, confidence optional; speaker label mapping |
| sources, source_versions, source_chunks | provider, external ID, client, matter, access scope; immutable hash, storage pointer, MIME, revision, retrieved_at; page/offset/time, text, embedding model/version/vector |
| evidence_links, evidence_edges, findings | allegation/source span, relation supports/contradicts/context, verification; typed endpoints; human finding, rationale, limitations, reviewer |
| advice, research_sessions, legal_sources, legal_versions | question, approved advice, citations; jurisdiction, authority type, effective dates, retrieval date, canonical URL, checksum |
| templates, template_versions, documents, document_versions | type, approved status, structured content, DOCX source, version, author, export hash, parent version |
| settlements, settlement_terms, settlement_calculations | matter, terms, status, assumptions, tax flags, amounts, calculation version, approval |
| time_entries, timers | client, matter, start/end, seconds, chargeable, category, source, approval, overlap exception |
| ai_jobs, ai_runs, ai_context_items, ai_outputs | task, provider/model, status, priority, attempts, token/cost, prompt version, source span, redaction map reference, output, review |
| approvals, outbox, audit_events | action type, exact payload hash, approver, expiry, status; idempotency key, delivery state; actor, event, target, timestamp, redacted metadata |
| cpd_entries, knowledge_notes, notifications, retention_rules, legal_holds, backup_runs | learning/reflection, anonymisation review; reminder; category/period; hold scope; verification result |
Use association tables for many-to-many matter/source and matter/email links with client consistency. Global legal sources separate from confidential sources. Evidence hashes verify integrity, not truth. No hard deletion of held records. Migration tests from clean DB and prior schema; backup before destructive migration.
