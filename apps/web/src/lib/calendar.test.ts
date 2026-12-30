import { expect, test } from "vitest";
import { blocks, daysOf, heading, on, period, step, type Item } from "./calendar";

const item = (title: string, starts_at: string, ends_at: string | null, first_day = starts_at.slice(0, 10), last_day = first_day): Item =>
  ({ kind: "event", id: title, event_id: title, title, starts_at, ends_at, all_day: false, first_day, last_day, status: "confirmed", availability: "busy", private: false, repeats: false, join_url: null, source: "google", calendar_id: null, calendar: null, client: null, matter_id: null, reference: null, attention: false });

test("a month shows six weeks from a Monday, and a week starts on Monday", () => {
  const month = daysOf("month", "2027-01-15");
  expect([month[0], month.length, month[41]]).toEqual(["2026-12-28", 42, "2027-02-07"]);
  expect(daysOf("week", "2027-01-03")).toEqual(["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-03"]);
});

test("the period follows London days across the clock changes", () => {
  expect(period(daysOf("day", "2027-03-28"))).toEqual({ start: "2027-03-28T00:00:00.000Z", end: "2027-03-28T23:00:00.000Z" });
  expect(period(daysOf("day", "2027-10-31"))).toEqual({ start: "2027-10-30T23:00:00.000Z", end: "2027-11-01T00:00:00.000Z" });
});

test("moving by a month never skips a short one", () => {
  expect([step("month", "2027-01-31", 1), step("month", "2027-03-31", -1), step("month", "2027-01-05", -1), step("week", "2026-12-30", 1)]).toEqual(["2027-02-01", "2027-02-01", "2026-12-01", "2027-01-06"]);
});

test("headings name the period", () => {
  expect([heading("month", "2027-01-05"), heading("week", "2026-12-30"), heading("week", "2027-01-06")]).toEqual(["January 2027", "28 December 2026 to 3 January 2027", "4 January to 10 January 2027"]);
});

test("events at the same time stand side by side, and the next one has the whole width again", () => {
  const day = blocks([item("a", "2027-01-05T09:00:00Z", "2027-01-05T11:00:00Z"), item("b", "2027-01-05T10:00:00Z", "2027-01-05T10:30:00Z"), item("c", "2027-01-05T10:30:00Z", "2027-01-05T12:00:00Z"), item("d", "2027-01-05T12:00:00Z", null)], "2027-01-05");
  expect(day.map((b) => [b.item.title, b.top, b.height, b.lane, b.lanes])).toEqual([["a", 540, 120, 0, 2], ["b", 600, 30, 1, 2], ["c", 630, 90, 1, 2], ["d", 720, 30, 0, 1]]);
});

test("an event across midnight is split, and one that ends at midnight fills its evening", () => {
  const night = [item("night", "2027-01-05T22:00:00Z", "2027-01-06T02:00:00Z", "2027-01-05", "2027-01-06"), item("late", "2027-01-05T23:00:00Z", "2027-01-06T00:00:00Z")];
  expect(blocks(night, "2027-01-05").map((b) => [b.top, b.height])).toEqual([[1320, 120], [1380, 60]]);
  expect(blocks(night, "2027-01-06").map((b) => [b.top, b.height])).toEqual([[0, 120]]);
  expect(on(night, "2027-01-06")).toHaveLength(1);
});

test("an event while the clocks go back is still visible", () => {
  expect(blocks([item("back", "2027-10-31T00:30:00Z", "2027-10-31T01:15:00Z")], "2027-10-31")[0]).toMatchObject({ top: 90, height: 30 });
});
