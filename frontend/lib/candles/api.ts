"use client";

import { ApiError } from "@/lib/api";
import { getBackendUrl } from "@/lib/config";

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

export interface CandleProgress {
  version: string;
  written_at_ms: number;
  state: JobState;
  why: string | null;
  until_ms: number | null;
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

export interface CandlesStatus {
  now_ms: number;
  is_alive: boolean;
  progress: CandleProgress | null;
  error: string | null;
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

export async function getCandlesStatus(signal?: AbortSignal): Promise<CandlesStatus> {
  const response = await fetch(`${getBackendUrl()}/api/candles`, { cache: "no-store", signal });
  if (!response.ok) {
    throw new ApiError(response.status, `${response.status} ${response.statusText}`);
  }
  const body: unknown = await response.json();
  if (!isCandlesStatus(body)) throw new ApiError(502, "The candle job's status was malformed.");
  return body;
}
