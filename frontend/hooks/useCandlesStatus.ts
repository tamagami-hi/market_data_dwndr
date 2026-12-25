"use client";

import { useEffect, useRef, useState } from "react";

import { createPollController } from "@/hooks/polling";
import { getCandlesStatus, type CandlesStatus } from "@/lib/candles/api";

const FAST_POLL_MS = 3_000;
const SLOW_POLL_MS = 15_000;
const TIMEOUT_MS = 10_000;

export interface CandlesPoll {
  /** The last answer; it stays when a later request fails. */
  status: CandlesStatus | null;
  hasFailed: boolean;
}

function isBusy(status: CandlesStatus | null): boolean {
  const state = status?.progress?.state;
  return Boolean(status?.is_alive) && (state === "asking" || state === "writing");
}

/** Asks for the candle job's progress: often while it works, seldom while it rests. */
export function useCandlesStatus(): CandlesPoll {
  const [status, setStatus] = useState<CandlesStatus | null>(null);
  const [hasFailed, setHasFailed] = useState(false);
  const latest = useRef<CandlesStatus | null>(null);

  useEffect(() => {
    let isMounted = true;
    const controller = createPollController({
      intervalMs: () => (isBusy(latest.current) ? FAST_POLL_MS : SLOW_POLL_MS),
      errorIntervalMs: () => FAST_POLL_MS,
      isPaused: () => document.hidden,
      timeoutMs: TIMEOUT_MS,
      onTimeout: () => {
        if (isMounted) setHasFailed(true);
      },
      task: async (signal) => {
        try {
          const next = await getCandlesStatus(signal);
          if (!isMounted) return;
          latest.current = next;
          setStatus(next);
          setHasFailed(false);
        } catch (error) {
          const isAborted = error instanceof DOMException && error.name === "AbortError";
          if (isMounted && !isAborted) setHasFailed(true);
          throw error;
        }
      },
    });
    const handleVisibility = () => {
      if (!document.hidden) controller.resume();
    };
    controller.start();
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      isMounted = false;
      document.removeEventListener("visibilitychange", handleVisibility);
      controller.stop();
    };
  }, []);

  return { status, hasFailed };
}
