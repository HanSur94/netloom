import { describe, expect, it } from "vitest";
import { quotaGauge } from "../src/app/chat";

const NOW = new Date(2026, 11, 14, 12, 0, 0).getTime() / 1000; // local noon, epoch s
const FUTURE = NOW + 3600;
const five = (used: unknown, extra = {}) => ({ window: "five_hour", used, resets_at: FUTURE, read_at: NOW - 60, ...extra });
const week = (used: unknown, extra = {}) => ({ window: "seven_day", used, resets_at: FUTURE + 86400 * 4, read_at: NOW - 30, ...extra });
const textOf = (html: string) => html.replace(/<[^>]*>/g, "");

describe("quotaGauge", () => {
  it("shows both windows as '5 h 63% · week 21%'", () => {
    const g = quotaGauge([five(63), week(21)], NOW)!;
    expect(textOf(g.html)).toBe("5 h 63% · week 21%");
  });
  it("shows only the 5 h window without a separator", () => {
    expect(textOf(quotaGauge([five(63)], NOW)!.html)).toBe("5 h 63%");
  });
  it("rounds used and sizes the bar to it", () => {
    const g = quotaGauge([five(62.6)], NOW)!;
    expect(textOf(g.html)).toBe("5 h 63%");
    expect(g.html).toContain("width:63%");
  });
  it("is null for missing, empty or non-array quota", () => {
    expect(quotaGauge(undefined, NOW)).toBeNull();
    expect(quotaGauge(null, NOW)).toBeNull();
    expect(quotaGauge([], NOW)).toBeNull();
    expect(quotaGauge({}, NOW)).toBeNull();
  });
  it("drops entries without a numeric used and keeps the rest", () => {
    expect(quotaGauge([five(null), week("x")], NOW)).toBeNull();
    expect(textOf(quotaGauge([five(undefined), week(21)], NOW)!.html)).toBe("week 21%");
  });
  it("drops expired entries and keeps the rest", () => {
    expect(quotaGauge([five(63, { resets_at: NOW - 1 })], NOW)).toBeNull();
    expect(textOf(quotaGauge([five(63, { resets_at: NOW - 1 }), week(21)], NOW)!.html)).toBe("week 21%");
  });
  it("keeps an entry whose reset time is unknown", () => {
    const g = quotaGauge([five(63, { resets_at: null })], NOW)!;
    expect(textOf(g.html)).toBe("5 h 63%");
    expect(g.title).toContain("5 h: 63% used, reset time unknown");
  });
  it("marks warn from 75 and bad from 90", () => {
    expect(quotaGauge([five(74)], NOW)!.html).not.toMatch(/warn|bad/);
    expect(quotaGauge([five(78)], NOW)!.html).toContain("warn");
    expect(quotaGauge([five(92)], NOW)!.html).toContain("bad");
  });
  it("names each reset time and the newest reading time in the tooltip", () => {
    const g = quotaGauge([five(63), week(21)], NOW)!;
    const lines = g.title.split("\n");
    expect(lines[0]).toBe("Subscription limits");
    expect(lines[1]).toMatch(/^5 h: 63% used, resets today \d\d:\d\d$/);
    expect(lines[2]).toMatch(/^week: 21% used, resets [A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2} \d\d:\d\d$/);
    expect(lines[3]).toMatch(/^Reading taken \d\d:\d\d$/);
  });
});
