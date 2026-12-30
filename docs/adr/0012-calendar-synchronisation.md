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

## Writing
**Off, in three places.** A setting that only the owner changes, a mark on each test calendar, and the permission of the account. All three are checked when a change is prepared, when it is carried out, and just before it is written. The only settings are off and test. Real calendars will need a change to the code, which the owner approves as Stage 10.

**The smallest permission.** Google is asked for `calendar.events.owned`, which covers only calendars that the account owns. Microsoft has no such choice for personal accounts, so Stratum itself refuses calendars that belong to others.

**A change goes through the existing approvals and outbox.** The content is fixed when it is prepared, and its fingerprint is what is approved. It is removed from the outbox once the change is confirmed. The approval keeps its preview, like that of an email.

**A lost reply is a question.** Google lets Stratum choose the ID of a new event, so a second attempt cannot make a second event. Microsoft gets a transaction ID and a hidden label, and Stratum searches for the label first. For a change, Stratum compares the event with what was asked for.

**A newer version wins.** Google refuses a change if the event has moved on. For Microsoft, Stratum compares the version just before it writes. An edit in the moment between the two could still be overwritten, but only in the details that this change sets.

**Links are records of their own.** A link joins one event to its one copy in a calendar, with the versions of both. The database refuses a second copy. If a copy cannot be written safely, its link is held, not retried for ever.

## Synchronisation
**One pair of calendars, with one approved policy.** Each direction has rules of its own inside the policy. The approval covers the accounts, both calendars and every rule. A policy is a fixed row, never edited. Each run, and each write just before it happens, compares the policy with the approval again. Starting again after a pause uses the same approval step, because only pausing is free.

**A trial run of exactly these rules comes first.** It must be less than a day old. It uses a connection that refuses anything but reading.

**Runs compare what is stored, not what arrived.** Each run reads both calendars and compares every event with its copy, so a lost run leaves no gap. Runs that change nothing are not recorded.

**The provider is asked before a copy is called changed or deleted.** A new version number without a change in the content is not a conflict.

**Too many deletions at once stop the run.** The limit is five, or a tenth of all copies. One deletion never counts as too many, otherwise a person with few events would be stopped each time.

**One run at a time.** A lock with an end time and a rising number covers a pair, because a database lock would be lost while waiting for a provider. One calendar is also read by one job at a time, so that an older reading cannot replace a newer one.

**Doubt about clients counts as a match.** Names and references in the text count, as well as addresses. This makes some personal events "Busy" without need, which is the safer mistake.

**Both calendars must be test calendars,** also the one that is only read, because a copy discloses its original to another provider.

**History holds IDs, not titles.** Titles are looked up when a page is shown, so an event that was permanently removed is not named.

## The Calendar screen
**It has its own request,** `GET /calendar/items`, which joins meeting records and events on the server, so that every screen leaves out copies in the same way. The older list for Meetings stays as it is.

**The names of calendars and accounts, copies and changes are for the owner only.** Others get the events of their clients and the provider.

**It asks the same rules that a write obeys** whether an event can be changed, so the button and the refusal cannot disagree.

## Meetings
**A preparation pack keeps matters apart.** A pack about a matter lists only that matter's records, and a pack without a matter lists none of any matter, because someone with access to one matter can open its packs.

**A pack repeats titles, so it is removed with what it names.** This is how saved reports are handled too.
