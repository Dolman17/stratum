import type { S } from "./api";
import { addDays, fromInput, isoDay, toInput } from "./format";

export type Item = S["CalendarItemOut"];
export const VIEWS = ["month", "week", "day", "agenda"] as const;
export type View = (typeof VIEWS)[number];

const noon = (day: string) => new Date(`${day}T12:00Z`);
export const monday = (day: string) => addDays(day, -((noon(day).getUTCDay() + 6) % 7));
const firstOf = (day: string) => `${day.slice(0, 7)}-01`;

/** The days that a view shows. A month starts on the Monday of its first week, and always has six weeks so that the screen does not jump. */
export function daysOf(view: View, day: string): string[] {
  const [from, n] = { month: [monday(firstOf(day)), 42], week: [monday(day), 7], day: [day, 1], agenda: [day, 30] }[view] as [string, number];
  return Array.from({ length: n }, (_, i) => addDays(from, i));
}
/** The instants at which those days start and end in London. */
export const period = (days: string[]) => ({ start: fromInput(days[0])!, end: fromInput(addDays(days[days.length - 1], 1))! });

export function step(view: View, day: string, by: 1 | -1): string {
  if (view !== "month") return addDays(day, by * { week: 7, day: 1, agenda: 30 }[view]);
  return by > 0 ? firstOf(addDays(firstOf(day), 32)) : firstOf(addDays(firstOf(day), -1));
}

const say = (day: string, options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options }).format(noon(day)).replace(",", "");  // Browsers differ about a comma after the weekday.
export const shortDay = (day: string) => say(day, { weekday: "short", day: "numeric" });
export const fullDay = (day: string) => say(day, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
export function heading(view: View, day: string): string {
  if (view === "month") return say(day, { month: "long", year: "numeric" });
  if (view === "day") return fullDay(day);
  const days = daysOf(view, day), a = days[0], b = days[days.length - 1];
  return `${say(a, { day: "numeric", month: "long", ...(a.slice(0, 4) === b.slice(0, 4) ? {} : { year: "numeric" }) })} to ${say(b, { day: "numeric", month: "long", year: "numeric" })}`;
}

export const on = (items: Item[], day: string) => items.filter((x) => x.first_day <= day && x.last_day >= day);

export type Block = { item: Item; top: number; height: number; lane: number; lanes: number };
const minutes = (at: string) => { const [h, m] = toInput(at).slice(11).split(":"); return +h * 60 + +m; };
const SHORTEST = 30;

/** Where each event of one day goes on the clock, in minutes from midnight. Events at the same time stand side by side. */
export function blocks(items: Item[], day: string): Block[] {
  const all: Block[] = on(items, day).filter((x) => !x.all_day).map((item) => {
    const top = item.first_day < day ? 0 : minutes(item.starts_at);
    const end = item.last_day > day ? 1440 : item.ends_at ? minutes(item.ends_at) || (isoDay(item.ends_at) > day ? 1440 : 0) : 0;
    const height = Math.max(SHORTEST, end - top);  // Also when the clocks go back during the event, so that it seems to end before it starts.
    return { item, top: Math.min(top, 1440 - SHORTEST), height: Math.min(height, 1440 - Math.min(top, 1440 - SHORTEST)), lane: 0, lanes: 1 };
  }).sort((a, b) => a.top - b.top || b.height - a.height);
  let group: Block[] = [];
  let until = -1;
  const close = () => { const lanes = Math.max(0, ...group.map((b) => b.lane)) + 1; for (const b of group) b.lanes = lanes; group = []; };
  for (const b of all) {
    if (b.top >= until) { close(); until = -1; }
    const taken = new Set(group.filter((x) => x.top + x.height > b.top).map((x) => x.lane));
    while (taken.has(b.lane)) b.lane++;
    group.push(b);
    until = Math.max(until, b.top + b.height);
  }
  close();
  return all;
}
