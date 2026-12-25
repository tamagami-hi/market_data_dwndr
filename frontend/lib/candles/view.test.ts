import { expect, test } from "vitest";

import {
  dayLine,
  eveningSums,
  headline,
  isDownloading,
  missingLines,
  percent,
  roughly,
  stepName,
  sumAtWork,
  timeLeft,
  troubleName,
  workTitle,
} from "@/lib/candles/view";
import { at, candlesStatus as status, EVENING as NOW, step } from "@/test/fixtures/candles";

test("titles name the day a person would say", () => {
  expect(workTitle("NSE NIFTY 2026-12-29")).toBe("NSE NIFTY, expiry 29 Dec");
  expect(workTitle("indices")).toBe("Indices");
  expect(stepName("MCX")).toBe("MCX");
  expect(stepName("something new")).toBe("something new");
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
  [status(null, { isAlive: false, error: "The file is no use." }), "no report", "danger", /has not reported yet/],
  [status({ state: "stopped" }, { isAlive: false }), "stopped", "danger", /is stopped/],
  [status({}, { isAlive: false }), "no sign of life", "danger", /no sign of life/],
  [status({ state: "writing" }), "writing files", "success", /Writing the day files/],
  [status({ state: "quiet", pause: "market", until_ms: NOW }), "paused until 16:00", "neutral", /market's hours/],
  [status({ state: "quiet", pause: "morning", until_ms: NOW }), "done for the night", "neutral", /Done for the night/],
  [status({ state: "no_account" }), "no account", "danger", /No Dhan account/],
  [status({ state: "waiting", until_ms: NOW }), "everything downloaded", "success", /Everything that is due/],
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
  const restarted = status({ state: "waiting", until_ms, troubles: [{ kind: "restarts", count: 1, names: ["x"] }] });
  // It went on from where it was: nothing is left because of it.
  expect(headline(restarted).label).toBe("everything downloaded");
  expect(short.label).toBe("run over");
  expect(failed.severity).toBe("warning");
  expect(noted.label).toBe("everything downloaded");
});

test("one failed instrument does not make hours of other expiries look like a minute", () => {
  const steps = [step("futures", 9, 10), step("all other expiries", 0, 100)];
  const current = { ...step("all other expiries", 0, 5), title: "x", since_ms: NOW };
  expect(sumAtWork(status({ steps, current }).progress!)).toEqual({ sum: { done: 0, of: 100 }, isNeeded: false });
  expect(sumAtWork(status({ steps }).progress!).isNeeded).toBe(true);
});

test("a wait names its reason and its end", () => {
  const now = headline(status({ state: "waiting", why: "Dhan warned", until_ms: NOW + 3_600_000 }));
  expect(now.detail).toBe("Dhan warned. It goes on at 21:00.");
  expect(headline(status(null, { isAlive: false, error: "Broken file." })).detail).toBe("Broken file.");
});

test("a pause ends when the hours say so, whatever wakes the job before", () => {
  const until_ms = at("09:05:12"); // the next try for a token, inside the pause
  const paused = headline(status({ state: "quiet", pause: "market", until_ms }, { nowMs: at("09:01") }));
  expect(paused).toMatchObject({ label: "paused until 16:00", detail: "It goes on at 16:00." });

  const morning = headline(status({ state: "quiet", pause: "morning", until_ms }, { nowMs: at("06:10") }));
  expect(morning.detail).toBe("The night's download ended at 06:00. It goes on at 08:31:37, with the morning's token.");
});

test("a pause of a job that does not report its hours goes by its waking time", () => {
  const older = { state: "quiet", pause: null, hours: null, token: null } as const;
  expect(headline(status({ ...older, until_ms: at("16:00") }, { nowMs: at("10:00") }))).toMatchObject({
    label: "paused until 16:00",
    title: "Paused for the market's hours",
  });
  expect(headline(status(older))).toMatchObject({ label: "paused", detail: "" });
});

test("when everything is downloaded it says when it looks again", () => {
  expect(headline(status({ state: "waiting", until_ms: at("23:56") })).detail).toBe(
    "Nothing is left to ask for now. It looks again at 23:56.",
  );
});

test("without a token it waits for one, and does not claim to download", () => {
  const token = {
    state: "waiting",
    fetched_at_ms: null,
    ends_at_ms: null,
    next_at_ms: at("08:36:40"),
    why: "no Dhan token yet today",
  } as const;
  const nowMs = at("08:32");
  for (const given of [{ state: "asking" }, { state: "waiting", why: token.why }] as const) {
    const waiting = status({ ...given, token }, { nowMs });
    expect(isDownloading(waiting)).toBe(false);
    expect(headline(waiting)).toMatchObject({
      label: "waiting for a token",
      severity: "warning",
      title: "Waiting for the Dhan token",
      detail: "No Dhan token yet today. Next try at 08:36:40.",
    });
  }
  const refused = status({ token: { ...token, state: "refused", next_at_ms: null } }, { nowMs });
  expect(headline(refused)).toMatchObject({ label: "token refused", severity: "danger" });
  expect(isDownloading(status({}))).toBe(true);
  expect(isDownloading(status({}, { isAlive: false }))).toBe(false);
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
  expect(troubleName({ kind: "restarts", count: 1, names: [] })).toEqual({
    title: "Restarted by itself",
    severity: "warning",
  });
  expect(troubleName({ kind: "meteor", count: 1, names: [] })).toEqual({ title: "meteor", severity: "warning" });
});

test("the day the candles are for is said in full, and MCX's when it is another", () => {
  const progress = status({ session: "2026-12-24", mcx_day: "2026-12-24" }).progress!;

  expect(dayLine(progress)).toMatch(/^Candles of Thursday 24 December\. /);
  expect(dayLine({ ...progress, mcx_day: "2026-12-23" })).toMatch(
    /^Candles of Thursday 24 December, for MCX of Wednesday 23 December\. /,
  );
  expect(dayLine({ ...progress, session: null })).toBeNull();
});
