import { useState } from "react";
import { Link, NavLink, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { get, patch, post, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession } from "@/lib/data";
import { date, dateTime, isDate, label, money } from "@/lib/format";
import { useAiProvider } from "@/ui/ai";
import { ApprovalCard } from "@/ui/approval";
import { Field, Form, FormBtn, type Values } from "@/ui/form";
import { Act, Btn, Empty, Facts, Load, Note, PageHead, Section, Status } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { Claims, newest } from "@/ui/source";

const MODES = [["hr_adviser", "HR adviser"], ["investigator", "Investigator"], ["hearing_assistant", "Hearing assistant"], ["drafter", "Drafter"], ["critical_reviewer", "Critical reviewer"], ["settlement_assistant", "Settlement assistant"], ["legal_researcher", "Legal researcher"], ["personal_assistant", "Personal assistant"]] as const;
const BY_ITSELF = [["hearing_read", "Read documents for a hearing"], ["hearing_script", "Write questions for a hearing"], ["hearing_policies", "Compare the dates of policies"], ["hearing_review", "Review a hearing"]];
const TASKS = [["answer", "Answer a question"], ["draft", "Draft text"], ["critical_review", "Challenge my reasoning"], ["consistency_review", "Find contradictions"], ["chronology", "Suggest a chronology"], ["matrix", "Compare evidence"]] as const;

export function Workbench() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const list = useGet("/ai/jobs", { limit: 100 }, { poll: 30_000 });
  const clients = useClients();
  const job = useGet("/ai/jobs/{id}", { id }, { enabled: !!id });
  const live = !!job.data && ["queued", "running"].includes(job.data.job.status);
  useGet("/ai/jobs/{id}", { id }, { enabled: live, poll: 4000 });
  return (
    <Panes open={!!id || params.size > 0} contextName="Exact text for the AI" context={id && job.data ? <Context key={`${job.data.job.id}${job.data.job.version}`} d={job.data} /> : undefined} list={
      <>
        <PageHead title="AI workbench" minor actions={<Link className="btn" to="/ai?new=1">New request</Link>} />
        <Load q={list} empty={<Empty>No requests yet.</Empty>}>{({ items }) => <nav aria-label="AI requests">{items.map((j) => <NavLink key={j.id} to={`/ai/${j.id}`} className="list-item"><span className="line-clamp-2 font-medium">{j.instruction.split("\n")[0] || label(j.task)}</span><span className="flex justify-between gap-2 text-muted"><span className="truncate">{clients.name(j.client_id)}</span><Status value={j.status} /></span></NavLink>)}</nav>}</Load>
      </>
    }>
      {id ? <Load q={job}>{(d) => <Job key={d.job.id} d={d} />}</Load> : <NewRequest key={params.toString()} />}
    </Panes>
  );
}

