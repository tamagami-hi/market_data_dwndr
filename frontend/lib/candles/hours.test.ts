import { expect, test } from "vitest";

import { dayParts, hoursLine, untilNextPause } from "@/lib/candles/hours";
import { at, BEFORE_A_BREAK, NO_MARKET, TRADING_DAY } from "@/test/fixtures/candles";

const HOUR = 3_600_000;

test("a trading day has two downloads and two pauses", () => {
  const parts = dayParts(TRADING_DAY, at("10:00"));

  expect(parts.map((part) => part.time)).toEqual([
    "08:31:37 to 09:00",
    "09:00 to 16:00",
    "16:00 to 06:00",
    "06:00 to 08:31:37",
  ]);
  expect(parts.map((part) => part.isNow)).toEqual([false, true, false, false]);
  expect(hoursLine(TRADING_DAY)).toMatch(/^Trading day: the download pauses/);
});

test.each([
  ["08:31:36", 3],
  ["08:31:37", 0],
  ["08:59:59", 0],
  ["09:00", 1],
  ["16:00", 2],
  ["23:59:59", 2],
  ["00:00", 2],
  ["05:59:59", 2],
  ["06:00", 3],
])("at %s the right part of the day is marked", (clock, place) => {
  expect(dayParts(TRADING_DAY, at(clock)).findIndex((part) => part.isNow)).toBe(place);
});

test("a day without a market has no pause, not even in the early morning", () => {
  for (const clock of ["07:00", "12:00", "23:00"]) {
    const parts = dayParts(NO_MARKET, at(clock));
    expect(parts.map((part) => part.time)).toEqual(["08:31:37", "All day"]);
    expect(parts.map((part) => part.isNow)).toEqual([false, true]);
  }
  expect(hoursLine(NO_MARKET)).toBe(
    "No market today: the download runs all day without a pause, until everything is done.",
  );
});

test("before a day without a market the night does not end at six", () => {
  const parts = dayParts(BEFORE_A_BREAK, at("20:00"));

  expect(parts[2]).toEqual({ time: "From 16:00", what: "Download, on through tomorrow", isNow: true });
  expect(parts).toHaveLength(4);
  // Last night's download is still the one that ends this morning.
  expect(dayParts(BEFORE_A_BREAK, at("03:00"))[2].isNow).toBe(true);
  expect(dayParts(BEFORE_A_BREAK, at("07:00"))[3].isNow).toBe(true);
  expect(hoursLine(BEFORE_A_BREAK)).toMatch(/tonight the download does not stop at 06:00/);
  expect(untilNextPause(BEFORE_A_BREAK, at("20:00"))).toBeNull();
  expect(untilNextPause(BEFORE_A_BREAK, at("05:00"))).toBe(HOUR);
});

test("the hours are the ones the job reports, not fixed ones", () => {
  const special = { ...TRADING_DAY, pause_until: "19:45" };

  expect(dayParts(special, at("17:00")).map((part) => part.time)).toContain("09:00 to 19:45");
  expect(dayParts(special, at("17:00"))[1].isNow).toBe(true);
});

test("a session that begins before the token leaves no download before it", () => {
  const early = { ...TRADING_DAY, pause_from: "07:40" };
  const parts = dayParts(early, at("08:00"));

  expect(parts.map((part) => part.time)).toEqual(["07:40 to 16:00", "16:00 to 06:00", "06:00 to 07:40"]);
  expect(parts[0]).toMatchObject({ isNow: true, what: "Pause for the market, token at 08:31:37" });
});

test("the next pause is the nearest one ahead", () => {
  expect(untilNextPause(TRADING_DAY, at("05:00"))).toBe(HOUR);
  expect(untilNextPause(TRADING_DAY, at("08:45"))).toBe(HOUR / 4);
  expect(untilNextPause(TRADING_DAY, at("16:00"))).toBe(14 * HOUR);
  expect(untilNextPause(NO_MARKET, at("08:45"))).toBeNull();
});
