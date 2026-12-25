import type { CandleProgress, JobToken } from "@/lib/candles/api";
import { capitalised, exactClockAt } from "@/lib/candles/words";

const REFUSED_WORDS = "No code is sent for 15 minutes";
const WAITING_WORDS = "The login service has none yet";

/** Whether the job stands still for want of a token. An older job does not say. */
export function lacksToken(progress: CandleProgress): boolean {
  return progress.token?.state === "waiting" || progress.token?.state === "refused";
}

/** Why there is no token, and when the job tries again. */
export function whyNoToken(token: JobToken, nowMs: number): string {
  const why = token.why ?? (token.state === "refused" ? REFUSED_WORDS : WAITING_WORDS);
  const next = token.next_at_ms === null ? "" : ` Next try at ${exactClockAt(token.next_at_ms, nowMs)}.`;
  return `${capitalised(why)}.${next}`;
}
