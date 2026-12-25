import type {
  CandleProgress,
  CandlesStatus,
  CandleStep,
  CandleTrouble,
} from "@/lib/candles/api";
import type { Severity } from "@/lib/monitor/severity";

/** The job's last step: what no day file waits for. It fills the nights and the weekend. */
export const REST_STEP = "all other expiries";

const STEP_NAMES: Record<string, string> = {
  "index spots": "Index spots",
  "expiring today": "Expiring today",
  "expiring on MCX today, so far": "MCX, expiring today",
  "expired unheld, once more": "Missed last days, asked again",
  "nearest expiries": "Nearest expiries",
  futures: "Futures",
  "cash stocks": "Cash stocks",
  "later expiries of NIFTY and SENSEX": "Later NIFTY and SENSEX expiries",
  "days that futures still lack": "Missing days of futures",
  MCX: "MCX",
  [REST_STEP]: "All other expiries",
};

const TROUBLE_NAMES: Record<string, { title: string; severity: Severity }> = {
  lost: { title: "Lost for good", severity: "danger" },
  unserved: { title: "Not served by Dhan on the last evening", severity: "warning" },
  silent: { title: "Expired without a candle on the last day, asked again", severity: "warning" },
  failed: { title: "Failed, asked again later", severity: "warning" },
  lacking: { title: "Files written without a contract that did not answer", severity: "warning" },
  notes: { title: "Notes", severity: "neutral" },
};

const istMinute = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const istDay = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  weekday: "short",
  day: "numeric",
  month: "short",
});

