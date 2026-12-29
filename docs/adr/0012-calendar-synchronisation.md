# ADR-0012 Calendars and two-way synchronisation
Approved by the owner on 29 December 2026, to be built in stages. This record says what was decided. [CALENDAR.md](../CALENDAR.md) says what is built.

**It is part of Stratum.** The existing database, jobs, scheduler and approvals are used. There is no new container, database or AI use.

**A standing approval, for one exact policy.** Asking before each copied appointment would make synchronisation useless. The owner approves one exact policy instead: which calendars, which direction, and how much is copied. Any change except pausing needs a new approval. This adds to ADR-0006 and does not loosen it for email or files.

**Copies say only "Busy" unless the owner approves more.** An event matched to a client or matter, even uncertainly, never becomes more than "Busy". Guests are never copied, so no invitation is sent twice. For events with guests, the owner sees who would be emailed and approves each change.

**A copy that is deleted by hand stays deleted** until the owner chooses Restore.

**Made-up events in test calendars only** until every governance gate is confirmed. Writing stays off by default. Permission to write is not even requested until the stage that needs it.

## Accounts
**A personal Microsoft account has its own application.** The Teams connection uses a work tenant and permissions that a personal account cannot be given. A second connection, `microsoft_calendar`, has its own client ID, secret and sign-in address. The provider of the account is still `microsoft`. A new column, `application`, says which one signed it in, and is empty for all earlier accounts. A new provider value was considered, but it changes a constraint that an earlier version depends on.

**One address belongs to one connection.** If an address is in use for Teams, the calendar connection refuses it rather than take over its token.

**Google calendar access is a separate choice.** The existing permission sets are unchanged. An account without email permission is identified by its main calendar.

**Calendars are listed completely or not at all.** A calendar is marked as missing only after every page has been read. The record is kept, because events and policies will refer to it. A link to a next page that leads to another host is refused.

## Reading
**Only chosen calendars are read.** The main Google calendar stays on, because it always was. Everything else waits for the owner.

**An event belongs to a calendar, not an account.** Providers make its ID unique only there. The shared meeting ID, with the original date for a series, shows that two calendars hold the same meeting.

**The whole period is read once a day.** That moves it forward and finds deletions that were missed. In between, Google is asked only for changes. Microsoft is always asked for the whole period, because its list of changes leaves out most details of repeated events. This needs a few more requests, and there is no position that can expire.

**A gap in a list is a question, not an answer.** Each missing event is asked for by itself, and all asking is finished before anything is written. Only "not found" or "cancelled" for that one event counts.

**Erased events leave a fingerprint** (SHA-256 of its IDs and, for a series, the original date. The title is never part of it), so that they do not return from this calendar or another one.

**Only the owner sees the list of calendars.** They can hold several clients' events and private ones, so they belong to no client.
