import { useRef } from "react";
import { del, patch, post, put, upload, type S } from "@/lib/api";
import { useAct, useGet } from "@/lib/data";
import { bytes, dateTime, label, money } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";

const modelFields: FieldDef[] = [
  { name: "capabilities", label: "Used for", type: "tags", hint: "chat, embedding or transcription" }, { name: "context_tokens", label: "Context length (tokens)", type: "number", min: 512, hint: "Longer requests to an outside model are refused." }, { name: "licence", label: "Licence or terms" }, { name: "licence_accepted", label: "I have read and accept the licence or terms", type: "check" },
  { name: "enabled", label: "Allow this model", type: "check" }, { name: "preferred", label: "Use first", type: "check" },
];
const prices: FieldDef[] = [{ name: "input_price", label: "£ for each million tokens in", type: "money" }, { name: "output_price", label: "£ for each million tokens out", type: "money" }];
const outside = (p: string) => p === "anthropic" || p === "openai";

const AIS = [["local", "Local model on this server"], ["anthropic", "Claude API"], ["openai", "OpenAI API"]] as const;

export function AiSettings() {
  const budget = useGet("/ai/budget");
  const providers = useGet("/ai/providers");
  const models = useGet("/ai/models", { limit: 100 });
  const bench = useGet("/ai/benchmarks");
  const here = useGet("/ai/models/installed", undefined, { poll: 3000 });
  const present = (m: { provider: string; name: string }) => m.provider === "whisper" ? here.data?.whisper.includes(m.name) : here.data?.ollama.some((n) => n === m.name || n === `${m.name}:latest`);
  const busy = (m: { name: string }) => here.data?.downloads.some((d) => d.model === m.name && active(d.status));
  return (
    <div className="max-w-5xl">
      <Section title="Where AI can run"><Load q={providers}>{(rows) => <ul className="rows">{rows.map((p) => <li key={p.id} className="flex flex-wrap justify-between gap-2 py-2"><span>{p.label}<span className="block text-muted">{p.detail}</span></span><span className="flex flex-wrap items-center gap-2"><Status value={p.ready ? "ready" : "missing"}>{p.ready ? "Ready" : "Not ready"}</Status><SetUpAi p={p} /></span></li>)}</ul>}</Load></Section>
      <Load q={budget}>{(b) => <Section title="AI for new requests, and budget" action={<FormBtn text="Change AI and budget" title="AI and budget" action="Save" done="Saved" initial={{ ...b, a: b.enabled_providers.includes("anthropic"), at: b.terms_verified.includes("anthropic"), o: b.enabled_providers.includes("openai"), ot: b.terms_verified.includes("openai") }} intro="Even when a provider is allowed, each request needs your approval of the exact text." fields={[{ name: "default_provider", label: "AI for new requests", required: true, options: AIS, hint: "Every AI button uses this. Outside providers must also be allowed below. Search and transcription always stay on this server." }, { name: "monthly_cap", label: "Most to spend in a month (£)", type: "money", required: true }, { name: "per_task_cap", label: "Most to spend on one request (£)", type: "money", required: true }, { name: "a", label: "Allow the Claude API", type: "check" }, { name: "at", label: "I have checked Anthropic's data-handling terms", type: "check" }, { name: "o", label: "Allow the OpenAI API", type: "check" }, { name: "ot", label: "I have checked OpenAI's data-handling terms", type: "check" }]}
        save={(v) => put("/ai/budget", undefined, { default_provider: v.default_provider, monthly_cap: v.monthly_cap, per_task_cap: v.per_task_cap, enabled_providers: [...(v.a ? ["anthropic"] : []), ...(v.o ? ["openai"] : [])], terms_verified: [...(v.at ? ["anthropic"] : []), ...(v.ot ? ["openai"] : [])] } as never)} />}><Facts rows={[["AI for new requests", AIS.find(([id]) => id === b.default_provider)?.[1]], ["Spent this month", `${money(b.spent_this_month)} of ${money(b.monthly_cap)}`], ["Requests this month", b.jobs_this_month], ["Most for one request", money(b.per_task_cap)]]} /></Section>}</Load>
      <Section title="Models" action={<FormBtn text="Add model" title="Add a model" action="Add model" done="Model added" creating initial={{ provider: "ollama", capabilities: ["chat"], context_tokens: 8192 }} fields={[{ name: "provider", required: true, options: [["ollama", "Local (Ollama)"], ["whisper", "Local speech (Whisper)"], ["anthropic", "Claude API"], ["openai", "OpenAI API"]] }, { name: "name", label: "Exact model name", required: true }, { name: "quantisation" }, ...modelFields, ...prices.map((p) => ({ ...p, when: (v: Record<string, unknown>) => outside(v.provider as string) }))]} save={(v) => post("/ai/models", undefined, v as never)} />}>
        <p className="mb-3 max-w-[72ch] text-muted">Accept a model's licence, download it to the server, allow it, then measure it. Downloads are large: allow 0.5 to 9 GB for each. Search needs bge-m3.</p>
        <Downloads rows={here.data?.downloads ?? []} />
        <Load q={models} empty={<Empty>No models are listed.</Empty>}>{({ items }) => <div className="overflow-x-auto"><table className="table min-w-[720px]"><thead><tr><th scope="col">Model</th><th scope="col">Used for</th><th scope="col">Licence</th><th scope="col">Status</th><th scope="col">Video memory</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((m) => <tr key={m.id}><td><span className="font-mono text-[13px]">{m.name}</span><span className="block text-muted">{[label(m.provider), m.quantisation, outside(m.provider) && m.input_price && `${money(m.input_price)} in, ${money(m.output_price)} out per million`].filter(Boolean).join(", ")}</span>{!outside(m.provider) && m.licence_accepted && here.data && !present(m) && <Act disabled={busy(m)} aria-label={`${busy(m) ? "Downloading" : "Download"} ${m.name}`} run={() => post("/ai/models/{id}/install", { id: m.id })} done="Download started">{busy(m) ? "Downloading" : "Download"}</Act>}</td><td>{m.capabilities.map((c) => label(c)).join(", ")}</td><td>{m.licence}{!m.licence_accepted && <span className="block"><Status value="missing">Not accepted</Status></span>}</td><td><Status value={m.enabled ? "ready" : "paused"}>{m.enabled ? (m.preferred ? "Used first" : "Allowed") : "Off"}</Status></td><td>{m.vram_mib ? bytes(m.vram_mib * 1048576) : "Not measured"}</td>
          <td><span className="flex justify-end"><FormBtn archive={["/ai/models", m.id, m.version]} kind="quiet" text="Edit" aria-label={`Edit ${m.name}`} title={m.name} action="Save model" done="Model saved" initial={m} fields={[...modelFields, ...(outside(m.provider) ? prices : [])]} save={(v) => patch("/ai/models/{id}", { id: m.id }, v, m.version)} />{!outside(m.provider) && m.licence_accepted && present(m) && <Act kind="quiet" run={() => post("/ai/models/{id}/benchmark", { id: m.id })} done="Measuring. Results appear below">Measure</Act>}</span></td></tr>)}</tbody></table></div>}</Load>
      </Section>
      <Load q={bench}>{(b) => <Section title="Measurements on this computer">
        {here.data && <Recording present={here.data.recording} />}
        <div className="mb-3"><Note>{b.live_ready ? `Live transcription can keep up. ${b.live_detail}.` : `Live transcription is off. ${b.live_detail}. Recordings are still transcribed after the meeting.`}</Note></div>
        {b.results.length === 0 ? <p className="text-muted">Nothing has been measured yet.</p> : <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Model</th><th scope="col">Test</th><th scope="col">Result</th><th scope="col">Figures</th><th scope="col">When</th></tr></thead><tbody>{b.results.map((r: S["AiBenchmarkOut"]) => <tr key={r.id}><td className="font-mono text-[13px]">{r.model}</td><td>{label(r.task)}</td><td><Status value={r.passed ? "passed" : "failed"} /></td><td className="text-muted">{Object.entries(r.metrics).filter(([, v]) => v !== null && typeof v !== "object").map(([k, v]) => `${label(k)} ${String(v)}`).join(", ")}</td><td className="whitespace-nowrap text-muted">{dateTime(r.created_at)}</td></tr>)}</tbody></table></div>}
      </Section>}</Load>
    </div>
  );
}

