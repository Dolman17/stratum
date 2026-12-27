import { useId, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, raw } from "@/lib/api";
import { explain, useAct, useClients, useGet, useToast } from "@/lib/data";
import { fromInput, label, toInput } from "@/lib/format";
import { Act, Btn, Dialog } from "./kit";

type Option = string | readonly [string, string];
export type FieldDef = {
  name: string; label?: string; hint?: ReactNode; required?: boolean; rows?: number; options?: readonly Option[]; min?: number; step?: string; accept?: string; none?: string; placeholder?: string; autoComplete?: string;
  type?: "text" | "textarea" | "date" | "datetime" | "number" | "money" | "check" | "select" | "tags" | "client" | "matter" | "file" | "password" | "email" | "url" | "time"; when?: (v: Values) => boolean;
};
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- form values cover every record type; the API validates each one
export type Values = Record<string, any>;

export function MatterOptions({ clientId }: { clientId?: string }) {
  const q = useGet("/matters", { limit: 200, client_id: clientId });
  return <>{q.data?.items.map((m) => <option key={m.id} value={m.id}>{m.reference} {m.title}</option>)}</>;
}
function ClientOptions() {
  return <>{useClients().items.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</>;
}

export function Field({ def, value, error, onChange, values = {} }: { def: FieldDef; value: unknown; error?: string; onChange: (v: unknown) => void; values?: Values }) {
  const id = useId();
  const name = def.label ?? label(def.name);
  const type = def.type ?? (def.options ? "select" : "text");
  const common = { id, name: def.name, required: def.required, "aria-invalid": error ? true : undefined, "aria-describedby": error || def.hint ? `${id}-help` : undefined, className: "input" } as const;
  const text = (value ?? "") as string;
  if (type === "check")
    return (
      <div><label className="flex items-start gap-2 py-1"><input type="checkbox" className="mt-1 accent-[var(--action)]" checked={!!value} onChange={(e) => onChange(e.target.checked)} name={def.name} /><span>{name}{def.hint && <span className="block text-muted">{def.hint}</span>}</span></label>{error && <p className="text-bad">{error}</p>}</div>
    );
  return (
    <div>
      <label htmlFor={id} className="mb-1 block font-medium">{name}{!def.required && !def.none && <span className="font-normal text-muted"> (optional)</span>}</label>
      {type === "textarea" ? <textarea {...common} rows={def.rows ?? 4} value={text} placeholder={def.placeholder} onChange={(e) => onChange(e.target.value)} />
        : type === "select" ? (
          <select {...common} value={text} onChange={(e) => onChange(e.target.value)}>
            {!def.required && <option value="">{def.none ?? "None"}</option>}
            {def.required && !text && <option value="">Choose</option>}
            {def.options?.map((o) => (typeof o === "string" ? <option key={o} value={o}>{label(o)}</option> : <option key={o[0]} value={o[0]}>{o[1]}</option>))}
          </select>
        ) : type === "client" || type === "matter" ? (
          <select {...common} value={text} onChange={(e) => onChange(e.target.value)}>
            <option value="">{def.required ? "Choose" : (def.none ?? "None")}</option>
            {type === "client" ? <ClientOptions /> : <MatterOptions clientId={values.client_id as string} />}
          </select>
        ) : type === "file" ? <input {...common} type="file" accept={def.accept} onChange={(e) => onChange(e.target.files?.[0] ?? null)} />
        : <input {...common} type={{ datetime: "datetime-local", date: "date", number: "number", money: "text", tags: "text", text: "text", password: "password", email: "email", url: "url", time: "time" }[type]} inputMode={type === "money" ? "decimal" : undefined}
            min={def.min} step={def.step} placeholder={def.placeholder} autoComplete={def.autoComplete ?? "off"} value={text} onChange={(e) => onChange(e.target.value)} />}
      {(error || def.hint) && <p id={`${id}-help`} className={`mt-1 ${error ? "text-bad" : "text-muted"}`}>{error ?? def.hint}</p>}
    </div>
  );
}

const shown = (def: FieldDef, v: unknown) => (def.type === "datetime" ? toInput(v as string) : def.type === "tags" ? ((v as string[]) ?? []).join(", ") : (v ?? (def.type === "check" ? false : "")));
function stored(def: FieldDef, v: unknown) {
  switch (def.type) {
    case "datetime": return fromInput(v as string);
    case "tags": return String(v ?? "").split(",").map((x) => x.trim()).filter(Boolean);
    case "number": return v === "" || v === null ? null : Number(v);
    case "money": return v === "" || v === null ? null : String(v).replace(/[£,\s]/g, "");
    case "check": return !!v;
    case "file": return v;
    default: return v === "" ? null : v;
  }
}

/** One form for every record: labels, London times, required checks, and the server's message beside the field it is about. */
export function Form({ fields, initial = {}, save, action, onCancel, children, creating, aside }: { aside?: ReactNode; fields: readonly FieldDef[]; initial?: Values; save: (v: Values) => Promise<unknown>; action: string; onCancel?: () => void; children?: ReactNode; creating?: boolean }) {
  const [values, set] = useState<Values>(() => ({ ...initial, ...Object.fromEntries(fields.map((f) => [f.name, shown(f, initial[f.name])])) }));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const act = useAct();
  const visible = fields.filter((f) => !f.when || f.when(values));
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const missing = Object.fromEntries(visible.filter((f) => f.required && f.type !== "check" && !values[f.name]).map((f) => [f.name, `Enter ${(f.label ?? label(f.name)).toLowerCase()}`]));
    setErrors(missing);
    if (Object.keys(missing).length) return;
    const out: Values = {};
    for (const f of visible) {
      const v = stored(f, values[f.name]);
      if (!(creating && v === null)) out[f.name] = v;
    }
    setBusy(true);
    try {
      await save(out);
      await act(async () => {});
    } catch (error) {
      if (error instanceof ApiError && Object.keys(error.fields).length) {
        const known = new Set(visible.map((f) => f.name));
        const mine = Object.fromEntries(Object.entries(error.fields).map(([k, m]) => [k.split(".").find((p) => known.has(p)) ?? k, m]));
        setErrors(mine);
        if (Object.keys(mine).every((k) => known.has(k))) return;
      }
      toast(explain(error), true);
    } finally { setBusy(false); }
  };
  return (
    <form onSubmit={(e) => void submit(e)} noValidate className="flex flex-col gap-4">
      {visible.map((f) => <Field key={f.name} def={f} value={values[f.name]} values={values} error={errors[f.name]} onChange={(v) => { set((all) => ({ ...all, [f.name]: v })); setErrors(({ [f.name]: _, ...rest }) => rest); }} />)}
      {children}
      <div className="flex justify-end gap-2">{aside && <span className="mr-auto">{aside}</span>}{onCancel && <Btn onClick={onCancel}>Cancel</Btn>}<Btn kind="primary" type="submit" disabled={busy} aria-busy={busy || undefined}>{action}</Btn></div>
    </form>
  );
}

