# Calendar
How Stratum works with your calendars. The design and its reasons are in [ADR-0012](adr/0012-calendar-synchronisation.md).

## What works now
- A personal Microsoft account, such as Outlook.com or Microsoft 365 Family, connects through its own application. Microsoft Teams is not affected.
- A Google account can connect with **Calendar only**, without giving access to its email.
- Settings, Connections lists the calendars of each account. The list is refreshed every six hours, and when you choose **Synchronise now**.
- The main Google calendar is read, as before.

**Not built yet:** reading Microsoft events, the Calendar screen, and synchronisation between calendars. Stratum has no permission to change any calendar.

## Connect a personal Microsoft account
1. In **Settings, Connections**, beside Microsoft calendar (personal), choose **Set up** and follow the steps. The application must accept personal Microsoft accounts.
2. Enter the last day of the client secret. Stratum reminds you 30 days and 7 days before. When it ends, the connection stops until you save a new one.
3. Choose **Connect: calendar only** and sign in with the personal account.

The account shows Connected, and its calendars appear below it.

## Connect Google for the calendar only
Google must already be set up. Choose **Connect: calendar only**. If the account is also used for email, both keep working.

In Google Cloud, publish the application. While it is in testing, Google ends access every seven days.

## Problems
| What you see | What to do |
|---|---|
| "is already in use by another connection on this page" | The same Microsoft address is connected for Teams. Use the personal account, or disconnect the other one first |
| No calendars below an account | It was connected before lists existed. Connect again with Calendar only |
| "No longer listed since" | The calendar was deleted, or is no longer shared with you. Stratum keeps the record and does not treat its events as deleted |
| Status Error on the account | Open **History** for the reason. Approved email is still sent |

## Going back to an earlier version
The earlier version cannot use a personal Microsoft account. If the database itself is taken back, that account is disconnected and the lists of calendars are removed. Connect it again after the next upgrade. Email, Teams and Dropbox are not affected.