const active = (status: string) => status === "queued" || status === "running";

function SetUpAi({ p }: { p: S["stratum__routers__ai__ProviderOut"] }) {
  if (p.id === "local")
    return <FormBtn text="Change address" title="Where Ollama runs" action="Check and save" done="Ollama answered. Address saved" initial={{ url: p.source === "app" ? p.url : null }} fields={[{ name: "url", label: "Address", type: "url", placeholder: p.url ?? undefined, hint: "Leave empty to use the one that came with Stratum. Another computer must be on your own network or tailnet, because client text goes there." }]} save={(v) => put("/ai/providers/local", undefined, { url: v.url })} />;
  if (p.id !== "anthropic" && p.id !== "openai") return null;
  const provider = p.id;
  const name = provider === "anthropic" ? "Anthropic" : "OpenAI";
  const site = provider === "anthropic" ? "https://console.anthropic.com/settings/keys" : "https://platform.openai.com/api-keys";
  return (
    <>
      <FormBtn text={p.configured ? "Replace key" : "Add key"} aria-label={`${p.configured ? "Replace" : "Add"} key for ${name}`} title={`${name} API key`} action="Check and save" done="Key accepted and saved" intro={<>Make a key at <a className="text-accent underline" href={site} target="_blank" rel="noreferrer">{name}</a>. Saving asks {name} whether the key works. No client text is sent, and it costs nothing.</>}
        fields={[{ name: "key", label: "API key", type: "password", required: true, autoComplete: "new-password", hint: "Stored encrypted. Stratum never shows it again." }]} save={(v) => put("/ai/providers/{provider}/key", { provider }, { key: v.key })} />
      {p.source === "app" && <Act kind="quiet" aria-label={`Remove key for ${name}`} run={() => del("/ai/providers/{provider}/key", { provider })} done="Key removed" confirm={{ title: `Remove the ${name} key?`, text: `Stratum stops using ${name}. Also delete the key on ${name}'s site if you no longer need it.`, action: "Remove key" }}>Remove key</Act>}
    </>
  );
}

