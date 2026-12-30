# Operating Stratum
For the person who runs the server. Every command starts in the folder that holds `compose.yml`.

Do not enter real client data until every gate in Settings, Governance is confirmed.

## What runs, and where data is

| Service | Purpose | Memory limit |
|---|---|---|
| web | Screens, and the way in to the API. The only open port: `127.0.0.1:8480` | 128 MB |
| api | Sign-in, records, approvals | 1 GB |
| worker | File processing, sync, research, reports, backups. Two jobs at once | 2.5 GB |
| worker-gpu | Transcription and local AI. One job at a time | 5 GB |
| scheduler | Starts timed work. Only one can be active | 512 MB |
| converter | Opens untrusted files. No database, no keys, no network route out | 1.5 GB |
| db, redis | PostgreSQL 16 with pgvector, and the wake-up queue. No open ports | 3 GB, 256 MB |
| clamav | Malware scanning | 3 GB |
| ollama | Local language models (optional) | 10 GB |

Limits are ceilings, not reservations. At rest, without models, the stack used about 1.6 GB in testing.

| Data | Place |
|---|---|
| Records and search index | Docker volume `stratum_database` |
| Files and recordings, each encrypted | Docker volume `stratum_files` |
| Backups | `STRATUM_BACKUP_PATH` and `STRATUM_OFFHOST_PATH` |
| Keys and passwords | `infra/secrets`, readable only by you |
| Transcription models | `STRATUM_WHISPER_PATH` |

## Install

You need Ubuntu, Docker with the Compose plugin, and Tailscale. Your user must be in the `docker` group. Turn on full-disk encryption for the server: file contents are encrypted by Stratum, but the database is not.

Look first. This changes nothing, and it reports a full disk, a used port or an unsuitable graphics driver:
```bash
infra/stratum.sh check
```
Make `.env` and the secret files:
```bash
infra/stratum.sh setup
```
Now copy `infra/secrets/master_key` to a safe place away from this server, such as a password manager. **Without that key nobody can open the files or the backups, including you.** Then check `STRATUM_PUBLIC_URL` in `.env`.

Build, start and wait until it is ready:
```bash
infra/stratum.sh up
```
Create your account. You choose the password at the prompt:
```bash
infra/stratum.sh owner "you@example.com" "Your Name"
```
Give your own devices HTTPS access through Tailscale. First look at what Tailscale Serve already does on this server, so that you do not replace it:
```bash
tailscale serve status
```
```bash
tailscale serve --bg --https=443 http://127.0.0.1:8480
```
If port 443 is taken, use `--https=8443` and add `:8443` to `STRATUM_PUBLIC_URL`. Do not use Tailscale Funnel, which makes the address public.

Open the address, sign in, and set up two-step sign-in. Keep the recovery codes.

To look around with invented cases first:
```bash
docker compose exec api stratum demo --email you@example.com
```

## Local AI

Everything here is in **Settings, AI and budget**. No terminal is needed.
1. Beside a model, choose Edit, read its licence and accept it.
2. Choose **Download**. Start with `qwen2.5:7b` for answers, `bge-m3` for search and `small` for speech (about 6 GB together). Progress is shown on the page, and you can leave it.
3. Edit the model again and allow it. For speech, "Use first" chooses which model transcribes.
4. For speech, add a test recording: at least two minutes of your own voice reading made-up text.
5. Choose **Measure**. Live transcription stays off until this shows that the server keeps up. Record the results in [BENCHMARKS.md](BENCHMARKS.md).

The server gets models from ollama.com's registry and huggingface.co. Nothing about you or your clients is sent. `infra/stratum.sh models small qwen2.5:7b` does the same downloads from a terminal.

### Use the Ollama that you already have
In Settings, AI and budget, choose **Change address** beside Local model and enter where it runs. On this same server that is `http://host.docker.internal:11434`. Stratum accepts only addresses on your own network or tailnet, because client text goes there without a separate approval. To stop the copy of Ollama that came with Stratum, set `COMPOSE_PROFILES=` (empty) in `.env`. Ollama must listen on Docker's bridge address as well as `127.0.0.1`. Set `OLLAMA_NO_CLOUD=1` for it too. Stratum refuses models that run on ollama.com, but this setting also stops Ollama from contacting that site. Stratum takes turns only with itself: when another program is using the graphics card, Stratum notices and waits.

### The graphics card
1. For a GTX 10-series card such as the 1080, keep NVIDIA driver branch 580 or older. Later branches have dropped it. Hold the package so that an update cannot replace it.
2. Install the NVIDIA Container Toolkit.
3. Run `infra/stratum.sh gpu on`. It checks that Stratum can see the card, and goes back to the processor if not. `infra/stratum.sh gpu off` stops using it.
4. Run the benchmarks again, and read the test transcript before you rely on the card for a real meeting.

