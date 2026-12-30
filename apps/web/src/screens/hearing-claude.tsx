import { useState } from "react";
import type { S } from "@/lib/api";
import { useGet } from "@/lib/data";
import { dateTime, plural } from "@/lib/format";
import { Cites, EvidenceDialog } from "@/ui/evidence";
import { Act, Load, Note, Status } from "@/ui/kit";

type Offer = S["ClaudeOffer"];
type Review = S["ClaudeReview"];
const pounds = (v: string | number) => `£${Number(v).toFixed(2)}`;

/** What confirming a hearing would let Claude do. Undefined until it is known, so nothing is approved unseen. */
export const useClaude = (client: string | null) => useGet("/hearings/claude", { client_id: client ?? undefined }).data;

export function ClaudeTerms({ offer }: { offer: Offer }) {
  return <p className="max-w-[72ch] text-muted">This also approves Claude&apos;s review of this one hearing, so that it can run overnight. It sends Anthropic short quotations from the case documents, never whole files, with names and contact details replaced. {offer.sensitive ? "Passages about health and other sensitive matters are included." : "Passages that mention health or other sensitive matters stay here."} It costs at most {pounds(offer.most)}. Replacing names lowers the risk but cannot rule out that somebody is recognised.</p>;
}

const GROUPS = [["conflict", "Accounts that differ"], ["point", "Worth looking at"], ["question", "Questions that fit no part of the script"], ["gap", "What may be missing"]] as const;

export function ClaudeReview({ m, open, change }: { m: S["MeetingOut"]; open: boolean; change: (v: object) => Promise<unknown> }) {
  const q = useGet("/meetings/{id}/hearing/claude", { id: m.id });
  const [cite, setCite] = useState<string | null>(null);
  if (q.data && !q.data.switched_on && !q.data.status) return null;
  return (
    <div className="mt-2 border-t border-line pt-3">
      <h3 className="mb-1">Claude&apos;s review</h3>
      <Load q={q}>{(r) => <div className="flex flex-col gap-2">
        <Standing r={r} open={open} change={change} />
        {r.error && <Note bad>{r.error}</Note>}
        {r.status === "completed" && <Findings r={r} cite={setCite} />}
        {r.sent && <details><summary className="cursor-pointer text-accent">The exact text that was prepared for Claude</summary><pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap border border-line p-3 text-[13px]" tabIndex={0} role="region" aria-label="Text prepared for Claude">{r.sent}</pre></details>}
      </div>}</Load>
      {cite && <EvidenceDialog id={cite} onClose={() => setCite(null)} />}
    </div>
  );
}

function Standing({ r, open, change }: { r: Review; open: boolean; change: (v: object) => Promise<unknown> }) {
  const running = r.status === "draft" || r.status === "running";
  if (r.ended) return r.status ? null : <p className="text-muted">Claude did not review this hearing.</p>;
  if (!r.approved_at) return <>{r.available ? <ClaudeTerms offer={r} /> : <p className="text-muted">Not available: {r.reason}</p>}{open && r.available && <div><Act run={() => change({ claude: true })} done="Approved for this hearing">Approve for this hearing</Act></div>}</>;
  return (
    <div className="flex flex-wrap items-center gap-3">
      {running ? <Status value="running">Claude is reading</Status> : !r.status && <Status value="waiting">Runs after the script is ready</Status>}
      <span className="text-muted">You approved this on {dateTime(r.approved_at)}, for up to {pounds(r.approved_most ?? 0)}{r.approved_sensitive ? ", with sensitive passages" : ""}.{!r.available && ` It will not run now: ${r.reason}`}</span>
      {open && <Act kind="quiet" run={() => change({ claude: false })} done="Withdrawn. Nothing more is sent">Withdraw</Act>}
    </div>
  );
}

function Findings({ r, cite }: { r: Review; cite: (id: string) => void }) {
  const stayed = [r.held_back > 0 && `${plural(r.held_back, "passage")} about sensitive matters stayed on your server`, r.left_out > 0 && `${plural(r.left_out, "passage")} did not fit`].filter(Boolean);
  return (
    <>
      <p className="max-w-[72ch] text-muted">Written by {r.model} on {dateTime(r.reviewed_at)} from quotations only. Check each point against its source. Spent on this hearing: {Number(r.spent) > 0 && Number(r.spent) < 0.01 ? "less than £0.01" : pounds(r.spent)}.{stayed.length > 0 && ` ${stayed.join(", and ")}.`}</p>
      {r.suggested > 0 && <p>{plural(r.suggested, "question")} from Claude went to the Script tab as suggested changes.</p>}
      {r.warnings.map((x) => <Note key={x}>{x}.</Note>)}
      {r.summary && <p className="max-w-[72ch]">{r.summary} <span className="text-muted">(Claude&apos;s summary, without references)</span></p>}
      {GROUPS.map(([kind, title]) => { const rows = r.points.filter((p) => p.kind === kind); return rows.length > 0 && (
        <div key={kind}><h4 className="mb-1 font-medium">{title}</h4><ul className="max-w-[76ch] list-disc pl-5">{rows.map((p, i) => <li key={i} className="py-0.5">{p.text} <Cites ids={p.citations} map={r.citations} open={cite} />{!p.supported && <span className="text-warn"> Unsupported: no source in this case shows it</span>}</li>)}</ul></div>); })}
      {!r.points.length && !r.suggested && <p>Claude found nothing to add.</p>}
    </>
  );
}
