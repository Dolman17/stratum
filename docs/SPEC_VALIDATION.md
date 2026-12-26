# Specification validation (Stage 0)
Every Markdown file in the build pack was read before code was written. This records gaps and contradictions and how each was resolved. Priority order, per MASTER_BUILD_PROMPT: security, human approval, evidence integrity, explicit user decisions.

| # | Finding | Resolution |
|---|---|---|
| V1 | "Personal single-user tool", yet A01 requires cross-client requests to be denied. With one all-powerful user, nothing could be denied. | Users have a role. The `owner` sees everything; `member` and `readonly` users see only clients or single matters granted in `client_access`. Independently, every object reference must match the client/matter of its parent, for the owner too. Composite foreign keys enforce this in Postgres. |
| V2 | The schema contract has no table for durable jobs, GPU lease, scheduler runs, folder roots, bundles, policies or bookmarks, though other documents require them. | Added as supplementary tables (listed in ADR-0003). No contracted table was renamed. |
| V3 | "All client-owned records carry client_id", but an unmatched email has no known client. | `client_id` is nullable only on intake records, sources and personal tasks. NULL means *unassigned*: owner-only, and excluded from every search and AI retrieval. |
| V4 | "Settlement calculations" need statutory rates, which change yearly and must not be invented. | Rates are records with source URL, effective dates and verification. None are seeded; calculations needing a missing/unverified rate are refused or flagged. |
| V5 | "Never invent legal deadline". | Stratum never derives a statutory deadline. A deadline has a basis, source and verified date entered by a person; unverified ones say so. |
| V6 | "Live transcription only if benchmark meets latency". | Live mode is gated on a stored benchmark measured on the actual host. No benchmark means post-meeting mode, stated visibly. |
| V7 | Connected subscription mode depends on an official entitlement. | Reported as unavailable with the reason. Manual handoff is implemented. |
| V8 | "Hearing chair records decision" against "investigator is never forced to decide sanction". | Findings carry a `finding_type`. An investigator assignment cannot record a sanction; closing never requires one. |
| V9 | PyMuPDF is AGPL-3.0/commercial. | Acceptable for personal self-hosted use. Flagged in the licence report; distribution or offering it to others needs a licence decision. |
| V10 | README links `CLAUDE.md` etc. relative to root, all resolve. | No change; specification files are preserved unmodified. |
| V11 | MASTER_BUILD_PROMPT: "never push or deploy to a live system without explicit approval". | Work is committed locally on a branch. Nothing is pushed or deployed until approved. |
