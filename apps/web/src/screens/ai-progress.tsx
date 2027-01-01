import type { S } from "@/lib/api";
import { useGet } from "@/lib/data";
import { plural } from "@/lib/format";
import { Status } from "@/ui/kit";

type Item = S["ProgressItem"];
const WORDS: Record<Item["state"], [string, string]> = { running: ["running", "Working"], waiting: ["waiting", "Waiting"], stopped: ["pending", "Stopped"], failed: ["failed", "Failed"], done: ["done", "Finished"] };

export function span(minutes: number) {
  if (minutes < 60) return plural(minutes, "minute");
  const hours = Math.round(minutes / 60);
  return hours < 48 ? plural(hours, "hour") : plural(Math.round(hours / 24), "day");
}

/** What the AI is doing for a case, straight after a button was pressed and until it is done. For one hearing, only its own steps and the shared reading. */
export function AiProgress({ matterId, meetingId }: { matterId: string; meetingId?: string }) {
  const q = useGet("/matters/{id}/ai-progress", { id: matterId }, { poll: 10_000 });
  const active = !!q.data?.active;
  useGet("/matters/{id}/ai-progress", { id: matterId }, { enabled: active, poll: 4000 });
  const items = (q.data?.items ?? []).filter((x) => !meetingId || !x.meeting_id || x.meeting_id === meetingId).filter((x) => !meetingId || x.key !== "answer");
  if (!items.length) return null;
  return (
    <section aria-label="What the AI is doing" className="mb-4 max-w-3xl rounded border border-line bg-surface p-4">
      <ul className="flex flex-col gap-4">{items.map((x) => <li key={x.key}><Step x={x} /></li>)}</ul>
    </section>
  );
}

function Step({ x }: { x: Item }) {
  const [tone, word] = WORDS[x.state];
  const known = x.percent !== null && x.percent !== undefined;
  const took = x.state === "running" && x.since ? Math.floor((Date.now() - new Date(x.since).getTime()) / 60_000) : 0;
  const notes = [x.detail, took > 0 && `${x.detail || known ? "This part has" : "It has"} taken ${span(took)} so far`, x.minutes_left && `About ${span(x.minutes_left)} left at this pace`].filter(Boolean).join(". ");
  return (
    <>
      <div className="mb-1.5 flex flex-wrap items-baseline justify-between gap-x-4"><span className="font-medium">{x.title}</span><span className="flex items-baseline gap-3"><span className="text-muted">{x.text !== word && x.text}{known && x.state !== "done" && `${x.text !== word ? ", " : ""}${x.percent}%`}</span><Status value={tone}>{word}</Status></span></div>
      {(known || x.state === "running") && <div role="progressbar" aria-label={x.title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ? x.percent! : undefined} aria-valuetext={known ? `${x.percent}%, ${x.text}` : x.text} className="h-2.5 overflow-hidden rounded-full bg-raised">
        <div className={`h-full rounded-full ${x.state === "running" || x.state === "done" ? "bg-[var(--action)]" : "bg-[var(--muted)]"} ${known ? "transition-[width] duration-500" : "w-1/3 animate-pulse"}`} style={known ? { width: `${Math.max(x.percent!, 1)}%` } : undefined} />
      </div>}
      {notes && <p className="mt-1.5 break-words text-[13px] text-muted">{notes}.</p>}
    </>
  );
}
