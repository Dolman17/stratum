# Hearings: folders, scripts and records
How Stratum reads a case folder, prepares the chair's script and turns a transcript into a record. The reasons are in [ADR-0013](adr/0013-hearings.md).

Everything here is a draft for you. Stratum never says what the outcome should be, whether somebody is believable, or what sanction fits.

## Link a case folder
1. Connect Dropbox once in Settings, Connections. **Connect: read only** is enough.
2. Open the case, then **Documents**, **Link Dropbox folder**. Choose the account and look through the folders, or type the path.
3. Check what Stratum found, and choose **Link this folder**.

Success looks like this: the folder says **Up to date** with the time of the last complete check, and every file is in the **Document register**.

- **One folder, one case.** A folder that is in use for another case, or that is inside or above one, is refused.
- **Policies and templates** can be linked for a client. Choose there which cases may use them. No other case can.
- **Stratum only reads.** It never changes, moves, deletes or shares anything at Dropbox.
- **Leave out** takes names or patterns below the folder, such as `Old/*`.
- **Pause** stops checking. **Unlink** stops it for good: the documents leave the searches and scripts of the case, and what was already cited can still be opened.
- The folder that is set for a whole client in Connections works exactly as before. It is a separate thing.

## Check that everything was read
The top of the **Document register** says how many documents were read and names each one that was not, with the reason. A script made with gaps says so.

| It says | It means |
|---|---|
| Analysed | Claude or the local model read every part |
| Searchable, not analysed | The text is there and can be searched. The model has not read all of it |
| Read from a scan | The words were recognised in a picture. Check them against the page, which you can show beside the text |
| Failed | It could not be read. The reason is given. **Try again** after you fix it |
| Left out | You left it out |

**Policies:** Stratum works out which version of each policy applied when the events happened, and you do not need to confirm each one.
- It compares the start of each version with the dates in the allegations. The start comes from the text or the file name, such as "July 2026". When the allegations give no dates, Claude or the local model points at the documents that do.
- Copies, and versions that were replaced before the events, are left out of the script. They stay in the register.
- A policy with only one version in the case, and no clear date, is taken to apply. The register and the script say so.
- You are asked only when the dates do not settle it: two different texts with the same date, a change in the month of the events, or only a version from after the events.

Open the line **Stratum compared the dates** to see each reason and date. Nobody has confirmed these, so look at them before the hearing. To decide yourself, choose **Policy** beside the document. What you say counts first. It runs by itself once the documents are read, or when you choose **Compare again**.

**Findings** that the model suggests wait for your decision. Each one shows the passage that it came from. A statement whose words are not in the document is thrown away.

**Recordings** in a folder are never turned into text by themselves. You choose **Transcribe** and say who agreed.

## See how far the AI is
A panel with progress bars appears on the case under **Document register**, and on the hearing under **Prepare**, as soon as the AI has something to do. It stays for about ten minutes after the work has finished.

| It says | It means |
|---|---|
| Reading the documents, 81% | 81% of the text in the case has been read. Long documents count for more, so this differs from the number of documents |
| Now E17, part 3 of 12 | The document being read, and with which AI |
| About 2 hours left at this pace | An estimate from the last parts that were read in this case. It appears after the first part, and covers the reading only |
| A moving bar with no number | The work cannot be measured, such as comparing the policies |
| Waiting | Something else comes first, or the AI is not ready. The reason is given |
| Stopped | Documents are left and nothing is reading them. Choose **Analyse what is left** |

## Confirm that you chair a hearing
A meeting that looks like a hearing appears in **Meetings** under **Are these hearings that you chair?** Choose **Yes, I chair it**, or **Not mine to chair**. Being invited, or being the organiser, is not enough for Stratum to assume it. A recorded appointment as chair of the case is.

Six hours before the start, the script is prepared: folders are checked, new documents are read, and the script is written. A hearing at 10:30 is prepared at 04:30.