This changes only `STRATUM_GPU` in `.env`. Do not edit `COMPOSE_FILE` for the card: a server that keeps its data on another disk names its own file there. With 4 GB, as on a GTX 1650, use it for speech and search. GTX 16-series cards use INT8 with FP32, because their FP16 can give wrong text.

The image uses CUDA 12. Do not move it to CUDA 13. Without the card everything still works, more slowly.

## Connect other services
Everything here is in the app, in a browser or on Windows. Only the owner can do it.

**Google, Dropbox, Microsoft Teams and a personal Microsoft calendar: Settings, Connections.**
1. Choose **Set up**. The page lists each step on the provider's site, with links, and the return address to copy.
2. Paste the client ID and secret, and save.
3. Choose **Connect**. The Windows app opens your normal browser, because Google does not allow sign-in inside an app's own window. Approve there, then go back to Stratum. The page updates by itself.

Permissions that Stratum asks for:

| Service | Reading | Only if you choose it |
|---|---|---|
| Google | `gmail.readonly`, `calendar.events.readonly` | `gmail.send` |
| Google, calendar only | `calendar.events.readonly`, `calendar.calendarlist.readonly` | |
| Dropbox | `account_info.read`, `files.metadata.read`, `files.content.read` | `files.content.write` |
| Microsoft | `offline_access`, `User.Read`, `OnlineMeetings.Read`, `OnlineMeetingTranscript.Read.All` (needs an administrator) | |
| Microsoft calendar (personal) | `offline_access`, `User.Read`, `Calendars.Read` | |

- While a Google app is in testing, Google ends access after seven days and you connect again. Publishing the app avoids this.
- Permission to change calendars (`calendar.events.owned` and `Calendars.ReadWrite`) is offered only after you choose **Allow test calendars** in Settings, Calendar sync.
- For calendars, see [CALENDAR.md](CALENDAR.md).
- For Dropbox, then map each client's folder on the client's page, or link a folder to one case ([HEARING_PANEL.md](HEARING_PANEL.md)). Stratum reads nothing outside those folders.
- When a client hosts a Teams meeting, their settings usually refuse you. Stratum says so, and you import the transcript or your own recording.
- If you change to a different application, connect your account again.

**Anthropic or OpenAI (optional): Settings, AI and budget.** Choose **Add key**. Stratum asks the provider whether the key works, which sends no client text and costs nothing, and then saves it. Nothing else is sent until you approve the exact text, each time, and set a monthly limit. Without a key you can still copy approved text to a service by hand.

To make every AI button use that provider, for example until the server has a graphics card:

1. Under Models, add the provider's model with its prices in pounds, accept its terms and allow it. The context length is a limit: Stratum refuses longer requests.
2. Choose **Change AI and budget**. Set the budget, allow the provider, confirm its terms, and set **AI for new requests** to it.

You still approve the exact text of each request. Only the owner's requests go outside. Search and transcription stay on this server. To go back, set **AI for new requests** to the local model.

A Claude model may write up to 20,000 tokens, which includes its thinking. The answer is kept shorter, down to 8,000, when 20,000 would cost more than your limit for one request or a tenth of what is left for the month. The limit is set from the estimate that you approved, so raising a budget later does not make a waiting request dearer. An OpenAI model may write up to 8,000.

**How secrets are kept.** They are encrypted with the master key, in the database and so in backups. They can be replaced or removed, but no page or address ever shows them again. The audit log records each change without the secret.

**Settings made earlier in files** (`STRATUM_GOOGLE_CLIENT_ID` in `.env`, `infra/secrets/google_client_secret` and the others) still work. A value entered in the app is used instead, and Remove goes back to the file.

Work through [LIVE_CHECKLIST.md](LIVE_CHECKLIST.md) before you rely on a connection.

### What still needs the server
Installing and upgrading Stratum, its web address and Tailscale, the master key, the folder for backups, and the graphics card. These decide how the server itself runs, so the app cannot change them.

## Everyday commands
```bash
infra/stratum.sh status
```
```bash
infra/stratum.sh logs worker
```
```bash
infra/stratum.sh backup
```
```bash
infra/stratum.sh verify
```
```bash
infra/stratum.sh stop
```
`verify` compares every stored file with its recorded checksum and checks the audit trail. `stop` keeps all data. Nothing here deletes a volume. Never run `docker compose down -v`: it deletes everything.

To see the settings that Docker will use, or to update the database by hand:
```bash
docker compose config
```
```bash
docker compose run --rm migrate
```

