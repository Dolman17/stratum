# ADR-0013 Hearings: case folders, scripts and records
Changed on 1 January 2027 by [ADR-0017](0017-which-policy-applied.md): Stratum works out which version of a policy applied.

Asked for by the owner on 30 December 2026. The brief is `Stratum_Hearing_Panel_Claude_Code.md`. [HEARING_PANEL.md](../HEARING_PANEL.md) says how it works.

**It is part of Stratum.** Meetings, sources, transcripts, jobs and the converter are used as they are. There is no new container, and no hosted service.

## Folders
**A case folder is a new record, not a new meaning for an old one.** The folder of a client in Connections shares its documents with every case of that client. That stays. A linked folder belongs to one case, or to a client with a list of cases that may use it.

**A document in a linked folder is not automatically usable.** Every search, question, script, preview and worker asks one place, `register.eligible`, what the case may use now. A worker asks again before it saves, so unlinking a folder stops work that is under way.

**A list of files counts only when it is complete.** Files are marked as removed only after every page was read.

## Evidence
**A reference is fixed when it is made:** the version, the exact words and the place. The model must name a source and copy its words. If the words are not in that source, the statement is dropped. A reference to an older version still opens, and says that it is old.

**Text recognition is Tesseract, inside the isolated converter,** which has no network. Recognised words are marked as such everywhere.

**Outlook `.msg` files are read with olefile,** which is small and only reads. Larger libraries were considered and bring many more packages.

## Preparation
**The chair is confirmed, not guessed.** Only a recorded appointment or the owner's own word counts.

**The time is stored in UTC and counted in real hours.** The database allows one plan for a meeting and one run for each reason, so two schedulers, a restart or a second calendar cannot make a second script.

**The fixed parts are written by people.** Opening, companion, adjournment and closing words come from reviewed text. The model only suggests questions about evidence. A leading question, or a fact that is not in the source, is refused.

**New evidence only suggests.** Every change to a script or an approved record is a proposal.

## Records
**Three separate records:** the transcript, the record made from it, and the private review. Each has its own versions. The private review has its own table, so that no export or draft can include it by mistake.

**The record is made of line numbers, not of new text.** It points to lines of the transcript, so it cannot contain words that nobody said. Every line is in the record, also when it matches no question.

**"No match found" is never "not asked".**

**An outside AI provider is not used,** even when one is chosen for other AI buttons, because this work happens without the owner present to approve the text. *Changed by [ADR-0014](0014-claude-review-of-hearings.md): the owner may now approve one review for one hearing in advance. All other work here still stays on the server.*
