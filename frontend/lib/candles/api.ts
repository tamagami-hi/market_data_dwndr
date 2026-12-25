"use client";

import { ApiError } from "@/lib/api";
import { getBackendUrl } from "@/lib/config";
import { OPERATOR_TOKEN_HEADER } from "@/lib/marketCalendar";

export type JobState = "asking" | "writing" | "waiting" | "quiet" | "no_account" | "stopped";

export interface CandleStep {
  step: string;
  done: number;
  of: number;
  with_candles: number;
}

export interface CandleWork extends CandleStep {
  title: string;
  since_ms: number;
}

export interface FinishedWork extends CandleWork {
  at_ms: number;
}

export interface CandleRequests {
  today: number;
  most: number;
  per_second: number;
  fastest: number;
  refusals: number;
}

export interface CandleWeek {
  monday: string;
  through: string;
  mcx_through: string;
  state: string;
  due: number;
  held: number;
  near_the_money: number;
  missing: Record<string, Record<string, number>>;
  waiting_files: number;
  soon: [number, number];
  since: string | null;
}

export interface CandleTrouble {
  kind: string;
  count: number;
  names: string[];
}

export interface JobToken {
  /** held: in hand. waiting: none yet. refused: the code was refused. none: not fetched yet. */
  state: "held" | "waiting" | "refused" | "none";
  fetched_at_ms: number | null;
  ends_at_ms: number | null;
  /** The next planned fetch, or the next try. */
  next_at_ms: number | null;
  why: string | null;
}

/** The job's hours today, as Indian clocks. A day without a market rests in the early morning alone. */
export interface JobHours {
  token_at: string;
  pause_from: string;
  pause_until: string;
  /** When last night's download ended, or ends. */
  ends_at: string;
  /** When tonight's does: later before a day without a market. */
  ends_tomorrow: string;
  pauses_today: boolean;
}

export interface CandleProgress {
  version: string;
  written_at_ms: number;
  state: JobState;
  why: string | null;
  until_ms: number | null;
  /** With state "quiet": the market's pause, or the one from the night's end to the token. */
  pause: "market" | "morning" | null;
  /** Null when the running job is a version that does not report it. So are the hours. */
  token: JobToken | null;
  hours: JobHours | null;
  session: string | null;
  mcx_day: string | null;
  writes_from: string | null;
  current: CandleWork | null;
  steps: CandleStep[];
  recent: FinishedWork[];
  requests: CandleRequests;
  week: CandleWeek | null;
  troubles: CandleTrouble[];
}

/** How many requests a day the job may send, as it is set, and what it may be set to. */
export interface RequestsADay {
  value: number;
  least: number;
  most: number;
  /** Dhan's own number for a day. */
  documented: number;
}

export interface CandlesStatus {
  now_ms: number;
  is_alive: boolean;
  progress: CandleProgress | null;
  error: string | null;
  /** Null when the backend is a version that cannot change it. */
  requests_a_day: RequestsADay | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** The backend checks every field; this only refuses an answer that is something else. */
function isCandlesStatus(value: unknown): value is CandlesStatus {
  if (!isRecord(value) || typeof value.now_ms !== "number") return false;
  if (typeof value.is_alive !== "boolean") return false;
  if (value.progress === null) return true;
  const progress = value.progress;
  return (
    isRecord(progress) &&
    typeof progress.state === "string" &&
    typeof progress.written_at_ms === "number" &&
    Array.isArray(progress.steps) &&
    Array.isArray(progress.recent) &&
    Array.isArray(progress.troubles) &&
    isRecord(progress.requests)
  );
}

/** An older job reports neither its token nor its hours: missing is said as null. */
function withNewFields(given: CandlesStatus): CandlesStatus {
  const { requests_a_day = null } = given as Partial<CandlesStatus>;
  const status = { ...given, requests_a_day };
  if (status.progress === null) return status;
  const { token = null, hours = null, pause = null } = status.progress as Partial<CandleProgress>;
  return { ...status, progress: { ...status.progress, token, hours, pause } };
}

export async function getCandlesStatus(signal?: AbortSignal): Promise<CandlesStatus> {
  const response = await fetch(`${getBackendUrl()}/api/candles`, { cache: "no-store", signal });
  if (!response.ok) {
    throw new ApiError(response.status, `${response.status} ${response.statusText}`);
  }
  const body: unknown = await response.json();
  if (!isCandlesStatus(body)) throw new ApiError(502, "The candle job's status was malformed.");
  return withNewFields(body);
}

/** Why a change was refused, in words for the operator. */
async function refusal(response: Response): Promise<string> {
  if (response.status === 401) return "Operator key was rejected.";
  const body: unknown = await response.json().catch(() => null);
  const detail = isRecord(body) ? body.detail : null;
  return typeof detail === "string" ? detail : `The change was refused (${response.status}).`;
}

/** The key is sent with this one change and kept nowhere. */
export async function saveRequestsADay(operatorKey: string, aDay: number): Promise<CandlesStatus> {
  const response = await fetch(`${getBackendUrl()}/api/candles/requests`, {
    method: "PUT",
    cache: "no-store",
    headers: { "Content-Type": "application/json", [OPERATOR_TOKEN_HEADER]: operatorKey },
    body: JSON.stringify({ a_day: aDay }),
  });
  if (!response.ok) throw new ApiError(response.status, await refusal(response));
  const body: unknown = await response.json();
  if (!isCandlesStatus(body)) throw new ApiError(502, "The candle job's status was malformed.");
  return withNewFields(body);
}
