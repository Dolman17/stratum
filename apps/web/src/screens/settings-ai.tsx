import { patch, post, put, type S } from "@/lib/api";
import { useGet } from "@/lib/data";
import { bytes, dateTime, label, money } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";

const modelFields: FieldDef[] = [
  { name: "capabilities", label: "Used for", type: "tags", hint: "chat, embedding or transcription" }, { name: "context_tokens", label: "Context length (tokens)", type: "number", min: 512 }, { name: "licence", label: "Licence or terms" }, { name: "licence_accepted", label: "I have read and accept the licence or terms", type: "check" },
  { name: "enabled", label: "Allow this model", type: "check" }, { name: "preferred", label: "Use first", type: "check" },
];
const prices: FieldDef[] = [{ name: "input_price", label: "£ for each million tokens in", type: "money" }, { name: "output_price", label: "£ for each million tokens out", type: "money" }];
const outside = (p: string) => p === "anthropic" || p === "openai";

export function AiSettings() {
  const budget = useGet("/ai/budget");
  const providers = useGet("/ai/providers");
  const models = useGet("/ai/models", { limit: 100 });
  const bench = useGet("/ai/benchmarks");
  return (
    <div className="max-w-5xl">
      <Section title="Where AI can run"><Load q={providers}>{(rows) => <ul className="rows">{rows.map((p) => <li key={p.id} className="flex flex-wrap justify-between gap-2 py-2"><span>{p.label}<span className="block text-muted">{p.detail}</span></span><Status value={p.ready ? "ready" : "missing"}>{p.ready ? "Ready" : "Not ready"}</Status></li>)}</ul>}</Load></Section>
      <Load q={budget}>{(b) => <Section title="Budget for outside providers" action={<FormBtn text="Change budget" title="Outside providers" action="Save budget" done="Budget saved" initial={{ ...b, a: b.enabled_providers.includes("anthropic"), at: b.terms_verified.includes("anthropic"), o: b.enabled_providers.includes("openai"), ot: b.terms_verified.includes("openai") }} intro="Even when a provider is allowed, each request needs your approval of the exact text." fields={[{ name: "monthly_cap", label: "Most to spend in a month (£)", type: "money", required: true }, { name: "per_task_cap", label: "Most to spend on one request (£)", type: "money", required: true }, { name: "a", label: "Allow the Claude API", type: "check" }, { name: "at", label: "I have checked Anthropic's data-handling terms", type: "check" }, { name: "o", label: "Allow the OpenAI API", type: "check" }, { name: "ot", label: "I have checked OpenAI's data-handling terms", type: "check" }]}
        save={(v) => put("/ai/budget", undefined, { monthly_cap: v.monthly_cap, per_task_cap: v.per_task_cap, enabled_providers: [...(v.a ? ["anthropic"] : []), ...(v.o ? ["openai"] : [])], terms_verified: [...(v.at ? ["anthropic"] : []), ...(v.ot ? ["openai"] : [])] } as never)} />}><Facts rows={[["Spent this month", `${money(b.spent_this_month)} of ${money(b.monthly_cap)}`], ["Requests this month", b.jobs_this_month], ["Most for one request", money(b.per_task_cap)]]} /></Section>}</Load>
      <Section title="Models" action={<FormBtn text="Add model" title="Add a model" action="Add model" done="Model added" creating initial={{ provider: "ollama", capabilities: ["chat"], context_tokens: 8192 }} fields={[{ name: "provider", required: true, options: [["ollama", "Local (Ollama)"], ["whisper", "Local speech (Whisper)"], ["anthropic", "Claude API"], ["openai", "OpenAI API"]] }, { name: "name", label: "Exact model name", required: true }, { name: "quantisation" }, ...modelFields, ...prices.map((p) => ({ ...p, when: (v: Record<string, unknown>) => outside(v.provider as string) }))]} save={(v) => post("/ai/models", undefined, v as never)} />}>
        <p className="mb-3 max-w-[72ch] text-muted">Install a local model on the server first. Then accept its licence, allow it and measure it here.</p>
        <Load q={models} empty={<Empty>No models are listed.</Empty>}>{({ items }) => <div className="overflow-x-auto"><table className="table min-w-[720px]"><thead><tr><th scope="col">Model</th><th scope="col">Used for</th><th scope="col">Licence</th><th scope="col">Status</th><th scope="col">Video memory</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((m) => <tr key={m.id}><td><span className="font-mono text-[13px]">{m.name}</span><span className="block text-muted">{[label(m.provider), m.quantisation, outside(m.provider) && m.input_price && `${money(m.input_price)} in, ${money(m.output_price)} out per million`].filter(Boolean).join(", ")}</span></td><td>{m.capabilities.map((c) => label(c)).join(", ")}</td><td>{m.licence}{!m.licence_accepted && <span className="block"><Status value="missing">Not accepted</Status></span>}</td><td><Status value={m.enabled ? "ready" : "paused"}>{m.enabled ? (m.preferred ? "Used first" : "Allowed") : "Off"}</Status></td><td>{m.vram_mib ? bytes(m.vram_mib * 1048576) : "Not measured"}</td>
          <td><span className="flex justify-end"><FormBtn archive={["/ai/models", m.id, m.version]} kind="quiet" text="Edit" aria-label={`Edit ${m.name}`} title={m.name} action="Save model" done="Model saved" initial={m} fields={[...modelFields, ...(outside(m.provider) ? prices : [])]} save={(v) => patch("/ai/models/{id}", { id: m.id }, v, m.version)} />{!outside(m.provider) && m.licence_accepted && <Act kind="quiet" run={() => post("/ai/models/{id}/benchmark", { id: m.id })} done="Measuring. Results appear below">Measure</Act>}</span></td></tr>)}</tbody></table></div>}</Load>
      </Section>
      <Load q={bench}>{(b) => <Section title="Measurements on this computer">
        <div className="mb-3"><Note>{b.live_ready ? `Live transcription can keep up. ${b.live_detail}.` : `Live transcription is off. ${b.live_detail}. Recordings are still transcribed after the meeting.`}</Note></div>
        {b.results.length === 0 ? <p className="text-muted">Nothing has been measured yet.</p> : <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Model</th><th scope="col">Test</th><th scope="col">Result</th><th scope="col">Figures</th><th scope="col">When</th></tr></thead><tbody>{b.results.map((r: S["AiBenchmarkOut"]) => <tr key={r.id}><td className="font-mono text-[13px]">{r.model}</td><td>{label(r.task)}</td><td><Status value={r.passed ? "passed" : "failed"} /></td><td className="text-muted">{Object.entries(r.metrics).filter(([, v]) => v !== null && typeof v !== "object").map(([k, v]) => `${label(k)} ${String(v)}`).join(", ")}</td><td className="whitespace-nowrap text-muted">{dateTime(r.created_at)}</td></tr>)}</tbody></table></div>}
      </Section>}</Load>
    </div>
  );
}
