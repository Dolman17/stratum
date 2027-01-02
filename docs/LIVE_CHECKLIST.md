# Live checks
Automated tests use recorded or simulated provider answers. Nothing below has been run against a real account or the target server, except where it says so. Tick an item only after you have seen it work, and add the date. Use synthetic data.

## Server
- [ ] `infra/stratum.sh check` on the target server: OS, disk, memory, driver, Tailscale, existing Ollama
- [ ] Other Docker stacks unchanged after installation (compare `docker ps` and `docker volume ls` before and after)
- [ ] Stratum opens from another Tailscale device, and does not open from the public internet
- [ ] Everything returns after a server restart
- [ ] ClamAV healthy, and the harmless EICAR test file is quarantined
- [ ] Restore of a real backup, timed: ______ (target 4 hours)
- [ ] Off-server backup copy present, and opened with the key from its safe place

### After the stability and reliability release
Before: a backup made today, `sudo /usr/local/sbin/stratum-storage-check` passes, `docker compose ps` is healthy, and the files in `~/stratum-diagnostics` are left as they are.
- [ ] `infra/stratum.sh upgrade` finished, and all containers are healthy
- [ ] Settings, System health: every process reports, every service that you use is working, and no incident stays open
- [ ] The Windows app is on version 1.3.0. Update every computer: version 1.2.0 still sends overlapping requests, which the server now copes with
- [ ] After 1 hour, 24 hours and 7 days: no incident "Every database connection was in use", nobody gave up waiting, and "Second one taken by the same request" is 0 for the API
- [ ] `docker inspect -f '{{.State.Health.Status}} {{.State.Health.FailingStreak}} {{.RestartCount}}' $(docker compose ps -q api)` shows healthy, 0 and 0
- [ ] Cases, a file preview, an AI request, Connections and a backup work as before

## Local AI
- [ ] Every enabled model benchmarked on this server; results in BENCHMARKS.md
- [ ] With the graphics card: `nvidia-smi` works in `worker-gpu`; transcription uses INT8; no out-of-memory error at the chosen context size
- [ ] Another program using the card: Stratum waits instead of failing
- [ ] Live transcription delay in a test meeting: ______ seconds

## Google
- [ ] Connect, disconnect and reconnect; the granted scopes are the ones asked for
- [ ] First sync, then a new message appears with its attachments; running it again adds no duplicates
- [ ] A reply to a thread that is already in a matter puts it back under **To assess** in Intake
- [ ] A reply is sent only after approval, once, into the right thread
- [ ] A calendar change and a cancellation arrive; a recurring series keeps one record for each date

## Dropbox
- [ ] Only mapped folders are read
- [ ] An edit makes a new version; a rename keeps the record; a deletion keeps the evidence and marks it
- [ ] Publishing never replaces an existing file

