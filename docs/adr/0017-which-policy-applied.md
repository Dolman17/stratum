# ADR-0017 Which version of a policy applied is worked out from dates
Asked for by the owner on 1 January 2027: a real case showed one warning for each policy, and confirming them all by hand was too much. This changes one point of [ADR-0013](0013-hearings.md), where Stratum only asked.

**Dates decide, by fixed rules, and not a model's opinion.** A version applied when it started before the events and no later version in the case had replaced it by then. The start comes from a date that the owner entered, from the text, or from the file name. The dates of the events come from the allegations. Only when these hold no date does a model, Claude or the local one, point at the findings that are about the events, and at the words in a policy that give its start. The dates are then read from those words by Stratum. Words that are not in the document count for nothing.

**It is never written down as a person's word.** The result is kept apart from what the owner says, in `case_documents.policy_check`, with its reason, its dates and their sources. What the owner says always counts first, and settles the other versions of the same policy.

**Copies and versions that were replaced are left out of the script.** They stay in the register and can be read. Otherwise a hearing could quote the wrong wording.

**A policy with no other version in the case is taken to apply, and says so.** The chair is shown, in the script, what rests on dates alone and what was only taken to apply, with a prompt to ask whether anyone disagrees.

**What the dates do not settle stays a question, once for each policy and not for each file:** two versions with the same date and different words, versions that changed in the month of the events, and a case that holds only a version from after the events. Using a newer policy by mistake would be unfair to the person, so these are not guessed.

**Not chosen:** letting a model say that a policy applied, because its reason could not be checked; and hiding the warnings without an answer.
