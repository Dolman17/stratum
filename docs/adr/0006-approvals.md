# ADR-0006 Approvals for outbound actions
Email send, Dropbox writeback, external AI disclosure, retention purge and similar actions need an `approvals` row that stores the SHA-256 of the canonical payload. Approval is given by a person in the interface, expires, and is consumed once. At execution the payload is rebuilt and hashed again; any difference invalidates the approval.

If a provider's answer is lost, delivery is marked `uncertain`. Stratum looks for the message or file at the provider (Message-ID, content hash) before any retry.

No AI output can create an approval or run a tool.

One exception to "the exact text": Claude's review of a hearing is approved by its terms, in advance. See [ADR-0014](0014-claude-review-of-hearings.md).