export function stepName(step: string): string {
  return STEP_NAMES[step] ?? step;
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

/** "NSE NIFTY 2026-12-29" as "NSE NIFTY, 29 Dec". */
export function workTitle(title: string): string {
  const named = title.replace(/\s*(\d{4}-\d{2}-\d{2})/g, (_, day: string) => `, ${shortDay(day)}`);
  return named.charAt(0).toUpperCase() + named.slice(1);
}

/** Indian time; with the day when it is not today's. */
export function clockAt(ms: number, nowMs: number): string {
  const day = istDay.format(new Date(ms));
  const clock = istMinute.format(new Date(ms));
  return day === istDay.format(new Date(nowMs)) ? clock : `${day} ${clock}`;
}

export function percent(done: number, of: number): number {
  if (of <= 0) return 0;
  const exact = (done / of) * 100;
  // Never "100%" while something is left.
  return done >= of ? 100 : Math.min(99.9, exact);
}

export interface Sum {
  done: number;
  of: number;
}

function sumOf(steps: CandleStep[]): Sum {
  return steps.reduce((sum, one) => ({ done: sum.done + one.done, of: sum.of + one.of }), {
    done: 0,
    of: 0,
  });
}

/** What the evening's day files need, and what fills the time after it. */
export function eveningSums(steps: CandleStep[]): { needed: Sum; rest: Sum } {
  return {
    needed: sumOf(steps.filter((one) => one.step !== REST_STEP)),
    rest: sumOf(steps.filter((one) => one.step === REST_STEP)),
  };
}

/** What the time left is counted for: the day files, until the job has gone on to the rest. */
export function sumAtWork(progress: CandleProgress): { sum: Sum; isNeeded: boolean } {
  const { needed, rest } = eveningSums(progress.steps);
  const isNeeded = progress.current?.step !== REST_STEP && needed.done < needed.of;
  return { sum: isNeeded ? needed : rest, isNeeded };
}

/** Whether a picture was made on this very day, in India. */
export function isSameDay(ms: number, nowMs: number): boolean {
  return istDay.format(new Date(ms)) === istDay.format(new Date(nowMs));
}

/** How long the rest takes at the present speed, in milliseconds. */
export function timeLeft(sum: Sum, perSecond: number): number | null {
  const left = sum.of - sum.done;
  if (left <= 0 || perSecond <= 0) return null;
  return (left / perSecond) * 1000;
}

export function roughly(ms: number): string {
  const minutes = Math.round(ms / 60_000);
  if (minutes < 1) return "under a minute";
  if (minutes < 60) return `about ${minutes} min`;
  const hours = minutes / 60;
  return hours < 10 ? `about ${hours.toFixed(1)} h` : `about ${Math.round(hours)} h`;
}

export interface Headline {
  label: string;
  severity: Severity;
  title: string;
  detail: string;
}

function sleeping(progress: CandleProgress, nowMs: number): string {
  if (progress.until_ms === null) return "";
  return `It goes on at ${clockAt(progress.until_ms, nowMs)}.`;
}

/** Whether anything the evening's day files need is still missing, or something went wrong. */
function hasLeftovers(progress: CandleProgress): boolean {
  const { needed } = eveningSums(progress.steps);
  return needed.done < needed.of || progress.troubles.some((one) => one.kind !== "notes");
}

function waitingLine(progress: CandleProgress, nowMs: number): Headline {
  const next = sleeping(progress, nowMs);
  if (progress.why === null && hasLeftovers(progress)) {
    return {
      label: "run over",
      severity: "warning",
      title: "This run is over, and something is left",
      detail: `What is left is named below. ${next}`,
    };
  }
  if (progress.why === null) {
    return {
      label: "up to date",
      severity: "success",
      title: "Everything that is due is downloaded",
      detail: next,
    };
  }
  const why = progress.why.charAt(0).toUpperCase() + progress.why.slice(1);
  return { label: "waiting", severity: "warning", title: "Waiting", detail: `${why}. ${next}` };
}

/** The page's first line: what the job is doing, in plain words. */
export function headline(status: CandlesStatus): Headline {
  const { progress, now_ms: nowMs } = status;
  if (progress === null) {
    return {
      label: "no report",
      severity: status.error ? "danger" : "neutral",
      title: "The candle job has not reported yet",
      detail:
        status.error ??
        "It is switched off, or it runs a version that does not report here. It is switched on with COMPOSE_PROFILES=candles in the server's .env.",
    };
  }
  if (progress.state === "stopped") {
    return {
      label: "stopped",
      severity: "danger",
      title: "The candle job is stopped",
      detail: `It was stopped at ${clockAt(progress.written_at_ms, nowMs)}. Nothing is downloaded until it is started again.`,
    };
  }
  if (!status.is_alive) {
    return {
      label: "no sign of life",
      severity: "danger",
      title: "The candle job gives no sign of life",
      detail: `It last reported at ${clockAt(progress.written_at_ms, nowMs)}. What follows is from then.`,
    };
  }
  switch (progress.state) {
    case "asking":
      return {
        label: "downloading",
        severity: "success",
        title: progress.current ? workTitle(progress.current.title) : "Preparing the next download",
        detail: progress.current ? stepName(progress.current.step) : "",
      };
    case "writing":
      return {
        label: "writing files",
        severity: "success",
        title: "Writing the day files",
        detail: "The download goes on when they are written.",
      };
    case "quiet":
      return {
        label: "market hours",
        severity: "neutral",
        title: "Paused for the market's hours",
        detail: sleeping(progress, nowMs),
      };
    case "no_account":
      return {
        label: "no account",
        severity: "danger",
        title: "No Dhan account is set",
        detail: "The four DHAN_ values are missing in the server's .env.",
      };
    default:
      return waitingLine(progress, nowMs);
  }
}

export function troubleName(trouble: CandleTrouble): { title: string; severity: Severity } {
  return TROUBLE_NAMES[trouble.kind] ?? { title: trouble.kind, severity: "warning" };
}

/** What is missing of the week, largest first: "4,120 NSE options not asked yet". */
export function missingLines(missing: Record<string, Record<string, number>>): {
  why: string;
  total: number;
  kinds: string;
}[] {
  return Object.entries(missing)
    .map(([why, kinds]) => {
      const sorted = Object.entries(kinds).sort((a, b) => b[1] - a[1]);
      return {
        why: why.charAt(0).toUpperCase() + why.slice(1),
        total: sorted.reduce((sum, [, count]) => sum + count, 0),
        kinds: sorted.map(([kind, count]) => `${count.toLocaleString("en-IN")} ${kind}`).join(", "),
      };
    })
    .sort((a, b) => b.total - a.total);
}