- If less than six hours are left, it starts at once.
- If the server was off, it catches up when it starts.
- If the hearing moves, the time moves too. If it is cancelled, preparation stops.
- The same event in two calendars makes one script. Each date of a series is a hearing of its own.
- **Prepare now** does it straight away. **Stop preparing** stops it.
- Meetings from before this release are never prepared unless you ask.

You get a message when the script is ready, or when it needs your attention.

## The script
- The small labels, such as **E3**, open the exact passage in the version that was used.
- A statement that Stratum cannot link to a document says **Not verified. Ask it as an open question**.
- **Edit script** saves a new version. Earlier versions stay.
- New evidence never changes your script. It appears as **suggested changes**, which you accept, change or dismiss.

## The panel
Choose **Open private panel** in the meeting. In the Windows app the panel stays above other windows. In a browser it is a separate small window, which Windows can cover.

**On a large screen** (at least 1880 wide after Windows scaling, such as most 32 inch screens) the panel opens over the right two thirds, with everything in view at once: the case, the script, the documents, wording for difficult moments and your notes. Put the Teams video in the free part on the left. A reference opens above the list of documents, and the script does not move. Make the window wider than 2000 and the notes get a column of their own.

**On a smaller screen,** or when you make the window narrower than 1240, it shows one view at a time. A note that you are writing is kept when you change the size.

The top shows the time now and how long ago the hearing started. That includes breaks. In the small window there are five views below it, and the script keeps its place while you look at another:

| View | What it holds |
|---|---|
| **Script** | What to say and ask. Words to read aloud are in the book typeface, prompts that only you should see are not. The bar at the bottom shows each section and how far you are |
| **Case** | What to check first, the allegations with a way to their questions, who is involved and their **adjustments**, points in the evidence, the chronology and open deadlines |
| **Evidence** | Every document of the case. Find one by its number, name or kind, open a passage that the script uses, or read the whole text |
| **What if** | General wording for a break, new evidence, an objection, a dropped call and similar moments. It is the same for every hearing, is not made by AI and is not legal advice |
| **Notes** | A note that is saved with the time, the parts that you flagged or skipped, bookmarks, your own questions and the live transcript |

- **Points in the evidence** were found by AI. Each says whether you have checked it, and one without a source is marked as unsupported.
- Notes are kept with the meeting, in the same place as its other notes.
- Evidence opens inside the panel. When you close it, you are back at the same place.
- Keys, while the script has the focus: ↓ or N next, ↑ or P previous, E evidence, Esc close, C covered, S skip, F flag. The numbers 1 to 5 choose a view, or go to that part of a large window, wherever the focus is.
- Notes and marks are optional. Nothing is recorded when you choose **Start**: it only keeps the time.
- It works when the AI service is stopped, and keeps showing the open script when the connection drops. Marks made then are saved when it returns, as long as the window stays open.
- Recording is started in the main window, because you must confirm there that people were told. Your shortcuts can pause and stop it. The panel only shows whether it is recording.
- **Windows is asked to hide the panel from screen sharing. That is not guaranteed.** Check with a test share first. In a browser there is no hiding at all.

## The hearing record
Save the transcript anywhere inside the case folder, or upload it. VTT, SRT, DOCX and TXT are read. Stratum recognises a transcript by what is in it, not by its name, and matches it to the hearing by the date, the speakers and the questions. If it is not sure, it asks you. The same transcript is not imported twice, also not in another form.

The record is shown under the script, with the full transcript beside it:

- **By question:** what was asked and answered, in the words of the transcript, with the line numbers.
- **In order:** everything as it happened, also what was not planned.
- **Full transcript.**

**No match found does not mean that a question was not asked.** It means that Stratum did not find it. Gaps, unclear words and unknown speakers are named.

To check it: choose a line number to correct words or a speaker, or **Change** to change what belongs to a question. The original transcript is never changed. A correction makes a new version, and the changes to the record are shown for you to accept.

