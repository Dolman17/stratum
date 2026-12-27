# ADR-0010 Permanent removal and finding a person's data
**Removal.** The owner can permanently remove a closed matter, or one archived record. The request lists everything that would go and everything that stays, and is approved like any other irreversible action (ADR-0006). The approval covers the exact list of records, so anything added afterwards stops it. A legal hold, an email being sent or work in progress also stops it. A retention rule for closed matters lists the matter itself as well as its files.

What belongs to a matter is worked out from the database's foreign keys (`services/erase.py`), so a table added later is included. A test fills every table for one matter, removes it and searches the whole database for what is left.

Kept on purpose:

| Kept | Why |
|---|---|
| A file or email thread used in another matter, a policy, a template or other evidence | It belongs to that record too. The approval names it |
| Date, hours and category of approved time entries | Business records. Description and matter are removed |
| Cost of each AI request | The monthly limit adds them up. The text is removed |
| Emptied entries for synchronised files and email threads | Without them, the next synchronisation would bring the content back |
| Audit entries | Append-only. They hold ids and counts, never content |

Not covered: a whole client in one step, and one person's details inside a record that is kept. Edit or remove those records by hand.

**Finding a person's data.** The search (`services/subject.py`) reads every text field of every table that belongs to a client. What it leaves out is listed there with the reason, and a new field is searched unless someone excludes it. It also returns records that are linked to the person without naming them, and it lists what it cannot read: files without text, recordings without a transcript, and matters to read in full. It helps a person to answer a request. It does not decide what must be disclosed.
