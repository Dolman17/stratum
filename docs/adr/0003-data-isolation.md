# ADR-0003 Data model and isolation
1. **Principal scope.** Every query for a client-owned table goes through `Ctx.scope()` or `Ctx.get()`. Out-of-scope identifiers return 404, so their existence is not disclosed.
2. **Reference consistency.** On write, every foreign key to a client-owned row is checked against the record's client and matter.
3. **Database backstop.** Child tables use composite foreign keys such as `(matter_id, client_id) → matters(id, client_id)`. A bug in 1 or 2 still cannot join two clients' data.
4. **Retrieval.** Search and AI retrieval need an explicit client. Filters apply inside the SQL before ranking.
5. **Legal sources** are global and stored in separate tables.

Supplementary tables beyond the contract: client_access, device_logins, client_folder_roots, workflow_definitions, matter_stage_history, oauth_states, outbound_drafts, matter_sources, matter_emails, prep_packs, meeting_questions, meeting_bookmarks, recording_chunks, evidence_gaps, finding_evidence, bundles, client_policies, client_policy_versions, legal_chunks, legal_changes, statutory_rates, negotiation_entries, document_exports, ai_models, ai_benchmarks, captures, reports, jobs, events, gpu_leases, schedule_runs, purge_runs.