function NewRequest() {
  const [params] = useSearchParams();
  const { owner, canWrite } = useSession();
  const go = useNavigate();
  const chosen = useAiProvider();
  const law = params.get("law")?.split(",").filter(Boolean) ?? [];
  const [scope, setScope] = useState<Values>({ client_id: params.get("client") ?? "", matter_id: params.get("matter") ?? "" });
  const matter = useGet("/matters/{id}", { id: scope.matter_id }, { enabled: !!scope.matter_id }).data;
  const client = scope.client_id || matter?.client_id || "";
  const [picked, pick] = useState<string[]>([]);
  const files = useGet("/sources", { client_id: client, matter_id: scope.matter_id, limit: 200 }, { enabled: !!client });
  const providers = useGet("/ai/providers").data ?? [];
  if (!canWrite) return <Empty>Your access is read-only, so you cannot start AI requests.</Empty>;
  return (
    <>
      <PageHead title="New request" sub="First choose what the AI may read. You then see the exact text before anything runs." />
      <div className="max-w-3xl px-6 pb-8">
        <div className="mb-4 grid gap-4 sm:grid-cols-2"><Field def={{ name: "client_id", label: "Client", type: "client" }} value={client} onChange={(v) => { setScope({ client_id: v, matter_id: "" }); pick([]); }} /><Field def={{ name: "matter_id", label: "Matter", type: "matter" }} values={{ client_id: client }} value={scope.matter_id} onChange={(v) => { setScope({ client_id: client, matter_id: v }); pick([]); }} /></div>
        {client && <fieldset className="mb-5"><legend className="mb-1 font-medium">Sources the AI may read</legend>
          <Load q={files} empty={<p className="text-muted">There are no sources here yet.</p>}>{({ items }) => <div className="max-h-56 overflow-y-auto rounded border border-line p-2" tabIndex={0} role="group" aria-label="Sources">{items.filter((s) => s.kind !== "template").map((s) => <label key={s.id} className="flex items-start gap-2 py-1"><input type="checkbox" className="mt-1 accent-[var(--action)]" checked={picked.includes(s.id)} onChange={(e) => pick(e.target.checked ? [...picked, s.id] : picked.filter((x) => x !== s.id))} /><span>{s.title} <span className="text-muted">{label(s.kind)}</span></span></label>)}</div>}</Load>
          <p className="mt-1 text-muted">{picked.length ? `${picked.length} chosen.` : "Tick the ones that matter. The AI sees nothing else."}</p></fieldset>}
        {law.length > 0 && <div className="mb-4"><Note>{law.length} passages of law from your research are included.</Note></div>}
        {chosen && <Form action="Prepare request" creating initial={{ instruction: params.get("ask") ?? "", mode: params.get("mode") ?? "hr_adviser", task: params.get("task") ?? "answer", provider: chosen, redact: true, use_search: false }}
          fields={[
            { name: "instruction", label: "What do you want?", type: "textarea", rows: 5, required: true }, { name: "task", label: "Kind of work", options: TASKS, required: true }, { name: "mode", label: "Role", options: MODES, required: true },
            { name: "provider", label: "Where it runs", required: true, options: providers.filter((p) => owner || p.id === "local").map((p) => [p.id, `${p.label}${p.ready ? "" : " (not ready)"}`] as const), hint: providers.filter((p) => !p.ready).map((p) => `${p.label}: ${p.detail}.`).join(" ") || undefined },
            { name: "redact", label: "Replace names and contact details with codes", type: "check", hint: "Always on for outside providers." }, { name: "use_search", label: "Also search this client's files for relevant passages", type: "check", when: () => !!client }, { name: "comprehensive", label: "Read every page of the chosen sources", type: "check", hint: "Long sources are read in stages. This takes longer." },
            { name: "cost_cap", label: "Most to spend (£)", type: "money", when: (v) => v.provider === "anthropic" || v.provider === "openai" },
          ]}
          save={async (v) => {
            const source_version_ids = await Promise.all(picked.map(newest));
            const made = await post("/ai/jobs", undefined, { ...v, redact: v.provider !== "local" || v.redact, client_id: client || undefined, matter_id: scope.matter_id || undefined, source_version_ids, legal_chunk_ids: law } as never);
            go(`/ai/${made.job.id}`);
          }} />}
      </div>
    </>
  );
}

