/** A moment of 28 December 2026 in India, a trading day: at("08:31:37"). */
const at = (clock, day = "2026-12-28") => Date.parse(`${day}T${clock}+05:30`);

const NAMES = ["HDFCBANK", "RELIANCE", "TCS", "INFY", "SBIN", "ITC", "GVT&D", "HEROMOTOCO", "HAL", "LT", "ACC", "BEL"];
const STEPS = [
  ["index spots", 166, 166],
  ["nearest expiries", 3_689, 21_511],
  ["futures", 0, 1_326],
  ["cash stocks", 0, 3_300],
  ["MCX", 0, 3_673],
  ["all other expiries", 0, 106_577],
];

/** What GET /api/candles answers in the evening of a trading day, with a token in hand. */
export function candlesAnswer(given = {}) {
  const now = at("20:14:05");
  const work = { step: "nearest expiries", done: 64, of: 94, with_candles: 39, since_ms: now - 30_000 };
  return {
    now_ms: now,
    is_alive: true,
    error: null,
    requests_a_day: { value: 100_000, least: 60_000, most: 120_000, documented: 100_000 },
    progress: {
      version: "0.5.0",
      written_at_ms: now - 1_000,
      state: "asking",
      why: null,
      until_ms: null,
      pause: null,
      token: {
        state: "held",
        fetched_at_ms: at("08:31:38"),
        ends_at_ms: at("08:31:30", "2026-12-29"),
        next_at_ms: at("08:31:37", "2026-12-29"),
        why: null,
      },
      hours: { token_at: "08:31:37", pause_from: "09:00", pause_until: "16:00", ends_at: "06:00", ends_tomorrow: "06:00", pauses_today: true },
      session: "2026-12-28",
      mcx_day: "2026-12-24",
      writes_from: null,
      current: { ...work, title: "NSE HINDZINC 2026-12-29" },
      steps: STEPS.map(([step, done, of]) => ({ step, done, of, with_candles: Math.floor(done / 2) })),
      recent: NAMES.map((name, place) => ({
        ...work,
        title: `NSE ${name} 2026-12-29`,
        at_ms: now - (place + 1) * 60_000,
      })),
      requests: { today: 18_847, most: 80_000, per_second: 2.5, fastest: 2.5, refusals: 0 },
      week: {
        monday: "2026-12-28",
        through: "2026-12-28",
        mcx_through: "2026-12-24",
        state: "Not complete yet; there is time until 3 January.",
        due: 158_310,
        held: 18_146,
        near_the_money: 0,
        missing: { "not asked yet": { "NSE options": 74_111, "BSE options": 42_698, "MCX options": 18_554 } },
        waiting_files: 0,
        soon: [53_847, 35_867],
        since: "2026-12-25",
      },
      troubles: [],
      ...given,
    },
  };
}

export const HOLIDAY_HOURS = {
  token_at: "08:31:37",
  pause_from: "09:00",
  pause_until: "16:00",
  ends_at: "07:30",
  ends_tomorrow: "07:30",
  pauses_today: false,
};
