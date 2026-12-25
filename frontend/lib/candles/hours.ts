import type { JobHours } from "@/lib/candles/api";
import { clockMs, sinceMidnight } from "@/lib/candles/words";

const DAY_MS = 86_400_000;

export interface DayPart {
  time: string;
  what: string;
  isNow: boolean;
}

/** On a special session the market's pause can begin before the morning's token. */
function isTokenInPause(hours: JobHours): boolean {
  return clockMs(hours.pause_from) <= clockMs(hours.token_at);
}

/** Whether a moment of the day is in a stretch that may go over midnight. */
function isWithin(moment: number, from: string, until: string): boolean {
  const [begins, ends] = [clockMs(from), clockMs(until)];
  return begins <= ends ? begins <= moment && moment < ends : begins <= moment || moment < ends;
}

/** The job's day in parts, from the morning's token on. A day without a market has no pause. */
export function dayParts(hours: JobHours, nowMs: number): DayPart[] {
  const { token_at: token, pause_from: pause, pause_until: evening, ends_at: end } = hours;
  if (!hours.pauses_today) {
    return [
      { time: token, what: "The morning's token", isNow: false },
      { time: "All day", what: "Download, until everything is done", isNow: true },
    ];
  }
  const moment = sinceMidnight(nowMs);
  const part = (from: string, until: string, what: string): DayPart => ({
    time: `${from} to ${until}`,
    what,
    isNow: isWithin(moment, from, until),
  });
  const night: DayPart = hours.stops_tomorrow
    ? part(evening, end, "Download, until everything is done")
    : {
        time: `From ${evening}`,
        what: "Download, on through tomorrow",
        isNow: isWithin(moment, evening, end),
      };
  if (isTokenInPause(hours)) {
    return [
      part(pause, evening, `Pause for the market, token at ${token}`),
      night,
      part(end, pause, "Rest until the market's pause"),
    ];
  }
  return [
    part(token, pause, "Token, then download"),
    part(pause, evening, "Pause for the market"),
    night,
    part(end, token, "Rest until the next token"),
  ];
}

/** Which kind of day it is, in one sentence. */
export function hoursLine(hours: JobHours): string {
  if (!hours.pauses_today) {
    return "No market today: the download runs all day without a pause, until everything is done.";
  }
  return hours.stops_tomorrow
    ? "Trading day: the download pauses for the market and in the early morning."
    : `Trading day before a day without a market: tonight the download does not stop at ${hours.ends_at}.`;
}

/** How long the job can still ask before its next pause; null when none is near. */
export function untilNextPause(hours: JobHours, nowMs: number): number | null {
  if (!hours.pauses_today) return null;
  const moment = sinceMidnight(nowMs);
  if (!hours.stops_tomorrow && moment >= clockMs(hours.pause_until)) return null;
  const ahead = [hours.ends_at, hours.pause_from].map(
    (clock) => (clockMs(clock) - moment + DAY_MS) % DAY_MS,
  );
  return Math.min(...ahead);
}