## Hearings
Use a made-up case and a test folder in Dropbox. The steps are in [HEARING_PANEL.md](HEARING_PANEL.md).
- [ ] After the upgrade, clients, matters, meetings and the older Dropbox folders are as they were
- [ ] A test folder with folders inside is linked, and the number of files matches Dropbox
- [ ] A Word file, a PDF, a scan, a spreadsheet and an Outlook message are each read. What cannot be read is named
- [ ] **Sync now** a second time adds nothing. An edited file becomes version 2, and a deleted one is marked
- [ ] A file of another case is never found from this case
- [ ] A hearing is confirmed, and its script appears by itself six hours before. Note how long it took
- [ ] Five references open the right passage. Findings make sense, and note what the model missed
- [ ] The panel stays readable after `docker compose stop ollama`. Start it again with `docker compose start ollama`
- [ ] A Teams transcript saved in a folder inside the case folder becomes a record, and the answers are under the right questions
- [ ] On Windows: the panel stays above Teams, evidence opens inside it, keys work, and closing and opening it returns to the same place
- [ ] In the panel, Case, Evidence, What if and Notes match the made-up case, and a note shows up in the meeting
- [ ] On Windows, on the large screen: the panel opens over the right two thirds with everything in view, clear of the taskbar, and Teams fits on the left
- [ ] On Windows: a test share shows whether the panel is hidden. Do not rely on it
- [ ] With Claude switched on, a made-up hearing is confirmed in the evening and reviewed by itself. Read the exact text that was prepared: no real name, contact detail or file name is in it
- [ ] The points and questions from Claude are useful, each source opens, and the cost matches the Anthropic console
- [ ] With Claude's review alone, a made-up passage about health is held back and counted
- [ ] After **Withdraw**, preparing again sends nothing
- [ ] With **Who prepares hearings** set to Claude, a made-up hearing is read, written and reviewed. Note the time and the cost, and compare the cost with the Anthropic console
- [ ] In the AI workbench, search the exact text of ten of those requests for the person's first name, last name and nickname. None is there
- [ ] In a made-up case with two versions and a copy of one policy, the register names the version that applied, gives the right reason, and the script quotes only that one
- [ ] Quotations in the script show the real name, and each opens the right passage
- [ ] After **Analyse what is left** the progress bar appears by itself and moves. Compare its estimate with the real time

## Microsoft Teams
- [ ] Transcript from a meeting that you organised, with administrator consent
- [ ] A client-hosted meeting: the refusal is explained and manual import works

## Calendar accounts
These checks only read. Nothing is written to any calendar.
- [ ] A personal Microsoft account connects through its own application, and Microsoft Teams stays connected
- [ ] A Google account connects with Calendar only, and Stratum never asks for its email
- [ ] An account that already reads email still reads and sends email after Calendar only is connected for it
- [ ] The calendars listed for each account match the provider's own list, including shared ones
- [ ] **Read** on a Microsoft test calendar: a single event, a weekly series with one moved date, and an all-day event arrive with the right London times
- [ ] An event deleted at each provider becomes cancelled in Stratum
- [ ] The Calendar screen shows a week with the same events and London times as Google Calendar and Outlook, each once
- [ ] An event moved to another Microsoft calendar keeps its ID

### Changing test calendars (Stage 6, only after the owner approves it)
Until then, changing calendars is switched off, and nothing here can be tried.
- [ ] Each provider creates, changes and deletes a made-up event, and the calendar app shows the same
- [ ] Microsoft makes one event when the same transaction ID is sent twice, and finds an event by its label
- [ ] An all-day event keeps its dates at Microsoft, also across a clock change
- [ ] Moving one date of a series leaves the others alone
- [ ] Google emails a guest only for an approved change. Note when Microsoft does
- [ ] A trial run writes nothing, and its list matches both calendars
- [ ] After approval, copies appear in both directions within a few minutes, and none comes back
- [ ] A moved, a cancelled and a hand-edited event, and a deleted copy, each do what CALENDAR.md says
- [ ] Synchronisation runs for more than seven days without a new sign-in
- [ ] **Stop reading** hides the events, and Read brings them back
- [ ] The next day, both accounts are still connected

## Outside AI
- [ ] Anthropic, and OpenAI: approved text only; actual cost recorded; the monthly limit stops a request
- [ ] The provider's data-use and retention terms read and recorded in Settings, Governance

## Law
- [x] legislation.gov.uk: sections, a regulation, a chapter of 40 sections and a missing page retrieved by the app's own code from the build machine, 26 December 2026
- [ ] GOV.UK, Acas, EHRC and National Archives case law: not reachable from the build machine
- [ ] Each legal source retrieved from its official address, or marked as not retrieved
- [ ] Statutory rates entered from GOV.UK and verified by you. None are supplied

## Windows
- [ ] The list in DESKTOP.md

## Before real client data
- [ ] Data protection impact assessment, client terms on AI and recording, retention rules, incident plan
- [ ] Letter and report templates approved by you
- [ ] Every gate in Settings, Governance confirmed