function Downloads({ rows }: { rows: S["Download"][] }) {
  const latest = rows.filter((r, n) => rows.findIndex((x) => x.model === r.model) === n && r.status !== "succeeded" && r.status !== "cancelled");
  if (!latest.length) return null;
  return <ul className="rows mb-4">{latest.map((d) => <li key={d.job_id} className="py-2">
    <span className="flex flex-wrap justify-between gap-2"><span className="font-mono text-[13px]">{d.model}</span><span className={active(d.status) ? "text-muted" : "text-bad"}>{!active(d.status) ? "Not downloaded" : d.status === "queued" ? (d.error ? "Trying again soon" : "Waiting to start") : d.total ? `${bytes(d.done)} of ${bytes(d.total)}` : "Starting"}</span></span>
    {active(d.status) && d.total > 0 && <span role="progressbar" aria-label={`Downloading ${d.model}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.floor((100 * d.done) / d.total)} className="mt-1 block h-2 overflow-hidden rounded-full bg-raised"><span className="block h-full rounded-full bg-[var(--action)]" style={{ width: `${(100 * d.done) / d.total}%` }} /></span>}
    {d.error && <span className="block text-bad">{d.error}</span>}</li>)}</ul>;
}

function Recording({ present }: { present: boolean }) {
  const act = useAct();
  const input = useRef<HTMLInputElement>(null);
  return <div className="mb-3 flex flex-wrap items-center gap-3"><p className="max-w-[60ch] text-muted">{present ? "A test recording is in place, so speech models can be measured." : "To measure a speech model, add at least two minutes of your own voice reading made-up text. Do not use a client's recording."}</p>
    <input ref={input} type="file" accept="audio/*" hidden aria-label="Test recording" onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void act(() => upload("/ai/benchmarks/recording", {}, file, file.name), "Recording added"); }} />
    <Btn onClick={() => input.current?.click()}>{present ? "Replace recording" : "Add recording"}</Btn></div>;
}
