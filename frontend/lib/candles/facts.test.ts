import { expect, test } from "vitest";

import type { JobToken } from "@/lib/candles/api";
import {
  dayFilesFact,
  downloadFact,
  restartLine,
  timeLeftFact,
  tokenFact,
  validUntilFact,
} from "@/lib/candles/facts";
import { at, candlesStatus as status, HELD, NO_MARKET, step } from "@/test/fixtures/candles";

const WAITING: JobToken = {
  state: "waiting",
  fetched_at_ms: null,
  ends_at_ms: null,
  next_at_ms: at("08:36:40"),
  why: "the token service has no Dhan token yet today",
};

test("a token in hand says when it came, until when it holds, and when the next one comes", () => {
  const held = status({ token: HELD });

  expect(tokenFact(held)).toMatchObject({ value: "fetched", detail: "today at 08:31:38", severity: "success" });
  expect(validUntilFact(held)).toMatchObject({ value: "08:31", detail: "tomorrow, next fetch at 08:31:37" });
});

test("a token without a known end says so", () => {
  const fact = validUntilFact(status({ token: { ...HELD, ends_at_ms: null } }));
  expect(fact).toMatchObject({ value: "not said", detail: "the login service gives no end, next fetch at 08:31:37" });
});

test("a missing token names the reason and the next try", () => {
  const waiting = status({ token: WAITING }, { nowMs: at("08:32") });

  expect(tokenFact(waiting)).toMatchObject({
    value: "waiting",
    detail: "The token service has no Dhan token yet today. Next try at 08:36:40.",
    severity: "warning",
  });
  expect(validUntilFact(waiting)).toMatchObject({ value: "--", detail: "no token in hand" });
});

test("a refused code is an error, with or without a next try", () => {
  const refused: JobToken = { ...WAITING, state: "refused", next_at_ms: null, why: "wrong code" };
  expect(tokenFact(status({ token: refused }))).toMatchObject({
    value: "refused",
    detail: "Wrong code.",
    severity: "danger",
  });
  expect(tokenFact(status({ token: { ...refused, why: null } })).detail).toBe("No code is sent for 15 minutes.");
});

test("a job that has not fetched yet names the plan", () => {
  const none: JobToken = { ...WAITING, state: "none", why: null, next_at_ms: at("08:31:37", "2026-12-30") };
  expect(tokenFact(status({ token: none }))).toMatchObject({
    value: "not fetched",
    detail: "next fetch tomorrow at 08:31:37",
    severity: "neutral",
  });
  expect(tokenFact(status({ token: { ...none, next_at_ms: null } })).detail).toBe("fetched when it is first needed");
});

test("no account, an older job and a dead job each have their words", () => {
  expect(tokenFact(status({ state: "no_account", token: null }))).toMatchObject({ value: "not set up", severity: "danger" });
  expect(tokenFact(status({ token: null }))).toMatchObject({ value: "not reported", severity: "neutral" });
  expect(tokenFact(status({}, { isAlive: false }))).toMatchObject({ value: "--", detail: "the job is not running" });
  expect(validUntilFact(status({}, { isAlive: false })).value).toBe("--");
});

test.each([
  [status({ current: { ...step("futures", 1, 5), title: "NSE NIFTY 2026-12-29", since_ms: 0 } }), "downloading", "NSE NIFTY, expiry 29 Dec"],
  [status({ state: "quiet", pause: "market" }), "paused until 16:00", "for the market's hours"],
  [status({ state: "quiet", pause: "morning" }), "done for the night", "goes on at 08:31:37"],
  [status({ state: "waiting", until_ms: at("23:56") }), "everything downloaded", "looks again at 23:56"],
  [status({ state: "stopped" }, { isAlive: false }), "not running", "stopped at 19:59"],
  [status({}, { isAlive: false }), "not running", "last reported at 19:59"],
])("the download now, in few words (%#)", (given, value, detail) => {
  expect(downloadFact(given)).toMatchObject({ value, detail });
});

test("the share of the day files leaves out what no day file waits for", () => {
  const steps = [step("futures", 5, 10), step("all other expiries", 1, 1_00_000)];
  expect(dayFilesFact(status({ steps }).progress!)).toMatchObject({
    label: "For the files of 29 Dec",
    value: "50.0%",
    detail: "5 of 10 instruments",
    severity: "neutral",
  });
  expect(dayFilesFact(status({ session: null }).progress!)).toMatchObject({ label: "For the day files", value: "--" });
});

test("the time left does not promise to run through a pause", () => {
  const steps = [step("futures", 0, 9_000)];

  expect(timeLeftFact(status({ steps }))).toMatchObject({ value: "about 1.0 h", detail: "for the day files, at this speed" });
  expect(timeLeftFact(status({ steps }, { nowMs: at("08:35") })).detail).toBe("for the day files, pauses not counted");
  expect(timeLeftFact(status({ steps, hours: NO_MARKET }, { nowMs: at("08:35") })).detail).toBe(
    "for the day files, at this speed",
  );
  expect(timeLeftFact(status({ steps, hours: null }, { nowMs: at("08:35") })).detail).toBe("for the day files, at this speed");
});

test("without a download the time left says what it waits for", () => {
  const steps = [step("futures", 5, 10)];
  expect(timeLeftFact(status({ steps, state: "quiet", pause: "market" }))).toMatchObject({
    value: "--",
    detail: "paused until 16:00",
  });
  expect(timeLeftFact(status({ steps, state: "quiet", pause: "morning" })).detail).toBe("goes on at 08:31:37");
  expect(timeLeftFact(status({ state: "waiting" })).detail).toBe("nothing is left");
  expect(timeLeftFact(status({ steps, token: WAITING })).detail).toBe("shown while it downloads");
});

test("a restart that nobody asked for is told in one line, the latest by name", () => {
  const latest = "25 Dec, 18:02, while it asked for cash stocks";
  const restarts = (count: number) =>
    status({ troubles: [{ kind: "restarts", count, names: [latest, "25 Dec, 17:54, while it waited"].slice(0, count) }] });

  expect(restartLine(status({}).progress!)).toBeNull();
  expect(restartLine(status({ troubles: [{ kind: "lost", count: 1, names: ["x"] }] }).progress!)).toBeNull();
  expect(restartLine(restarts(1).progress!)).toBe(`The job restarted by itself: ${latest}.`);
  expect(restartLine(restarts(2).progress!)).toBe(`The job restarted by itself 2 times. The latest: ${latest}.`);
});