**Approve record** when it is right. Tick only what may be used for the outcome. **Copy to minutes** makes a draft of the minutes.

**Your private review** is for your own thoughts and possible follow-ups. Only you see it. It is never part of the record, the minutes, an export or an outcome draft. It is found in a request for personal data, because the law may cover it. Decide with advice what to disclose.

## Letting Claude prepare the whole hearing (optional)
This is the fast way for a large case. Claude reads the documents, writes the script and reviews it.

**To turn it on:** set up the Anthropic key, model, prices and budget in Settings, **AI and budget**. Then, in Settings, **Meetings and hearings**, set **Who prepares hearings** to Claude, check the most it may spend on one hearing (£1.00 to begin with), and choose **Save Claude settings**. The monthly budget and the limit for one request in AI and budget apply too. A real client also needs every point in Settings, **Governance sign-off**.

**For each hearing** you enter the names of the person it is about, and confirm. Enter the full name first, then nicknames, a former name and other spellings, separated by commas. Without a name, Claude cannot be approved.

**For a hearing that is already being prepared,** open the meeting and look under Prepare. Enter the names and choose **Approve for this hearing**. If you approved Claude's review of quotations before, the button says **Let Claude prepare this hearing**. Documents that are finished are not read again. The rest go to Claude, and a document that was half read goes on from there. If the local model is in the middle of a document, it reads up to four more parts before Claude takes over.

**What is sent:** the text of the case documents, also about health and other sensitive matters, but no file itself.

**The person's name is never sent.** Each time it occurs it is swapped for a stand-in, `[EMPLOYEE_1]`. Your server keeps the key and puts the name back in what you see. This covers the first or last name alone, initials, "Mr M", file names, addresses, split names and most misspellings. The finished text is searched once more just before it goes, and is not sent if the name is still in it. Words that only look like the name are swapped too, so Claude sometimes sees less than you do.

**What can still slip through:**
- a nickname, former name or relative's name that you did not enter
- a spelling that is far from the name
- a job title, date or event that tells a reader who it is
- the name of somebody else, when Stratum does not know it and it stands alone

So the text is not anonymous. Every request and its exact text is in the **AI workbench**.

**When Claude has to stop,** because the amount is used up, you chose **Withdraw** or Anthropic cannot be reached, your own server goes on, if local AI is on. The meeting says who read what. Matching the transcript, and questions you ask about a case, always use your own server.

**To go back:** set **Who prepares hearings** to My own server.

## Claude's review alone (optional)
This is for when your own server prepares hearings. Your own server is good at small, repeated work: reading each document, finding dates, people and quotations, and matching a transcript. Claude is better at weighing many passages together. So the work is split:

| On your server | By Claude, when you approved it |
|---|---|
| Read every document and scan | Compare accounts across the case |
| Find dates, allegations and quotations | Point out what speaks for the person and could be missed |
| Write the first script | Suggest further questions |
| Match the transcript | Compare the case with the policy wording, and name gaps |

**To turn it on:** set up the Anthropic key, model, prices and budget in Settings, **AI and budget**. Then tick **Offer Claude's review** in Settings, **Meetings and hearings**.

**You approve it when you confirm the hearing,** so it can run overnight. The screen says what this allows before you choose **Yes, I chair it**. You can also confirm without Claude, approve it later, or withdraw it. An approval covers one hearing in one case, up to the amount shown, and ends when the hearing starts. If your appointment made you the chair, nobody pressed a button, so you approve the review on the meeting yourself.

**What is sent:** short quotations with what was found about each, the allegations, and the questions already planned. Never whole files or file names, and never your own words from the script. Findings are sent before you have looked at them, because you may be asleep.

**What is replaced or held back:** names, email addresses, phone numbers and similar details are replaced. Passages that mention health or other sensitive matters stay on your server, unless you allow them in Settings. Both work by looking at the words, so neither is certain. A name that Stratum does not know, written alone, can slip through. The meeting shows the exact text that was prepared.

