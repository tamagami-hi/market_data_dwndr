/** How the candle pages say days and times. Every time is Indian time. */

const DAY_MS = 86_400_000;

const istClock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const istDay = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  weekday: "short",
  day: "numeric",
  month: "short",
});

export function capitalised(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "2026-12-29" as "29 Dec". A day has no time zone, so it is read as UTC and shown so. */
export function shortDay(day: string, withYear = false): string {
  const parsed = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return day;
  return parsed.toLocaleDateString("en-GB", {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
    ...(withYear ? { year: "numeric" } : {}),
  });
}

/** "2026-12-24" as "Thursday 24 December". */
export function longDay(day: string): string {
  const parsed = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return day;
  const words = { timeZone: "UTC", weekday: "long", day: "numeric", month: "long" } as const;
  return parsed.toLocaleDateString("en-GB", words).replace(",", "");
}

/** "08:31:37", and "16:00" when there are no seconds to say. */
export function exactClock(ms: number): string {
  const clock = istClock.format(new Date(ms));
  return clock.endsWith(":00") ? clock.slice(0, 5) : clock;
}

/** "08:31". */
export function minuteClock(ms: number): string {
  return istClock.format(new Date(ms)).slice(0, 5);
}

/** How far the Indian day is, in milliseconds. */
export function sinceMidnight(ms: number): number {
  return clockMs(istClock.format(new Date(ms)));
}

/** "09:00" or "08:31:37" as milliseconds since midnight. */
export function clockMs(clock: string): number {
  const [hours, minutes, seconds = 0] = clock.split(":").map(Number);
  return ((hours * 60 + minutes) * 60 + seconds) * 1_000;
}

/** Whether two moments are on the same day in India. */
export function isSameDay(ms: number, nowMs: number): boolean {
  return istDay.format(new Date(ms)) === istDay.format(new Date(nowMs));
}

function withDay(clock: string, ms: number, nowMs: number): string {
  return isSameDay(ms, nowMs) ? clock : `${istDay.format(new Date(ms))} ${clock}`;
}

/** To the minute; with the day when it is not today's. */
export function clockAt(ms: number, nowMs: number): string {
  return withDay(minuteClock(ms), ms, nowMs);
}

/** To the second when there are seconds; with the day when it is not today's. */
export function exactClockAt(ms: number, nowMs: number): string {
  return withDay(exactClock(ms), ms, nowMs);
}

/** "today", "tomorrow", "yesterday", or "on Mon 4 Jan". */
export function dayWord(ms: number, nowMs: number): string {
  if (isSameDay(ms, nowMs)) return "today";
  if (isSameDay(ms, nowMs + DAY_MS)) return "tomorrow";
  if (isSameDay(ms, nowMs - DAY_MS)) return "yesterday";
  return `on ${istDay.format(new Date(ms))}`;
}
