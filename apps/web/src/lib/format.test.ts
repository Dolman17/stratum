import { describe, expect, it } from "vitest";
import { addDays, bytes, clock, date, duration, fromInput, isoDay, label, money, toInput } from "./format";

describe("London time", () => {
  it("shows summer time and winter time", () => {
    expect(toInput("2026-07-01T09:00:00Z")).toBe("2026-07-01T10:00");
    expect(toInput("2026-12-01T09:00:00Z")).toBe("2026-12-01T09:00");
  });
  it("stores what the person typed as UTC, on both sides of each clock change", () => {
    for (const [typed, utc] of [["2026-03-28T09:00", "2026-03-28T09:00:00.000Z"], ["2026-03-29T09:00", "2026-03-29T08:00:00.000Z"], ["2026-10-24T09:00", "2026-10-24T08:00:00.000Z"], ["2026-10-25T09:00", "2026-10-25T09:00:00.000Z"]]) {
      expect(fromInput(typed)).toBe(utc);
      expect(toInput(utc)).toBe(typed);
    }
  });
  it("moves a time that does not exist forward", () => expect(toInput(fromInput("2026-03-29T01:30"))).toBe("2026-03-29T02:30"));
  it("uses the London date just after midnight in summer", () => {
    expect(isoDay("2026-06-30T23:30:00Z")).toBe("2026-07-01");
    expect(date("2026-06-30T23:30:00Z")).toBe("1 Jul 2026");
  });
  it("accepts nothing", () => { expect(fromInput("")).toBeNull(); expect(toInput(null)).toBe(""); expect(date(null)).toBe(""); });
  it("adds days across a clock change", () => expect(addDays("2026-03-28", 2)).toBe("2026-03-30"));
});

describe("figures and words", () => {
  it("never rounds money through a float", () => { expect(money("9007199254740993.10")).toBe("£9,007,199,254,740,993.10"); expect(money("0.10")).toBe("£0.10"); expect(money(null)).toBe(""); });
  it("formats time, positions and sizes", () => { expect(duration(5400)).toBe("1 h 30 min"); expect(duration(90)).toBe("2 min"); expect(clock(3_723_000)).toBe("1:02:03"); expect(bytes(1536)).toBe("1.5 KB"); });
  it("turns stored values into words", () => { expect(label("er_case")).toBe("ER case"); expect(label("under_review")).toBe("Under review"); });
});
