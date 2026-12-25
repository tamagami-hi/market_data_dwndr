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

/** The job's day in parts: a trading day's from the morning's token on, a free one's from midnight. */
export function dayParts(hours: JobHours, nowMs: number): DayPart[] {
  const { token_at: token, pause_from: pause, pause_until: evening, ends_at: end } = hours;
  const moment = sinceMidnight(nowMs);
  if (!hours.pauses_today) {
    return [
      { time: `Until ${end}`, what: "Download, on from last night", isNow: moment < clockMs(end) },
      { time: `${end} to ${token}`, what: "Rest for the morning's login", isNow: isWithin(moment, end, token) },
      { time: `From ${token}`, what: "Token, then download", isNow: moment >= clockMs(token) },
    ];
  }
  const part = (from: string, until: string, what: string): DayPart => ({
    time: `${from} to ${until}`,
    what,
    isNow: isWithin(moment, from, until),
  });
  const night: DayPart = {
    time: `${evening} to ${hours.ends_tomorrow}`,
    what: "Download, until everything is done",
    // Before this morning's end it is still last night's.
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
    return `No market today: the download rests only for the morning's login, from ${hours.ends_at} until the token at ${hours.token_at}.`;
  }
  return "Trading day: the download pauses for the market and in the early morning.";
}

/** How long the job can still ask before its next pause. */
export function untilNextPause(hours: JobHours, nowMs: number): number {
  const moment = sinceMidnight(nowMs);
  const today = [hours.ends_at, ...(hours.pauses_today ? [hours.pause_from] : [])].map(clockMs);
  const ahead = [...today, DAY_MS + clockMs(hours.ends_tomorrow)].filter((pause) => pause > moment);
  return Math.min(...ahead) - moment;
}
