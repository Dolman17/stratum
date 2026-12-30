# Calendar
How Stratum works with your calendars. The design and its reasons are in [ADR-0012](adr/0012-calendar-synchronisation.md).

## What works now
- A personal Microsoft account, such as Outlook.com or Microsoft 365 Family, connects through its own application. Microsoft Teams is not affected.
- A Google account can connect with **Calendar only**, without giving access to its email.
- Settings, Connections lists the calendars of each account. The list is refreshed every six hours, and when you choose **Synchronise now**.
- The main Google calendar is read, as before. Any other calendar, Google or Microsoft, is read only after you choose **Read** beside it.
- The **Calendar** screen shows meeting records and events together, by month, week, day or as a list. See [The Calendar screen](#the-calendar-screen).
- Events that you declined are left out of Calendar, My Day and Meetings. A meeting that is in two calendars is shown once.

**Built, but switched off:** creating, changing and deleting events, and keeping two calendars in step. You switch it on in Settings, Calendar sync, and then it can change only calendars that you marked as test calendars. It has been tested only with simulated calendars, not yet with Google or Microsoft.

**Not built yet:** synchronisation of real calendars.

## Connect a personal Microsoft account
1. In **Settings, Connections**, beside Microsoft calendar (personal), choose **Set up** and follow the steps. The application must accept personal Microsoft accounts.
2. Enter the last day of the client secret. Stratum reminds you 30 days and 7 days before. When it ends, the connection stops until you save a new one.
3. Choose **Connect: calendar only** and sign in with the personal account.

The account shows Connected, and its calendars appear below it.

## Connect Google for the calendar only
Google must already be set up. Choose **Connect: calendar only**. If the account is also used for email, both keep working.

In Google Cloud, publish the application. While it is in testing, Google ends access every seven days.

## Which events are read
From 30 days ago to 180 days ahead, every 15 minutes. Once a day the whole period is read again, so it moves forward with the date.

**Read** starts at once. **Stop reading** hides the calendar's events and deletes nothing. Until every gate in Settings, Governance sign-off is confirmed, choose only calendars with made-up events.

Stratum keeps the title, times, place, description, guests, meeting link, your reply, and whether the event is private or shows you as busy. Descriptions are kept as plain text. An event is filed under a client only when a guest or the organiser is that client's contact.

**Deleted events.** Stratum marks an event as cancelled only when the provider says so about that event. If a list leaves one out, Stratum asks for it by itself. A sign-in problem, an outage or a calendar that has disappeared never counts.

**Permanently removed events.** When you permanently remove a meeting record, its calendar entry goes from every calendar in Stratum and does not come back. The event itself stays in your Google or Microsoft calendar. Delete it there too, and its copy in the other calendar if there is one.

## The Calendar screen
Open it from the menu, or press G and then L. Choose Month, Week, Day or Agenda, which lists 30 days. All times are London times, also when an event was made in another time zone.

- Each event has a shape for where it is kept: a circle for Google, a square for Microsoft, a diamond for a meeting that is only in Stratum. The buttons above the calendar name them, and hide or show each calendar.
- A dashed edge means not confirmed, or that the event shows you as free. The event's details say which.
- An event with a meeting record is shown once, as the meeting. A copy that Stratum made is not shown by itself.
- A warning triangle means that a copy of the event needs your decision in Calendar sync.

Choose an event to see its details: the original calendar and account, each copy with what it says and when it was last synchronised, and any problem. If the meeting record and the calendar have different times, both are shown.

**New event**, **Change** and **Delete** appear only for calendars that Stratum may change. Otherwise the event says why not. You review the exact change and approve it. If you close the review, it waits in Approvals. A new event cannot repeat, and guests cannot be added. Do that in Google or Outlook.

**Changes that need your attention** lists approved changes that failed or were not confirmed. **Check again** looks in the calendar first and makes the change only if it is not there.

Other people who use Stratum see only the events of their own clients, without the names of your calendars or accounts.

## Meetings and My Day
**A meeting record belongs to the original event,** never to a copy, which may say only "Busy".

**My Day** also lists tomorrow, things that are at the same time today or tomorrow, and what needs preparation in the next seven days. The morning digest holds the same.
- Whole days, and events that show you as free, never count as a clash. When a meeting has no end, only its start counts.
- "To prepare" lists planned meetings without preparation, and events filed under a client that have no meeting record. Tomorrow's meetings are still prepared by themselves at 18:00.

**Preparing a meeting** gathers what is already on file. No AI is used. The pack holds open tasks and promises, and the ten latest earlier meetings, emails, documents and files.
- For a meeting about a matter, these come only from that matter. For any other meeting, they come only from what the client has outside its matters. The policies in force are the client's.
- Update the pack to see what changed since. When a record is permanently removed, packs that name it are removed too, and can be prepared again.

**Suggest questions** uses the AI chosen in Settings and only the files of the matter. Its answers are drafts for you to review. The calendar itself never uses AI.

## How a change is made
This describes one change that you make to one event. For copies between calendars, see the next part.

1. You see the exact change first: the account, the calendar, what is there now, what it becomes, and every guest who is emailed. Your approval covers that change only, and works once.
2. Stratum looks at the event again just before it writes. If the event has changed since you saw it, nothing is written.
3. If the reply is lost, Stratum looks for the result before it tries again, so that no event is made twice. If it still cannot tell, the Calendar screen says so and lets you check again.

Even when it is switched on, Stratum refuses:
- a calendar that is not marked as a test calendar
- a calendar that belongs to someone else, even if they let you edit it
- a meeting that someone else organises
- a new description for a Microsoft event with an online meeting, because that would remove the link

In a repeating event, only the chosen date changes. Google is told whether to email guests. Microsoft decides for itself, so expect it to email them.

Stratum puts a hidden label on each event that it makes. This is how it finds the event after a lost reply, and how it keeps its own copies out of My Day and Meetings.

## Keep two calendars in step
### Set it up
Until the live test has been agreed, leave this switched off.

1. In Google and in Outlook, make an extra calendar with only made-up events. Your main calendar can never be a test calendar.
2. In **Settings, Connections**, choose **Read** and **Use as test calendar** beside each of them.
3. In **Settings, Calendar sync**, choose **Allow test calendars**. Then connect both accounts again with **Calendar, read and change**.
4. Choose **Add two calendars**, the direction, and what a copy may show.
5. Choose **Trial run**. It reads both calendars and lists every copy that it would make, with its words. It writes nothing.
6. Choose **Review and approve**. The approval shows the accounts, calendars and rules. Copying starts when you approve.

### What a copy shows
At first, only the time and the word "Busy". You can allow the title, place, description and meeting link, each by itself and for each direction. Without the link, web addresses are taken out of the other text too.

- An event that may be about a client is never more than "Busy". That is so when it is filed under a client or has a meeting record, when a guest or their email domain belongs to a client, or when the text names a client, a contact, a person in a case or a case reference. A client that Stratum does not know cannot be recognised.
- A private event is left out. If you include private events, they show only "Busy".
- Free and declined events are left out unless you include them.
- Guests are never copied, so nobody is invited or emailed. A copy is marked private and has no reminder.
- Each date of a repeating event is copied by itself.

### What happens when something changes
| What happened | What Stratum does |
|---|---|
| The original changed | The copy is changed |
| The original was deleted, or is now left out by your rules | The copy is deleted. You can choose to keep copies of deleted events |
| You changed a copy | Nothing, until you choose **Restore the copy** or **Leave it as it is** |
| You deleted a copy | It stays deleted until you choose **Restore the copy** |
| More than five copies would be deleted at once, or two or more that are over a tenth of all | Nothing is changed. Everything stops, and you decide about the exact list |
| The same meeting is in both calendars | No copy is made |
| A provider cannot be reached | Stratum tries again, less and less often up to once an hour, and tells you once |

An original event is never changed.

### Stop
- **Pause** stops at once. It needs no approval. To go on, do a trial run and approve again.
- **Switch off all changes** stops every change to every calendar.
- **Delete the copies** lists them all and asks for approval. Removing the pair, or disconnecting an account, leaves the copies where they are.

An approval ends after 12 months. Changed rules need a new one, and the old rules stay in force until then. After a backup is restored, everything is switched off and stopped, because what Stratum remembers is as old as the backup.

## Problems
| What you see | What to do |
|---|---|
| "is already in use by another connection on this page" | The same Microsoft address is connected for Teams. Use the personal account, or disconnect the other one first |
| No calendars below an account | It was connected before lists existed. Connect again with Calendar only |
| "No longer listed since" | The calendar was deleted, or is no longer shared with you. Stratum keeps the record and does not treat its events as deleted |
| Status Error on the account | Open **History** for the reason. Approved email is still sent |

## Going back to an earlier version
The earlier version cannot use a personal Microsoft account. If the database itself is taken back, that account is disconnected and the lists of calendars are removed. Connect it again after the next upgrade. Email, Teams and Dropbox are not affected.

Taking the database back also removes the events of every calendar except the main Google one. They are read again after the next upgrade. Meeting records stay, but lose their link to those events. The record of which events are copies is lost as well, together with all synchronisation rules and decisions. Do this only while changing calendars has never been switched on, or after deleting the copies. The fingerprints of permanently removed events are lost, so those events could return. The safest way back is the backup that the upgrade makes.
