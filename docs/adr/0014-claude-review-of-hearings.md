# ADR-0014 Claude's review of a hearing, approved with the hearing
Widened on 31 December 2026 by [ADR-0015](0015-claude-prepares-hearings.md): the owner can also let Claude read the documents and write the script.

Asked for by the owner on 30 December 2026: split the analysis between the local model and Claude, and let confirming the hearing be the approval, because preparation may run in the early hours. It changes one point of [ADR-0013](0013-hearings.md) and adds an exception to [ADR-0006](0006-approvals.md).

**The approval is for terms, not for a text.** Nobody can read the exact text at four in the morning. The owner approves which hearing and case, which provider, what kind of text, whether sensitive passages are included, and the most it may cost. These terms are stored with their hash, and every run compares itself with them. Wider settings later do not widen an approval that was given.

**It is an explicit act.** The screen states the terms beside the button. The API only records an approval when it is asked for one, so an older app, or a chair known from an appointment, never gives it silently. The feature is off until the owner turns it on.

**The local model reads first.** Claude gets quotations that were already checked against the documents, never files. This sends less, costs less, and lets each point be traced to its source. Findings that nobody has reviewed yet are included, because a review that runs overnight would otherwise have nothing to read. What the chair dismissed is not.

**Stricter than a request that a person looks at.** Whatever merely looks like a name is replaced, and passages with words about health and other sensitive matters stay on the server by default. Both can miss something. The exact text is kept for the owner to check afterwards.

**The answer is checked against what was sent, before names are put back.** Questions pass the same rules as those of the local model and become suggested changes. Outcomes, verdicts on people and recommendations are left out. Points without a source are marked.

**It comes after the script, and is tried once.** A failure, an empty budget or a slow answer never holds up a hearing. An interrupted request is not repeated by itself, because it may already have been charged.

**Not chosen:** sending whole documents, which would disclose far more; and an approval for all hearings at once, which nobody would be able to foresee.