type Full = S["AiFull"];
function Job({ d }: { d: Full }) {
  const { canWrite, owner } = useSession();
  const j = d.job;
  const act = useAct();
  const approval = useGet("/approvals/{id}", { id: j.approval_id }, { enabled: !!j.approval_id && j.status === "awaiting_approval" });
  const [text, setText] = useState("");
  const local = j.provider === "local";
  const omitted = j.omitted as (string | { label?: string; reason?: string })[];
  return (
    <>
      <PageHead title={[...TASKS, ...BY_ITSELF].find((t) => t[0] === j.task)?.[1] ?? label(j.task)} sub={<span className="flex flex-wrap gap-x-4"><Status value={j.status} /><span>{MODES.find((m) => m[0] === j.mode)?.[1]}</span><span>{dateTime(j.created_at)}</span></span>} />
      <div className="max-w-4xl px-6 pb-8">
        <p className="mb-4 max-w-[72ch] whitespace-pre-wrap">{j.instruction}</p>
        {j.error && <div className="mb-4"><Note bad>{j.error}</Note></div>}
        {j.status === "draft" && <Section title={local ? "Ready to run on this server" : "Not sent yet"}>
          <Facts rows={[["Length", `About ${j.estimated_tokens.toLocaleString("en-GB")} tokens`], ["Estimated cost", local || j.provider === "handoff" ? "None" : money(j.estimated_cost)], ["Sensitivity", label(j.sensitivity)], ["Names", j.redact ? "Replaced with codes" : "Shown in full"]]} />
          <p className="my-3 text-muted">{local ? "Nothing leaves your server." : "Read the exact text beside this. The owner then approves that text and no other."}</p>
          {canWrite && <Btn kind="primary" onClick={() => act(() => post("/ai/jobs/{id}/submit", { id: j.id }, undefined, j.version), local ? "Queued" : "Approval requested")}>{local ? "Run request" : "Ask for approval"}</Btn>}
        </Section>}
        {j.status === "awaiting_approval" && <Load q={approval}>{(a) => <ApprovalCard approval={a} />}</Load>}
        {["queued", "running"].includes(j.status) && <Section title={j.status === "queued" ? "Waiting its turn" : "Working"}><p role="status" className="mb-3">{local ? "The local model does one piece of work at a time. You can leave this page." : "Waiting for the provider."}</p></Section>}
        {j.status === "awaiting_import" && owner && <Section title="Copy, ask, and paste back">
          <p className="mb-3 max-w-[70ch]">Copy the approved text into the AI service that you chose. Paste its whole answer below. Stratum checks each citation before you see it.</p>
          <Btn onClick={() => act(async () => navigator.clipboard.writeText(((await get("/ai/jobs/{id}/export", { id: j.id })) as { text: string }).text), "Copied")}>Copy approved text</Btn>
          <form className="mt-4 grid gap-3" onSubmit={(e) => { e.preventDefault(); const name = new FormData(e.currentTarget).get("provider") as string; void act(() => post("/ai/jobs/{id}/import", { id: j.id }, { text, provider_name: name }), "Answer checked"); }}>
            <label>Service used<input name="provider" required className="input mt-1" /></label><label>Its answer<textarea required rows={8} className="input mt-1" value={text} onChange={(e) => setText(e.target.value)} /></label><div><Btn kind="primary" type="submit" disabled={!text.trim()}>Check answer</Btn></div>
          </form></Section>}
        {canWrite && ["draft", "awaiting_approval", "queued", "awaiting_import"].includes(j.status) && <div className="mt-4"><Act kind="quiet" run={() => post("/ai/jobs/{id}/cancel", { id: j.id })} done="Request cancelled">Cancel request</Act></div>}
        {omitted.length > 0 && <div className="my-4"><Note>Some text was left out: {omitted.map((o) => (typeof o === "string" ? o : [o.label, o.reason].filter(Boolean).join(": "))).join("; ")}</Note></div>}
        {d.output && <Output d={d} o={d.output} />}
        {d.runs.length > 0 && <Section title="How it was made"><div className="overflow-x-auto" tabIndex={0} role="region" aria-label="How it was made"><table className="table min-w-[560px]"><thead><tr><th scope="col">Model</th><th scope="col">Result</th><th scope="col">Tokens in, out</th><th scope="col">Time</th><th scope="col">Cost</th></tr></thead><tbody>{d.runs.map((r) => <tr key={r.id}><td>{r.model}<span className="block text-muted">{label(r.provider)}, instructions {r.prompt_version}</span></td><td><Status value={r.status} />{r.error && <span className="block text-bad">{r.error}</span>}</td><td className="font-mono">{r.input_tokens}, {r.output_tokens}</td><td className="font-mono">{(r.latency_ms / 1000).toFixed(1)} s</td><td className="font-mono">{Number(r.cost) ? money(r.cost) : "None"}</td></tr>)}</tbody></table></div>{j.route_reason && <p className="mt-2 text-muted">{j.route_reason}</p>}</Section>}
      </div>
    </>
  );
}