**What comes back:** questions wait in the Script tab as suggested changes. Other points are shown under Prepare with their sources, and a point without a source is marked as unsupported. Anything that suggests an outcome or judges a person is left out.

**The script never waits for Claude.** If the budget is used up or Anthropic cannot be reached, the script is still there and the meeting says what happened. The same evidence is not sent twice.

## Settings
Settings, **Meetings and hearings**: automatic preparation, the lead time (6 hours), how long to wait for documents (45 minutes), suggestions, transcripts, messages, local AI, and for folders the interval (5 minutes), subfolders and what to leave out.

## Limits
- Reading quality depends on the model. With your own server, time depends on the graphics card, and very long case files can take hours the first time. Unchanged documents are not read again. Link the folder well before the hearing.
- One question to the model covers about 9,000 characters, or 18,000 with Claude. Long documents take several. A part that could not be read is counted and named.
- Scans are read in English only, by Tesseract. Handwriting is mostly not recognised.
- Claude is only used for a hearing that you approved it for. The hearing record always uses your own server.
- Photos in HEIC format, password-protected files and online-only files such as Dropbox Paper are listed as not readable.
- A file at Dropbox has the same size limit as an upload.

## What is kept
Scripts, records, corrections and the private review belong to the case. **Remove permanently** on the case or meeting removes them, unless a legal hold is in place. Exports made earlier and older backups follow the rules in [OPERATIONS.md](OPERATIONS.md).

The audit log says who did what and when. It holds no text from documents or transcripts.

## If something goes wrong
| What you see | What to do |
|---|---|
| Needs a new sign-in | Reconnect Dropbox in Settings, Connections. Nothing is lost |
| The folder was moved or cannot be found | Choose **Change** and pick it again |
| Not up to date for a long time | **Sync now**. If that fails, Settings, Jobs gives the reason |
| Documents stay "Searchable, not analysed" | The local model is not ready: `infra/stratum.sh logs ollama`. It goes on by itself afterwards. With Claude, the meeting says under Claude why it stopped |
| Script ready, with gaps | Open the register. Fix or leave out what it names, then **Prepare again** |
| A transcript waits for a choice | Case, Documents, **Hearing transcripts**: choose the hearing |

## For the server
**What is new:** the database update `0008`, which only adds tables and columns, and Tesseract with its English data inside the converter image. There is no new container, port, volume or outside service. Dropbox needs no new permission: `account_info.read`, `files.metadata.read` and `files.content.read`.

Letting Claude prepare hearings adds the database update `0010`, which adds two empty columns. Nothing is sent until you choose it in Settings and approve a hearing. Comparing policies adds the update `0011`, with one empty column.

**Order:** the server first, then the Windows app, because the app contains the screens. Use the usual upgrade in [OPERATIONS.md](OPERATIONS.md). It makes a backup and updates the database before the new version starts.

**Check afterwards:** work through "Hearings" in [LIVE_CHECKLIST.md](LIVE_CHECKLIST.md).

**Going back:** `infra/stratum.sh rollback` starts the older version. That version ignores the new tables, so nothing is lost and the data is there again after the next upgrade. Taking the database itself back to `0007` deletes folder links, registers, findings, scripts, records and private reviews. Do that only by restoring the backup that the upgrade made.

## The walkthrough with made-up data
It runs one hearing from the folder to the approved record, against the real API, worker, scheduler and screens. Dropbox and the local model are simulated by `tests/hearing/pretend.py`.
```bash
npm run build
```
```bash
SHOTS=/tmp/hearing npx playwright test -c tests/hearing/playwright.config.ts
```
Success is "13 passed", and the pictures in `/tmp/hearing`. It needs PostgreSQL and Redis on this computer, Tesseract, and the Python environment from `uv sync`. It makes its own database, `stratum_hearing`.