## Database connections and health
Open Settings, System health. It shows each process's connections, each service, a history and incidents. The figures come from the processes themselves every 15 seconds. When PostgreSQL is down and you cannot sign in, this shows the same on the server:
```bash
docker compose exec api stratum health
```
This shows how PostgreSQL sees its connections. It shows no query and changes nothing:
```bash
docker compose exec db psql -U postgres -d stratum -c "select application_name, state, count(*), max(now() - state_change) as longest from pg_stat_activity where datname = 'stratum' group by 1, 2 order by 1, 2"
```
This shows the lines about overload, incidents and recovery. The reference on an incident is in them:
```bash
docker compose logs --since 24h api worker worker-gpu scheduler | grep -E '"stratum.(pool|health)"|"status": 503'
```

**What the states mean.** Elevated is from 60% of the connections, high from 85%. Exhausted means that all were in use or a request gave up waiting. A short burst is normal. If it stays high or incidents return, open the details of that process: a long "Longest in use now" points to something slow, and a rising "Second one taken by the same request" is a fault in Stratum to report.

**If the API is unhealthy.** Docker does not restart a container for being unhealthy, only when it stops. The API recovers by itself when PostgreSQL or Redis returns. If `docker compose ps` still shows it as unhealthy after five minutes, keep the evidence first, then restart only the API. No data is lost, and unfinished requests can be sent again:
```bash
docker compose logs --since 2h api > ~/stratum-api-$(date +%F-%H%M).log
```
```bash
docker compose restart api
```

**Settings.** The defaults fit this server. To change one, add it to `.env` and run `infra/stratum.sh up`.

| Setting | Default | |
|---|---|---|
| `STRATUM_DATABASE_POOL_SIZE`, `STRATUM_DATABASE_MAX_OVERFLOW` | 8, 8 | Connections kept, and extra when busy, for each process |
| `STRATUM_DATABASE_POOL_TIMEOUT_SECONDS` | 5 | Wait for a free one before answering 503 |
| `STRATUM_DATABASE_CONNECT_TIMEOUT_SECONDS` | 5 | Wait for PostgreSQL to accept a new one |
| `STRATUM_DATABASE_STATEMENT_TIMEOUT_SECONDS` | 60 | Longest query of a request. Jobs have no limit. 0 is none |
| `STRATUM_DATABASE_IDLE_TRANSACTION_SECONDS` | 120 | Longest idle transaction of a request. 0 is none |
| `STRATUM_DATABASE_SLOW_HOLD_SECONDS` | 10 | Longer use of a connection is logged |
| `STRATUM_POOL_ELEVATED_PERCENT`, `STRATUM_POOL_HIGH_PERCENT` | 60, 85 | Limits for the states |
| `STRATUM_MONITOR_INTERVAL_SECONDS` | 15 | How often each process reports |

**Do the sum before raising the pool.** PostgreSQL allows 120, and keeps 3 of them for itself. At most, the API uses 16 and one for its check, each CPU worker process 16 (there are two), the GPU worker 16, and the scheduler 16 and one for its lock: 82. Every further CPU worker adds up to 16.

## Backups
A backup runs every night. It holds an encrypted copy of the database and the files, which are already encrypted. Each week Stratum restores the newest one into a temporary database and compares it. Proposed targets are to lose at most 24 hours of work and to be running again within 4 hours. Time a real restore on your own server before you rely on the second.

**Keep a copy away from this server.** Mount another device at `STRATUM_OFFHOST_PATH` and uncomment `STRATUM_OFFHOST_BACKUP_DIR` in `.env`. Settings, Backups warns you until this is done.

**Or keep copies on your Windows computer.** The Windows app reminds you each day, downloads a fresh backup through the same HTTPS address, and checks it. Set it up as in [DESKTOP.md](DESKTOP.md). It opens no new port and needs no server setting. On the server these backups end in `-computer.tar`. The newest 3 are kept, beside the 14 scheduled ones, which they never replace. Allow disk space for three more backups.

### Restore
A restore never writes over existing data. It builds a second copy beside the first.
1. In a new folder, check out the version of Stratum that made the backup.
2. Copy `.env` and `infra/secrets` into it. The master key must be the one that was in use for the backup.
3. In `.env`, choose a new `STRATUM_PROJECT` and `STRATUM_PORT`.
4. Copy the backup into the backup folder, then run:
```bash
infra/stratum.sh restore backups/stratum-20260101T020000Z.tar
```
5. Sign in on the new port and check your newest records. Then point Tailscale Serve at the new port.

