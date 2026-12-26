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

## Local AI
- [ ] Every enabled model benchmarked on this server; results in BENCHMARKS.md
- [ ] With the graphics card: `nvidia-smi` works in `worker-gpu`; transcription uses INT8; no out-of-memory error at the chosen context size
- [ ] Another program using the card: Stratum waits instead of failing
- [ ] Live transcription delay in a test meeting: ______ seconds

## Google
- [ ] Connect, disconnect and reconnect; the granted scopes are the ones asked for
- [ ] First sync, then a new message appears with its attachments; running it again adds no duplicates
- [ ] A reply is sent only after approval, once, into the right thread
- [ ] A calendar change and a cancellation arrive; a recurring series keeps one record for each date

## Dropbox
- [ ] Only mapped folders are read
- [ ] An edit makes a new version; a rename keeps the record; a deletion keeps the evidence and marks it
- [ ] Publishing never replaces an existing file

## Microsoft Teams
- [ ] Transcript from a meeting that you organised, with administrator consent
- [ ] A client-hosted meeting: the refusal is explained and manual import works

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
