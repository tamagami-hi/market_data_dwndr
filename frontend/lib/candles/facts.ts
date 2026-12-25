import type { CandleProgress, CandlesStatus, JobToken } from "@/lib/candles/api";
import { untilNextPause } from "@/lib/candles/hours";
import { whyNoToken } from "@/lib/candles/token";
import {
  eveningSums,
  hasLeftovers,
  headline,
  isDownloading,
  percent,
  RESTARTS,
  roughly,
  sumAtWork,
  timeLeft,
} from "@/lib/candles/view";
import { dayWord, exactClock, minuteClock, shortDay } from "@/lib/candles/words";
import type { Severity } from "@/lib/monitor/severity";
import { formatIndianNumber } from "@/lib/numberFormat";

/** What one tile says. */
export interface Fact {
  label: string;
  value: string;
  detail: string;
  severity: Severity;
}

const NOT_KNOWN = "--";

function isRunning(status: CandlesStatus): boolean {
  return status.is_alive && status.progress !== null && status.progress.state !== "stopped";
}

function heldSince(token: JobToken, nowMs: number): string {
  if (token.fetched_at_ms === null) return "in hand";
  return `${dayWord(token.fetched_at_ms, nowMs)} at ${exactClock(token.fetched_at_ms)}`;
}

function plannedFetch(token: JobToken, nowMs: number): string {
  if (token.next_at_ms === null) return "fetched when it is first needed";
  return `next fetch ${dayWord(token.next_at_ms, nowMs)} at ${exactClock(token.next_at_ms)}`;
}

export function tokenFact(status: CandlesStatus): Fact {
  const label = "Dhan token";
  const { progress, now_ms: nowMs } = status;
  if (progress === null || !isRunning(status)) {
    return { label, value: NOT_KNOWN, detail: "the job is not running", severity: "neutral" };
  }
  if (progress.state === "no_account") {
    const detail = "the DHAN_ values are missing in the server's .env";
    return { label, value: "not set up", detail, severity: "danger" };
  }
  const { token } = progress;
  if (token === null) {
    return { label, value: "not reported", detail: "the running job is an older version", severity: "neutral" };
  }
  switch (token.state) {
    case "held":
      return { label, value: "fetched", detail: heldSince(token, nowMs), severity: "success" };
    case "waiting":
      return { label, value: "waiting", detail: whyNoToken(token, nowMs), severity: "warning" };
    case "refused":
      return { label, value: "refused", detail: whyNoToken(token, nowMs), severity: "danger" };
    default:
      return { label, value: "not fetched", detail: plannedFetch(token, nowMs), severity: "neutral" };
  }
}

export function validUntilFact(status: CandlesStatus): Fact {
  const label = "Valid until";
  const token = isRunning(status) ? status.progress?.token : null;
  if (!token || token.state !== "held") {
    return { label, value: NOT_KNOWN, detail: "no token in hand", severity: "neutral" };
  }
  const next = token.next_at_ms === null ? "" : `, next fetch at ${exactClock(token.next_at_ms)}`;
  if (token.ends_at_ms === null) {
    return { label, value: "not said", detail: `the login service gives no end${next}`, severity: "neutral" };
  }
  return {
    label,
    value: minuteClock(token.ends_at_ms),
    detail: `${dayWord(token.ends_at_ms, status.now_ms)}${next}`,
    severity: "neutral",
  };
}

export function downloadFact(status: CandlesStatus): Fact {
  const now = headline(status);
  return {
    label: "Download",
    value: isRunning(status) ? now.label : "not running",
    detail: now.brief,
    severity: now.severity,
  };
}

/** How far the files of the trading day are. */
export function dayFilesFact(progress: CandleProgress): Fact {
  const { needed } = eveningSums(progress.steps);
  const label = progress.session ? `For the files of ${shortDay(progress.session)}` : "For the day files";
  if (needed.of <= 0) return { label, value: NOT_KNOWN, detail: "nothing asked yet", severity: "neutral" };
  return {
    label,
    value: `${formatIndianNumber(percent(needed.done, needed.of), 1)}%`,
    detail: `${formatIndianNumber(needed.done, 0)} of ${formatIndianNumber(needed.of, 0)} instruments`,
    severity: needed.done >= needed.of ? "success" : "neutral",
  };
}

function whyNoTimeLeft(status: CandlesStatus): string {
  const { progress } = status;
  if (progress === null || !isRunning(status)) return "shown while it downloads";
  if (progress.state === "quiet") {
    const now = headline(status);
    return progress.pause === "morning" ? now.brief : now.label;
  }
  const isDone = progress.state === "waiting" && progress.why === null && !hasLeftovers(progress);
  return isDone ? "nothing is left" : "shown while it downloads";
}

export function timeLeftFact(status: CandlesStatus): Fact {
  const label = "Time left";
  const { progress } = status;
  const atWork = progress && isDownloading(status) ? sumAtWork(progress) : null;
  const left = progress && atWork ? timeLeft(atWork.sum, progress.requests.per_second) : null;
  if (!progress || !atWork || left === null) {
    return { label, value: NOT_KNOWN, detail: whyNoTimeLeft(status), severity: "neutral" };
  }
  const pauseIn = progress.hours === null ? null : untilNextPause(progress.hours, status.now_ms);
  const what = atWork.isNeeded ? "for the day files" : "for the other expiries";
  const how = pauseIn !== null && left > pauseIn ? "pauses not counted" : "at this speed";
  return { label, value: roughly(left), detail: `${what}, ${how}`, severity: "neutral" };
}

/** The restarts that nobody asked for, in one line; the Dhan Candles page names them all. */
export function restartLine({ troubles }: CandleProgress): string | null {
  const found = troubles.find((one) => one.kind === RESTARTS);
  if (!found || found.names.length === 0) return null;
  const often = found.count === 1 ? ":" : ` ${formatIndianNumber(found.count, 0)} times. The latest:`;
  return `The job restarted by itself${often} ${found.names[0]}.`;
}
