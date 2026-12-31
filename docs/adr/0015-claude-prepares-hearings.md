# ADR-0015 Claude prepares a hearing from start to finish
Asked for by the owner on 31 December 2026, because the model on the server took hours for a large case: "update the app to use claude fully for now". It widens [ADR-0014](0014-claude-review-of-hearings.md). That way of working stays available, and so does preparing everything on the server.

**One setting, one approval.** The owner chooses in Settings who prepares hearings. With Claude, confirming a hearing approves the whole of it: reading the documents of that case, writing the script and the review, with one limit for all of it (£1.00 unless changed). An approval that was given for quotations only stays what it was. Reading starts again with Claude only after a new approval that names this.

**All the text goes, the name does not.** The owner decided that sensitive passages are sent too, and that the name of the person the hearing is about is never sent. A passage is not held back because of the name. The name is replaced by a stand-in such as `[EMPLOYEE_1]`, the key stays on the server, and the name is put back in what the owner sees. Claude cannot be approved until a name was given.

**Better to replace too much than too little.** First and last names alone, initials, nicknames that were entered, names in file names and addresses, split and misspelt names are all replaced. A word that only looks like the name gets a stand-in of its own, so that nobody is mixed up. The finished text is searched again just before it is sent. If the name were still in it, the request is not made.

**This is not anonymity.** What was not entered, such as a former name, is not known. Job titles, dates and events can identify somebody. Other people's names are replaced by the older rules, which can miss a name that stands alone. The confirm screen says that the text can still make somebody recognisable. The exact text of every request is kept and can be read in the AI workbench.

**Quotations are checked against the original.** An answer refers to stand-ins. Before a finding is kept, each quotation is mapped back to the exact words of the document, or it is dropped, as with the local model.

**What was read stays read.** The passages of a document that were already read are recorded, so Claude goes on where the local model stopped, and the other way round. When the limit is reached, the approval is withdrawn or Anthropic cannot be reached, the local model takes over if it is allowed. Such a change is shown with the hearing.

**A request that may have been charged counts as charged.** Reading retries when the provider says that it is busy. A request without an answer counts with its highest cost.

**Not changed:** matching a transcript with the script, questions about a case, and every other use of AI. Governance sign-off is still needed before the text of a real client goes to an outside provider.

**Not chosen:** encrypting the name inside the text, because an encrypted name is only a longer stand-in that Claude would copy less reliably; and removing the local model, which is the way back.
