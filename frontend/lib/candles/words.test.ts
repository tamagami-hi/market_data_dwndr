import { expect, test } from "vitest";

import { capitalised, clockAt, dayWord, exactClockAt, isSameDay, shortDay } from "@/lib/candles/words";
import { at, EVENING as NOW } from "@/test/fixtures/candles";

test("days are said as a person would say them", () => {
  expect(shortDay("2026-12-29")).toBe("29 Dec");
  expect(shortDay("2027-01-04", true)).toBe("4 Jan 2027");
  expect(shortDay("soon")).toBe("soon");
  expect(capitalised("the disk is full")).toBe("The disk is full");
  expect(capitalised("")).toBe("");
});

test("times are Indian, with the day when it is another one", () => {
  expect(clockAt(NOW, NOW)).toBe("20:00");
  expect(clockAt(NOW + 13 * 3_600_000, NOW)).toMatch(/^Wed,? 30 Dec 09:00$/);
});

test("seconds are said only when there are any", () => {
  expect(exactClockAt(at("16:00"), NOW)).toBe("16:00");
  expect(exactClockAt(at("08:31:37"), NOW)).toBe("08:31:37");
  expect(exactClockAt(at("08:31:37", "2026-12-30"), NOW)).toMatch(/^Wed,? 30 Dec 08:31:37$/);
});

test("days are counted in India", () => {
  expect(isSameDay(NOW, NOW + 3 * 3_600_000)).toBe(true);
  expect(isSameDay(NOW, NOW + 5 * 3_600_000)).toBe(false);
});

test("a near day has a word, another one its date", () => {
  expect(dayWord(at("08:31"), NOW)).toBe("today");
  expect(dayWord(at("08:31", "2026-12-30"), NOW)).toBe("tomorrow");
  expect(dayWord(at("08:31", "2026-12-28"), NOW)).toBe("yesterday");
  expect(dayWord(at("08:31", "2027-01-04"), NOW)).toMatch(/^on Mon,? 4 Jan$/);
});