/** A button that opens a form in a dialog. */
export function FormBtn({ text, title, done, kind, disabled, save, wide, intro, archive, ...form }: { archive?: readonly [path: string, id: string, version: number]; text: ReactNode; title: string; done?: string; kind?: "primary" | "danger" | "quiet" | "icon"; disabled?: boolean; wide?: boolean; intro?: ReactNode; "aria-label"?: string } & Omit<Parameters<typeof Form>[0], "onCancel" | "children">) {
  const [open, set] = useState(false);
  const toast = useToast();
  const { "aria-label": aria, ...rest } = form;
  return (
    <>
      <Btn kind={kind} disabled={disabled} aria-label={aria} onClick={() => set(true)}>{text}</Btn>
      {open && (
        <Dialog title={title} onClose={() => set(false)} wide={wide}>
          {intro && <div className="mb-4 max-w-[65ch] text-muted">{intro}</div>}
          <Form {...rest} aside={archive && <Act kind="quiet" run={async () => { await raw("POST", `${archive[0]}/{id}/archive`, { params: { id: archive[1] }, version: archive[2] }); set(false); }} done="Archived. Restore it from Settings, Archived records">Archive</Act>} onCancel={() => set(false)} save={async (v) => { await save(v); set(false); if (done) toast(done); }} />
        </Dialog>
      )}
    </>
  );
}
