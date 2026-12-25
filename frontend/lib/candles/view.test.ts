import { expect, test } from "vitest";

import type { CandleProgress, CandlesStatus, CandleStep } from "@/lib/candles/api";
import {
  clockAt,
  eveningSums,
  headline,
  missingLines,
  percent,
  isSameDay,
  roughly,
  shortDay,
  stepName,
  sumAtWork,
  timeLeft,
  troubleName,
  workTitle,
} from "@/lib/candles/view";

const NOW = Date.UTC(2026, 11, 29, 14, 30); // 20:00 in India

function status(given: Partial<CandleProgress> | null, isAlive = true, error: string | null = null): CandlesStatus {
  const progress: CandleProgress | null = given && {
    version: "0.5.0",
    written_at_ms: NOW - 3_000,
    state: "asking",
    why: null,
    until_ms: null,
    session: "2026-12-29",
    mcx_day: "2026-12-28",
    writes_from: null,
    current: null,
    steps: [],
    recent: [],
    requests: { today: 0, most: 80_000, per_second: 2.5, fastest: 2.5, refusals: 0 },
    week: null,
    troubles: [],
    ...given,
  };
  return { now_ms: NOW, is_alive: isAlive, progress, error };
}

function step(name: string, done: number, of: number): CandleStep {
  return { step: name, done, of, with_candles: 0 };
}

test("titles name the day a person would say", () => {
  expect(workTitle("NSE NIFTY 2026-12-29")).toBe("NSE NIFTY, 29 Dec");
  expect(workTitle("indices")).toBe("Indices");
  expect(shortDay("2027-01-04", true)).toBe("4 Jan 2027");
  expect(shortDay("soon")).toBe("soon");
  expect(stepName("MCX")).toBe("MCX");
  expect(stepName("something new")).toBe("something new");
});

test("times are Indian, with the day when it is another one", () => {
  expect(clockAt(NOW, NOW)).toBe("20:00");
  expect(clockAt(NOW + 13 * 3_600_000, NOW)).toMatch(/^Wed,? 30 Dec 09:00$/);
});

test("a step is never 100% while something is left", () => {
  expect(percent(99_999, 100_000)).toBe(99.9);
  expect(percent(5, 5)).toBe(100);
  expect(percent(0, 0)).toBe(0);
});

test("what the day files need is told apart from the week's rest", () => {
  const { needed, rest } = eveningSums([step("futures", 5, 10), step("all other expiries", 1, 100)]);
  expect(needed).toEqual({ done: 5, of: 10 });
  expect(rest).toEqual({ done: 1, of: 100 });
});

test("the time left follows the present speed", () => {
  expect(timeLeft({ done: 0, of: 9_000 }, 2.5)).toBe(3_600_000);
  expect(timeLeft({ done: 5, of: 5 }, 2.5)).toBeNull();
  expect(timeLeft({ done: 0, of: 5 }, 0)).toBeNull();
  expect(roughly(20_000)).toBe("under a minute");
  expect(roughly(12 * 60_000)).toBe("about 12 min");
  expect(roughly(2.25 * 3_600_000)).toBe("about 2.3 h");
  expect(roughly(14.4 * 3_600_000)).toBe("about 14 h");
});

test.each([
  [status(null), "no report", "neutral", /has not reported yet/],
  [status(null, false, "The file is no use."), "no report", "danger", /has not reported yet/],
  [status({ state: "stopped" }, false), "stopped", "danger", /is stopped/],
  [status({}, false), "no sign of life", "danger", /no sign of life/],
  [status({ state: "writing" }), "writing files", "success", /Writing the day files/],
  [status({ state: "quiet", until_ms: NOW }), "market hours", "neutral", /market's hours/],
  [status({ state: "no_account" }), "no account", "danger", /No Dhan account/],
  [status({ state: "waiting", until_ms: NOW }), "up to date", "success", /Everything that is due/],
  [status({ state: "waiting", why: "the disk is full", until_ms: NOW }), "waiting", "warning", /^Waiting$/],
  [status({}), "downloading", "success", /Preparing/],
])("the first line says what the job does (%#)", (given, label, severity, title) => {
  const now = headline(given);
  expect(now.label).toBe(label);
  expect(now.severity).toBe(severity);
  expect(now.title).toMatch(title);
});

test("a run that left something is not called complete", () => {
  const until_ms = NOW + 3_600_000;
  const short = headline(status({ state: "waiting", until_ms, steps: [step("futures", 9, 10)] }));
  const failed = headline(
    status({ state: "waiting", until_ms, troubles: [{ kind: "failed", count: 1, names: ["x"] }] }),
  );
  const noted = headline(status({ state: "waiting", until_ms, troubles: [{ kind: "notes", count: 1, names: ["x"] }] }));
  expect(short.label).toBe("run over");
  expect(failed.severity).toBe("warning");
  expect(noted.label).toBe("up to date");
});

test("one failed instrument does not make hours of other expiries look like a minute", () => {
  const steps = [step("futures", 9, 10), step("all other expiries", 0, 100)];
  const current = { ...step("all other expiries", 0, 5), title: "x", since_ms: NOW };
  expect(sumAtWork(status({ steps, current }).progress!)).toEqual({ sum: { done: 0, of: 100 }, isNeeded: false });
  expect(sumAtWork(status({ steps }).progress!).isNeeded).toBe(true);
});

test("days are counted in India", () => {
  expect(isSameDay(NOW, NOW + 3 * 3_600_000)).toBe(true);
  expect(isSameDay(NOW, NOW + 5 * 3_600_000)).toBe(false);
});

test("a wait names its reason and its end", () => {
  const now = headline(status({ state: "waiting", why: "Dhan warned", until_ms: NOW + 3_600_000 }));
  expect(now.detail).toBe("Dhan warned. It goes on at 21:00.");
  expect(headline(status(null, false, "Broken file.")).detail).toBe("Broken file.");
});

test("what is missing comes largest first", () => {
  const lines = missingLines({
    "did not answer": { "NSE options": 3 },
    "not asked yet": { "MCX futures": 95, "NSE options": 71_310 },
  });
  expect(lines.map((line) => line.why)).toEqual(["Not asked yet", "Did not answer"]);
  expect(lines[0].total).toBe(71_405);
  expect(lines[0].kinds).toBe("71,310 NSE options, 95 MCX futures");
});

test("a kind of trouble this page does not know is still shown", () => {
  expect(troubleName({ kind: "lost", count: 1, names: [] }).severity).toBe("danger");
  expect(troubleName({ kind: "meteor", count: 1, names: [] })).toEqual({ title: "meteor", severity: "warning" });
});
