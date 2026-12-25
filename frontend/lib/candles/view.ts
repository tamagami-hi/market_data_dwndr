import type {
  CandleProgress,
  CandlesStatus,
  CandleStep,
  CandleTrouble,
} from "@/lib/candles/api";
import { lacksToken, whyNoToken } from "@/lib/candles/token";
import { capitalised, clockAt, exactClock, exactClockAt, longDay, shortDay } from "@/lib/candles/words";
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

/** The kind of trouble that names the restarts nobody asked for, the latest first. */
export const RESTARTS = "restarts";

const TROUBLE_NAMES: Record<string, { title: string; severity: Severity }> = {
  [RESTARTS]: { title: "Restarted by itself", severity: "warning" },
  lost: { title: "Lost for good", severity: "danger" },
  unserved: { title: "Not served by Dhan on the last evening", severity: "warning" },
  silent: { title: "Expired without a candle on the last day, asked again", severity: "warning" },
  failed: { title: "Failed, asked again later", severity: "warning" },
  lacking: { title: "Files written without a contract that did not answer", severity: "warning" },
  notes: { title: "Notes", severity: "neutral" },
};

/** These are worth a look, and nothing is left undone because of them. */
const NOTHING_LEFT = new Set(["notes", RESTARTS]);

export function stepName(step: string): string {
  return STEP_NAMES[step] ?? step;
}

/** Which day's candles the job is after. MCX closes near midnight, so its day can be another. */
export function dayLine(progress: CandleProgress): string | null {
  const { session, mcx_day: mcxDay } = progress;
  if (session === null) return null;
  const mcx = mcxDay !== null && mcxDay !== session ? `, for MCX of ${longDay(mcxDay)}` : "";
  return `Candles of ${longDay(session)}${mcx}. A contract asked for the first time also brings up to 88 days before it.`;
}

/** "NSE NIFTY 2026-12-29" as "NSE NIFTY, expiry 29 Dec": that is not the day it is for. */
export function workTitle(title: string): string {
  const named = title.replace(/\s*(\d{4}-\d{2}-\d{2})/g, (_, day: string) => `, expiry ${shortDay(day)}`);
  return capitalised(named);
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
  /** The detail in few words, for a tile whose value is the label. */
  brief: string;
}

/** Whether the job is asking Dhan at this moment. Without a token it only waits for one. */
export function isDownloading({ is_alive: isAlive, progress }: CandlesStatus): boolean {
  return isAlive && progress !== null && progress.state === "asking" && !lacksToken(progress);
}

function sleeping(progress: CandleProgress, nowMs: number, words = "It goes on"): string {
  if (progress.until_ms === null) return "";
  return `${words} at ${exactClockAt(progress.until_ms, nowMs)}.`;
}

/** Whether anything the evening's day files need is still missing, or something went wrong. */
export function hasLeftovers(progress: CandleProgress): boolean {
  const { needed } = eveningSums(progress.steps);
  return needed.done < needed.of || progress.troubles.some((one) => !NOTHING_LEFT.has(one.kind));
}

function tokenLine(progress: CandleProgress, nowMs: number): Headline {
  const isRefused = progress.token?.state === "refused";
  return {
    label: isRefused ? "token refused" : "waiting for a token",
    severity: isRefused ? "danger" : "warning",
    title: "Waiting for the Dhan token",
    detail: progress.token ? whyNoToken(progress.token, nowMs) : "",
    brief: "nothing is asked without one",
  };
}

/** The hours tell when a pause ends: what wakes the job first can be a new try for a token. */
function pauseLine(progress: CandleProgress): Headline {
  const waking = progress.until_ms === null ? null : exactClock(progress.until_ms);
  if (progress.pause === "morning") {
    const end = progress.hours?.token_at ?? waking;
    const over = progress.hours ? `ended at ${progress.hours.ends_at}` : "is over";
    return {
      label: "done for the night",
      severity: "neutral",
      title: "Done for the night",
      detail: `The night's download ${over}.${end ? ` It goes on at ${end}, with the morning's token.` : ""}`,
      brief: end ? `goes on at ${end}` : "goes on with the morning's token",
    };
  }
  const end = progress.hours?.pause_until ?? waking;
  return {
    label: end ? `paused until ${end}` : "paused",
    severity: "neutral",
    title: "Paused for the market's hours",
    detail: end ? `It goes on at ${end}.` : "",
    brief: "for the market's hours",
  };
}

function waitingLine(progress: CandleProgress, nowMs: number): Headline {
  if (progress.why !== null && lacksToken(progress)) return tokenLine(progress, nowMs);
  if (progress.why !== null) {
    const detail = `${capitalised(progress.why)}. ${sleeping(progress, nowMs)}`.trim();
    return { label: "waiting", severity: "warning", title: "Waiting", detail, brief: detail };
  }
  if (hasLeftovers(progress)) {
    const next = sleeping(progress, nowMs);
    return {
      label: "run over",
      severity: "warning",
      title: "This run is over, and something is left",
      detail: `What is left is named below. ${next}`.trim(),
      brief: `something is left. ${next}`.trim(),
    };
  }
  const again = sleeping(progress, nowMs, "It looks again");
  return {
    label: "everything downloaded",
    severity: "success",
    title: "Everything that is due is downloaded",
    detail: `Nothing is left to ask for now. ${again}`.trim(),
    brief: progress.until_ms === null ? "" : `looks again at ${exactClockAt(progress.until_ms, nowMs)}`,
  };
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
      brief: "no report yet",
    };
  }
  if (progress.state === "stopped") {
    return {
      label: "stopped",
      severity: "danger",
      title: "The candle job is stopped",
      detail: `It was stopped at ${clockAt(progress.written_at_ms, nowMs)}. Nothing is downloaded until it is started again.`,
      brief: `stopped at ${clockAt(progress.written_at_ms, nowMs)}`,
    };
  }
  if (!status.is_alive) {
    return {
      label: "no sign of life",
      severity: "danger",
      title: "The candle job gives no sign of life",
      detail: `It last reported at ${clockAt(progress.written_at_ms, nowMs)}. What follows is from then.`,
      brief: `last reported at ${clockAt(progress.written_at_ms, nowMs)}`,
    };
  }
  switch (progress.state) {
    case "asking":
      return lacksToken(progress) ? tokenLine(progress, nowMs) : askingLine(progress);
    case "writing":
      return {
        label: "writing files",
        severity: "success",
        title: "Writing the day files",
        detail: "The download goes on when they are written.",
        brief: "the download goes on after it",
      };
    case "quiet":
      return pauseLine(progress);
    case "no_account":
      return {
        label: "no account",
        severity: "danger",
        title: "No Dhan account is set",
        detail: "The four DHAN_ values are missing in the server's .env.",
        brief: "nothing can be asked",
      };
    default:
      return waitingLine(progress, nowMs);
  }
}

function askingLine({ current }: CandleProgress): Headline {
  const title = current ? workTitle(current.title) : "Preparing the next download";
  return {
    label: "downloading",
    severity: "success",
    title,
    detail: current ? stepName(current.step) : "",
    brief: current ? title : "preparing the next one",
  };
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
        why: capitalised(why),
        total: sorted.reduce((sum, [, count]) => sum + count, 0),
        kinds: sorted.map(([kind, count]) => `${count.toLocaleString("en-IN")} ${kind}`).join(", "),
      };
    })
    .sort((a, b) => b.total - a.total);
}
