import type {
  CandleProgress,
  CandlesStatus,
  CandleStep,
  JobHours,
  JobToken,
  RequestsADay,
} from "@/lib/candles/api";

/** 20:00 in India on Tuesday 29 December 2026. */
export const EVENING = Date.UTC(2026, 11, 29, 14, 30);

/** A moment of 29 December 2026 in India: "08:31:37". */
export function at(clock: string, day = "2026-12-29"): number {
  return Date.parse(`${day}T${clock.length === 5 ? `${clock}:00` : clock}+05:30`);
}

export const TRADING_DAY: JobHours = {
  token_at: "08:31:37",
  pause_from: "09:00",
  pause_until: "16:00",
  ends_at: "06:00",
  ends_tomorrow: "06:00",
  pauses_today: true,
};

/** A Friday, or the day before a holiday. */
export const BEFORE_A_BREAK: JobHours = { ...TRADING_DAY, ends_tomorrow: "07:30" };

/** A Saturday: Sunday follows. */
export const NO_MARKET: JobHours = { ...TRADING_DAY, pauses_today: false, ends_at: "07:30", ends_tomorrow: "07:30" };

export const HELD: JobToken = {
  state: "held",
  fetched_at_ms: at("08:31:38"),
  ends_at_ms: at("08:31:30", "2026-12-30"),
  next_at_ms: at("08:31:37", "2026-12-30"),
  why: null,
};

export const A_DAY: RequestsADay = { value: 1_00_000, least: 60_000, most: 1_20_000, documented: 1_00_000 };

export function step(name: string, done: number, of: number): CandleStep {
  return { step: name, done, of, with_candles: 0 };
}

export function candlesStatus(
  given: Partial<CandleProgress> | null,
  { nowMs = EVENING, isAlive = true, error = null }: { nowMs?: number; isAlive?: boolean; error?: string | null } = {},
): CandlesStatus {
  const progress: CandleProgress | null = given && {
    version: "0.5.0",
    written_at_ms: nowMs - 3_000,
    state: "asking",
    why: null,
    until_ms: null,
    pause: null,
    token: HELD,
    hours: TRADING_DAY,
    session: "2026-12-29",
    mcx_day: "2026-12-28",
    writes_from: null,
    current: null,
    steps: [],
    recent: [],
    requests: { today: 0, most: 80_000, per_second: 2.5, fastest: 2.5, refusals: 0 },
    week: null,
    troubles: [],
    ...given,
  };
  return { now_ms: nowMs, is_alive: isAlive, progress, error, requests_a_day: A_DAY };
}