### Restore from a backup on a Windows computer
The files in `Documents\Stratum\Backups` are the server's own encrypted backups, unchanged, so the steps above work for them.
1. In the Windows app, open Settings, Backups and choose **Check** beside the file. If the app is lost too, compare the file with the hash in the audit log, if you still have it: `Get-FileHash <file>` in PowerShell.
2. Prepare the new folder on the Ubuntu server as in steps 1 to 3 above. If the old server is gone, get the code on the new one, put your saved master key in `infra/secrets/master_key`, and run `infra/stratum.sh setup`, which keeps that key and makes the rest. Do not run `up` yet: restore needs an empty project. If you ever changed the key, also fill in `retired_keys` and `STRATUM_MASTER_KEY_ID` as under Keys.
3. On the Windows computer, in PowerShell, send the file to the server over Tailscale. Use your own file and server name:
```powershell
tailscale file cp "$HOME\Documents\Stratum\Backups\stratum-20260101T090000Z-computer.tar" stratum:
```
4. On the server, receive it into the backup folder:
```bash
sudo tailscale file get backups/
```
```bash
sudo chown "$(id -u):$(id -g)" backups/stratum-*.tar
```
5. Restore it:
```bash
infra/stratum.sh restore backups/stratum-20260101T090000Z-computer.tar
```
Restore opens the file with the master key and checks every evidence file and the audit log. If the key is wrong or the file is damaged, it stops and says so.

## Remove a record permanently
Only the owner can do this, and it cannot be undone.
- **A whole matter:** close it, then choose **Remove permanently** beside its details.
- **One record:** archive it, then choose **Remove permanently** in Settings, Archived records.
- **Everything that is due:** Settings, Retention and holds, **Check what is due**.

Each one lists what would go and what would stay, and nothing is removed until you approve it. A legal hold stops it.

Removed records can still be in three places:
- **Backups.** The server keeps 14 nightly backups and 3 made for a computer. Copies on your computer stay for as long as you set in the Windows app. If you restore an older backup, remove the record again.
- **Replies kept for repeated requests.** These are deleted after two days.
- **Gmail, Dropbox and Teams.** Stratum removes only its own copy. Delete the originals there.

## Find a person's data
Settings, Retention and holds, **Find a person's data**. Enter every name, nickname, set of initials and email address. Read the results and the list under **Check these yourself** before you disclose anything, and search Gmail and Dropbox too.

## Upgrade and go back
```bash
git pull
```
```bash
infra/stratum.sh upgrade
```
This makes a backup, builds, updates the database and checks health. If the new version does not become ready, the old one is started again. To go back later:
```bash
infra/stratum.sh rollback
```
If the older version cannot use the newer database, restore the backup that the upgrade made.

## Keys
**Change the master key** when someone may have seen it, or once a year. Files keep working because each remembers its key.
1. Make a new key: `docker compose exec api stratum generate-key`
2. Add the old one to `infra/secrets/retired_keys` as `k1:<old key>`, separated by commas if there are several.
3. Put the new one in `infra/secrets/master_key` and set `STRATUM_MASTER_KEY_ID=k2` in `.env`.
4. Run `docker compose up -d --force-recreate`, then `infra/stratum.sh verify`.
5. Store both keys away from the server. Older files and backups still need the old one.

**If the master key is lost**, and no copy exists, files and backups cannot be opened. The database records can still be read. There is no way round this.

**If you lose your authenticator**, use a recovery code. If those are gone too:
```bash
docker compose exec api stratum reset-owner --email you@example.com
```
This asks for a new password, clears two-step sign-in and ends every session. The audit trail records it.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Low disk space" and new files refused | Free space or move backups. Nothing already stored is lost |
| A job marked "Stopped after repeated failures" | Settings, Jobs shows the reason. Fix it, then press Retry |
| Local AI not reachable | `infra/stratum.sh logs ollama`. Everything except AI keeps working, and keyword search still works |
| Files wait for scanning | ClamAV downloads its signatures on first start, which takes some minutes: `infra/stratum.sh logs clamav` |
| A connection says it needs attention | Reconnect it in Settings, Connections |

### A possible breach
1. Cut off access: `tailscale serve reset` closes the address, which also removes other Serve settings on this server. Or stop only Stratum with `infra/stratum.sh stop`.
2. Keep evidence. Do not delete anything. Copy the Docker logs, and export the audit trail from Settings, Audit.
3. Run `infra/stratum.sh verify` to see whether files or the audit trail were changed.
4. End sessions with `reset-owner`. Remove Stratum's access at Google, Dropbox and Microsoft. Replace the secrets and the master key.
5. Decide whether to report. Under UK GDPR, a personal data breach that is likely to put people at risk goes to the ICO within 72 hours of your becoming aware of it. Where you act for a client, tell the client without undue delay. Take advice: this is not legal advice.
6. Write down what happened, what you decided and why.

## Checks for a new installation
From a development checkout, `python tests/install.py <folder>` signs in, converts a file, restarts, backs up and restores into a second project. Use it on a throwaway project only, because it creates its own owner.
