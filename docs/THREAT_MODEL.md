# Threat model
**Assets:** special-category HR data, recordings, evidence integrity, OAuth and API tokens, encryption keys, backups.
**Trust boundaries:** browser/desktop ↔ proxy (tailnet); API ↔ converter; workers ↔ external providers; model ↔ application.

| Threat | Control | Verified by |
|---|---|---|
| Stolen password | Argon2id, TOTP, lockout and rate limit, session revocation | `test_auth.py` |
| CSRF / session theft | HttpOnly SameSite=Strict cookie, per-session CSRF token, hashed session tokens, idle and absolute expiry | `test_auth.py` |
| Cross-client leakage | ADR-0003 layers | `test_isolation.py` |
| Malicious document (zip bomb, traversal, macro, malware) | Size/ratio limits, MIME sniffing, ClamAV, converter without network, never served inline as HTML | `test_ingestion.py` |
| Prompt injection | No tools, delimited data, schema output, citation check, human approval | `test_ai.py` |
| SSRF via research URLs | Host allowlist, HTTPS only, resolved address must be public, redirects re-checked | `test_legal.py` |
| Unapproved or duplicated send | ADR-0006 | `test_approvals.py`, `test_gmail.py` |
| Evidence tampering | Immutable versions, hash verification, audit chain | `test_evidence.py`, `test_ops.py` |
| Records kept too long, or removed by mistake | Whole matter removable; exact list approved by the owner; holds block it; synchronisation does not bring it back | `test_erase.py`, `test_gmail.py`, `test_dropbox_teams.py` |
| Personal data missed in an access request | Every text field searched by default; unreadable files and recordings listed | `test_erase.py` |
| Lost or stolen disk or backup | Envelope encryption, encrypted backups, keys stored separately | `test_ops.py` |
| Backup taken from a Windows computer, or altered there | Same encrypted archive, no key on the computer, owner only, SHA-256 checked before it counts as a backup, every request and outcome audited | `test_backup_copies.py`, `capture-core/tests/backup.rs` |
| Integration secrets read from the database, a page or the audit log | Encrypted with the master key; never returned; owner only | `test_connections.py`, `tests/install.py` |
| Ollama address changed so that client text leaves | Only private and tailnet addresses, checked when saved and at each use; no redirects | `test_connections.py` |
| Model download replaced or altered | Fixed hosts, HTTPS, SHA-256 checked before use; models that run on ollama.com refused | `test_connections.py` |
| Personal calendar access reaching client work accounts, or the reverse | Separate application, secret and token for each; an address in use by one connection cannot be taken by another; owner only; read-only permission | `test_calendar_accounts.py` |
| A calendar fault mistaken for deletions, or an erased event that returns | Each missing event is checked by itself before it counts; fingerprints of erased events | `test_calendar_reading.py` |
| A calendar changed without approval, written twice, or a newer edit overwritten | Off by default, and only marked test calendars; approval of the exact change; a look before every repeat; versions compared; other people's meetings refused | `test_calendar_writing.py` |
| A copy discloses client or private details to another provider | "Busy" only unless approved; any possible link to a client keeps it so; guests never copied; exact rules approved and compared before each write | `test_calendar_sync.py` |
| Case text sent to Claude overnight that the owner did not foresee | Off by default; approved for one hearing and case with its terms and amount; compared before each run; only quotations; names replaced and sensitive passages held back, which is by words and so not certain; made-up clients only before governance sign-off; the text is kept for checking | `test_hearing_claude.py` |
| The name of the person a hearing is about reaches Anthropic when Claude reads the case | Claude needs the name before it can be approved; names, parts, initials, split and misspelt forms become stand-ins; the finished text is searched again and refused if the name is in it; the key stays encrypted on the server; the exact text is kept. Names that were not entered, and circumstances that identify somebody, are not caught, and the screen says so | `test_keep_out.py`, `test_hearing_reader.py` |
| Copies loop, multiply, or many are deleted by a fault | Copies are labelled and never copied; one lock for a pair; one link for an event in the database; many deletions stop everything; everything is off after a restore | `test_calendar_sync.py` |
| Windows app made to open a harmful address | Opens only the three providers' sign-in pages | `capture-core/src/host.rs` |
| Secrets in logs | Redacting formatter; content is never logged | `test_security.py` |

**Residual risks:** a compromised host exposes keys in memory; screen-capture exclusion is best effort; redaction cannot rule out re-identification, so manual review is mandatory; ClamAV misses novel malware.
