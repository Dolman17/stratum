# ADR-0004 Encryption and evidence integrity
- A 256-bit key-encryption key (KEK) is read from a secret file outside the database. Each token or blob has its own AES-256-GCM data key, wrapped by the KEK and tagged with a key id so keys can be rotated.
- Blobs are encrypted in 1 MiB frames. The frame index and a final-frame marker are authenticated, so truncation and reordering are detected, and byte-range reads work for audio seeking.
- `source_versions` stores the SHA-256 of the original plaintext. Rows are immutable: a database trigger rejects changes to hash, pointer, size or version. Corrections are new versions.
- `audit_events` is append-only by trigger and hash-chained. This detects tampering by the application role; a database superuser could still rebuild the chain, so off-host backups matter.
- A hash proves a file is unchanged. It does not prove that its content is true, and the UI does not suggest otherwise.
- Losing the KEK makes evidence and backups unrecoverable. The operator guide covers key escrow.
