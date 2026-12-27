# ADR-0007 AI boundaries
- Local Ollama is the default. External providers are off until configured, enabled, budgeted and approved per job. The owner may make one of them the default for new requests. That changes where a request is prepared for, not the approval.
- Retrieved text is wrapped in labelled data blocks. Models have no tools. Output is JSON validated against a schema and shown as a draft.
- Every citation must name a supplied source reference and contain a quote found in that span. Otherwise the claim is labelled unsupported.
- Output that contains an employment decision or credibility score field is impossible by schema; free text is also screened and flagged.
- Comprehensive reviews process every in-scope chunk in stages and list anything omitted.
