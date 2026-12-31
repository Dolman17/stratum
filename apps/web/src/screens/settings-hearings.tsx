import { put } from "@/lib/api";
import { useAct, useGet } from "@/lib/data";
import { dateTime } from "@/lib/format";
import { Form, type FieldDef } from "@/ui/form";
import { Load, Section } from "@/ui/kit";

const PREPARE: FieldDef[] = [
  { name: "prepare_automatically", label: "Prepare a script by itself for hearings that I chair", type: "check" },
  { name: "lead_hours", label: "How many hours before the hearing starts", type: "number", min: 0.5, step: "0.5", required: true, hint: "Counted in real hours, also when the clocks change. Any hearing can have its own time." },
  { name: "wait_minutes", label: "How many minutes to wait for documents that are still being read", type: "number", min: 5, required: true, hint: "After that the script is made with what is there, and says what is missing." },
  { name: "refresh_evidence", label: "Suggest changes to a script when new evidence arrives", type: "check", hint: "Suggestions only. The script changes when you accept them." },
];
const RECORD: FieldDef[] = [
  { name: "detect_transcripts", label: "Look for hearing transcripts in linked folders", type: "check" }, { name: "detailed_record", label: "Make a question-by-question record from the transcript", type: "check" },
  { name: "suggest_follow_ups", label: "Point out questions that may need following up, in my private review", type: "check" },
];
const TELL: FieldDef[] = [{ name: "notify_ready", label: "Tell me when a script or record is ready", type: "check" }, { name: "notify_attention", label: "Tell me when something needs attention", type: "check" }];
const AI: FieldDef[] = [
  { name: "use_local_ai", label: "Use the AI model on my own server", type: "check", hint: "Without it, scripts come from the case record and transcripts are matched by their words alone." },
  { name: "analyse_documents", label: "Analyse the documents of linked cases", type: "check" },
];
const CLAUDE: FieldDef[] = [
  { name: "engine", label: "Who prepares hearings", required: true, options: [["local", "My own server"], ["claude", "Claude"]], hint: "Claude is much faster than a small graphics card. It then reads the documents, writes the script and reviews it, for each hearing that you approve. The whole text of the documents goes to Anthropic, also about health and other sensitive matters. The name of the person the hearing is about is replaced and never sent. Without an approval, your own server does the work." },
  { name: "claude_full_max_cost", label: "Most to spend on one hearing that Claude prepares, in pounds", type: "number", min: 0.01, step: "0.01", required: true, when: (v) => v.engine === "claude" },
  { name: "claude_review", label: "Offer Claude's review when I confirm a hearing", type: "check", when: (v) => v.engine !== "claude", hint: "Your own server reads the documents first. Claude then compares short quotations across the case, with names replaced. Confirming a hearing approves this for that hearing only, so it can run overnight. The key, the model and the monthly budget are under AI and budget." },
  { name: "claude_max_cost", label: "Most to spend on one review, in pounds", type: "number", min: 0.01, step: "0.01", required: true, when: (v) => v.engine !== "claude" },
  { name: "claude_health", label: "Also send passages about health and other sensitive matters", type: "check", when: (v) => v.engine !== "claude", hint: "Off is safer. Such passages then stay on your server, and the review says how many were held back. They are found by their words, so check that this is good enough for your cases." },
];
const FOLDERS: FieldDef[] = [
  { name: "folder_interval_minutes", label: "Check linked folders every how many minutes", type: "number", min: 1, required: true }, { name: "folder_recursive", label: "Read the folders inside a newly linked folder as well", type: "check" },
  { name: "folder_exclusions", label: "Always leave out", type: "tags", hint: "Names below a linked folder, separated by commas. Used for folders that you link from now on." },
];

export function HearingSettings() {
  const q = useGet("/settings/hearings");
  const act = useAct();
  return (
    <Load q={q}>{({ since, ...now }) => (
      <div className="max-w-3xl">
        <p className="mb-5 max-w-[72ch] text-muted">These are the defaults. Everything that is made is a draft for you to check, and the source of each statement is linked.{since && ` Meetings recorded before ${dateTime(since)} are never prepared unless you ask.`}</p>
        {([["Preparation", PREPARE], ["Transcripts and records", RECORD], ["Messages", TELL], ["Local AI", AI], ["Claude", CLAUDE], ["Dropbox folders", FOLDERS]] as const).map(([title, fields]) => (
          <Section key={title} title={title}>{title === "Claude" && <p className="mb-3 max-w-[72ch] text-muted">A change here counts for hearings that you confirm from now on. Going back to your own server, or switching the review off, stops Claude for every hearing at once.</p>}<Form key={JSON.stringify(now)} fields={fields} initial={now} action={title === "Claude" ? "Save Claude settings" : `Save ${title.toLowerCase()}`} save={async (v) => { await put("/settings/hearings", undefined, { ...now, ...v } as never); await act(async () => {}, "Saved"); }} /></Section>
        ))}
      </div>
    )}</Load>
  );
}
