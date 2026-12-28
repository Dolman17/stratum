const LONDON = "Europe/London";
const part = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-GB", { timeZone: LONDON, ...options });
const DATE = part({ day: "numeric", month: "short", year: "numeric" });
const TIME = part({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const LONG = part({ weekday: "long", day: "numeric", month: "long" });
const PARTS = part({ year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

export const date = (v?: string | null) => (v ? DATE.format(new Date(v)) : "");
export const time = (v?: string | null) => (v ? TIME.format(new Date(v)) : "");
export const dateTime = (v?: string | null) => (v ? `${date(v)}, ${time(v)}` : "");
/** Whether text from an AI is a real calendar date. A browser reads "5 January" as 2001 and moves 31 February into March. */
export function isDate(v?: string | null): v is string {
  if (!v || !/^\d{4}-\d{2}-\d{2}(T|$)/.test(v)) return false;
  const day = new Date(`${v.slice(0, 10)}T00:00Z`);
  return !Number.isNaN(Date.parse(v)) && !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === v.slice(0, 10);
}
export const longDate = (v: string | Date) => LONG.format(new Date(v));

function wall(at: Date) {
  return Object.fromEntries(PARTS.formatToParts(at).map((p) => [p.type, p.value])) as Record<string, string>;
}
/** Today, or the London date of any instant, as YYYY-MM-DD. */
export function isoDay(at: Date | string = new Date()) {
  const p = wall(new Date(at));
  return `${p.year}-${p.month}-${p.day}`;
}
/** An instant as the value of a datetime-local input, in London time. */
export function toInput(v?: string | null) {
  if (!v) return "";
  const p = wall(new Date(v));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}
/** A London wall-clock time from a datetime-local input, as UTC. A time that the spring change skips moves forward an hour. */
export function fromInput(v: string): string | null {
  if (!v) return null;
  const guess = Date.parse(`${v.length === 10 ? `${v}T00:00` : v}Z`);
  const offset = (at: number) => {
    const p = wall(new Date(at));
    return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(at / 1000) * 1000;
  };
  const early = guess - offset(guess - 3_600_000 * 2);
  const late = guess - offset(early);
  return new Date(early + offset(early) === guess ? early : late + offset(late) === guess ? late : early).toISOString();
}
export const addDays = (day: string, n: number) => new Date(Date.parse(`${day}T12:00Z`) + n * 86_400_000).toISOString().slice(0, 10);

export const money = (v?: string | number | null) => (v === null || v === undefined || v === "" ? "" : new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP" }).format(v as Intl.StringNumericLiteral));
export function duration(seconds: number) {
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}
export function clock(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const tail = `${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  return s >= 3600 ? `${Math.floor(s / 3600)}:${tail}` : tail;
}
export function bytes(n: number) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < 4) [n, i] = [n / 1024, i + 1];
  return `${n.toFixed(i && n < 10 ? 1 : 0)} ${units[i]}`;
}
const NAMES: Record<string, string> = {
  er_case: "ER case", tupe: "TUPE", england_wales: "England and Wales", northern_ireland: "Northern Ireland", hr_adviser: "HR adviser", cpd: "CPD", ai: "AI", gpu: "GPU", not_scanned: "Not scanned for malware",
};
/** Turn a stored value such as "under_review" into words. */
export function label(v?: string | null) {
  if (!v) return "";
  return NAMES[v] ?? v.charAt(0).toUpperCase() + v.slice(1).replaceAll("_", " ");
}
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