type Content = { summary?: string; claims?: Parameters<typeof Claims>[0]["claims"]; draft?: string | null; items?: { type: string; text: string; who?: string; date?: string }[]; conflicts?: { description: string }[]; gaps?: string[]; applied?: number[] };
function Output({ d, o }: { d: Full; o: S["AiOutputOut"] }) {
  const { canWrite } = useSession();
  const go = useNavigate();
  const act = useAct();
  const c = o.content as Content;
  const [ticked, tick] = useState<number[]>([]);
  return (
    <>
      <Section title="Answer" action={<Status value={o.review}>{o.review === "pending" ? "Draft, not yet reviewed" : undefined}</Status>}>
        {o.warnings.map((w) => <div key={w} className="mb-2"><Note>{w}</Note></div>)}
        {o.unsupported_count > 0 && <div className="mb-2"><Note>{o.unsupported_count === 1 ? "1 statement has" : `${o.unsupported_count} statements have`} no matching source passage. Check before relying on it.</Note></div>}
        {c.summary && <p className="mb-3 max-w-[72ch] whitespace-pre-wrap">{c.summary}</p>}
        {!!c.claims?.length && <Claims claims={c.claims} items={d.items} />}
      </Section>
      {!!c.conflicts?.length && <Section title="Where the sources disagree"><ul className="list-disc pl-5">{c.conflicts.map((x) => <li key={x.description}>{x.description}</li>)}</ul></Section>}
      {!!c.gaps?.length && <Section title="What is missing"><ul className="list-disc pl-5">{c.gaps.map((x) => <li key={x}>{x}</li>)}</ul></Section>}
      {c.draft && <Section title="Draft text" action={canWrite && d.job.client_id && <FormBtn text="Save as document" title="Save as a document" action="Save document" fields={[{ name: "title", required: true }]} save={async (v) => { const x = await post("/documents", undefined, { client_id: d.job.client_id, matter_id: d.job.matter_id ?? undefined, title: v.title, text: c.draft, ai_generated: true } as never); go(`/documents/${x.document.id}`); }} />}><div className="prose panel max-w-[78ch] whitespace-pre-wrap p-5">{c.draft}</div></Section>}
      {!!c.items?.length && <Section title="Suggested records"><p className="mb-2 text-muted">Nothing is saved until you tick it.</p><ul className="rows">{c.items.map((x, i) => { const saved = c.applied?.includes(i); return <li key={i} className="flex items-start gap-3 py-2"><input type="checkbox" className="mt-1 accent-[var(--action)]" aria-label={`Keep: ${x.text}`} disabled={saved || !canWrite} checked={saved || ticked.includes(i)} onChange={(e) => tick(e.target.checked ? [...ticked, i] : ticked.filter((n) => n !== i))} /><div><p>{x.text}</p><p className="text-muted">{[label(x.type), x.who, x.date && (isDate(x.date) ? date(x.date) : `${x.date} (not an exact date, so none is saved)`)].filter(Boolean).join(", ")}{saved && ", saved"}</p></div></li>; })}</ul>
        {canWrite && <Btn className="mt-3" disabled={!ticked.length} onClick={async () => { if (await act(async () => { const r = await post("/ai/jobs/{id}/apply", { id: d.job.id }, { items: ticked }); if (!(r as { created: number }).created) throw new Error("Those suggestions need a matter or a date before they can be saved"); }, "Saved to the matter")) tick([]); }}>Save ticked</Btn>}</Section>}
      {canWrite && o.review === "pending" && <div className="flex gap-2"><Act kind="primary" run={() => post("/ai/jobs/{id}/review", { id: d.job.id }, { review: "accepted" })} done="Answer accepted">Accept answer</Act><Act run={() => post("/ai/jobs/{id}/review", { id: d.job.id }, { review: "rejected" })} done="Answer rejected">Reject answer</Act></div>}
      {o.reviewed_at && <p className="text-muted">{label(o.review)} {dateTime(o.reviewed_at)}</p>}
    </>
  );
}

function Context({ d }: { d: Full }) {
  const { canWrite } = useSession();
  const act = useAct();
  const draft = d.job.status === "draft";
  const [text, set] = useState(d.redacted_context ?? "");
  const changed = text !== (d.redacted_context ?? "");
  return (
    <div className="px-4 pb-6 pt-2">
      <p className="mb-3 text-muted">This is everything that the AI {draft ? "will see" : "was given"}, apart from Stratum's fixed instructions.</p>
      {d.check_by_eye.length > 0 && <div className="mb-3"><Note>These may still identify someone: {d.check_by_eye.join(", ")}</Note></div>}
      {draft && canWrite ? <>
        <textarea className="input min-h-[55vh] font-mono !text-xs leading-5" aria-label="Exact text" value={text} onChange={(e) => set(e.target.value)} />
        <div className="mt-2 flex flex-wrap gap-2"><Btn disabled={!changed} onClick={() => act(() => patch("/ai/jobs/{id}/context", { id: d.job.id }, { redacted_context: text }, d.job.version), "Text saved")}>Save text</Btn><Act kind="quiet" run={() => patch("/ai/jobs/{id}/context", { id: d.job.id }, { redact: true }, d.job.version)} done="Names replaced again">Start again from the sources</Act></div>
      </> : <pre className="max-h-[70vh] overflow-auto whitespace-pre-wrap rounded border border-line p-3 font-mono text-xs leading-5" tabIndex={0} role="region" aria-label="Exact text">{d.redacted_context}</pre>}
      <h3 className="mb-1 mt-4">Passages included</h3><ul className="rows">{d.items.map((i) => <li key={i.id} className="py-1.5"><span className="font-mono text-xs">{i.reference}</span> {i.label}</li>)}</ul>
    </div>
  );
}
