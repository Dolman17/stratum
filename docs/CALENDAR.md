# Calendar
How Stratum works with your calendars. The design and its reasons are in [ADR-0012](adr/0012-calendar-synchronisation.md).

## What works now
- A personal Microsoft account, such as Outlook.com or Microsoft 365 Family, connects through its own application. Microsoft Teams is not affected.
- A Google account can connect with **Calendar only**, without giving access to its email.
- Settings, Connections lists the calendars of each account. The list is refreshed every six hours, and when you choose **Synchronise now**.
- The main Google calendar is read, as before. Any other calendar, Google or Microsoft, is read only after you choose **Read** beside it.
- Events that you declined are left out of My Day and Meetings. A meeting that is in two calendars is shown once.

**Built, but switched off:** creating, changing and deleting events. No screen or setting switches it on yet, and Stratum does not ask Google or Microsoft for permission to do it. It has been tested only with simulated calendars.

**Not built yet:** the Calendar screen, and synchronisation between calendars.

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

**Permanently removed events.** When you permanently remove a meeting record, its calendar entry goes from every calendar in Stratum and does not come back. The event itself stays in your Google or Microsoft calendar. Delete it there too.

## How a change is made
This describes the part that is switched off.

1. You see the exact change first: the account, the calendar, what is there now, what it becomes, and every guest who is emailed. Your approval covers that change only, and works once.
2. Stratum looks at the event again just before it writes. If the event has changed since you saw it, nothing is written.
3. If the reply is lost, Stratum looks for the result before it tries again, so that no event is made twice. If it still cannot tell, it says so and lets you check again.

Even when it is switched on, Stratum refuses:
- a calendar that is not marked as a test calendar
- a calendar that belongs to someone else, even if they let you edit it
- a meeting that someone else organises
- a new description for a Microsoft event with an online meeting, because that would remove the link

In a repeating event, only the chosen date changes. Google is told whether to email guests. Microsoft decides for itself, so expect it to email them.

Stratum puts a hidden label on each event that it makes. This is how it finds the event after a lost reply, and how it keeps its own copies out of My Day and Meetings.

## Problems
| What you see | What to do |
|---|---|
| "is already in use by another connection on this page" | The same Microsoft address is connected for Teams. Use the personal account, or disconnect the other one first |
| No calendars below an account | It was connected before lists existed. Connect again with Calendar only |
| "No longer listed since" | The calendar was deleted, or is no longer shared with you. Stratum keeps the record and does not treat its events as deleted |
| Status Error on the account | Open **History** for the reason. Approved email is still sent |

## Going back to an earlier version
The earlier version cannot use a personal Microsoft account. If the database itself is taken back, that account is disconnected and the lists of calendars are removed. Connect it again after the next upgrade. Email, Teams and Dropbox are not affected.

Taking the database back also removes the events of every calendar except the main Google one. They are read again after the next upgrade. Meeting records stay, but lose their link to those events. The record of which events are copies is lost as well, so do this only while changing calendars has never been switched on. The fingerprints of permanently removed events are lost, so those events could return. The safest way back is the backup that the upgrade makes.
