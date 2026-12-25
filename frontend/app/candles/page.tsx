"use client";

import { useEffect, useRef, useState } from "react";

import { NowPanel } from "@/components/candles/NowPanel";
import { RecentPanel } from "@/components/candles/RecentPanel";
import { StepsPanel } from "@/components/candles/StepsPanel";
import { TroublesPanel } from "@/components/candles/TroublesPanel";
import { WeekPanel } from "@/components/candles/WeekPanel";
import { PageFrame } from "@/components/ui/PageFrame";
import { PageHeader } from "@/components/ui/PageHeader";
import { StateMessage } from "@/components/ui/StateMessage";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { createPollController } from "@/hooks/polling";
import { getCandlesStatus, type CandlesStatus } from "@/lib/candles/api";
import { headline } from "@/lib/candles/view";

const FAST_POLL_MS = 3_000;
const SLOW_POLL_MS = 15_000;
const TIMEOUT_MS = 10_000;

function isBusy(status: CandlesStatus | null): boolean {
  const state = status?.progress?.state;
  return Boolean(status?.is_alive) && (state === "asking" || state === "writing");
}

export default function CandlesPage() {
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

  const now = status ? headline(status) : null;
  const progress = status?.progress ?? null;

  return (
    <PageFrame>
      <PageHeader
        title="Dhan Candles"
        eyebrow="Nightly 1-minute download"
        description="What is being downloaded now, how far the evening and the week are, and what needs a look."
        actions={now ? <StatusIndicator label={now.label} severity={now.severity} /> : undefined}
      />
      {hasFailed && (
        <StateMessage title="Backend unreachable" severity="danger" role="alert">
          {status
            ? "What follows is the last answer. This page tries again every few seconds."
            : "The candle job's progress could not be loaded. This page tries again every few seconds."}
        </StateMessage>
      )}
      {!status && !hasFailed && <StateMessage title="Loading the candle job's progress" />}
      {status && (
        <>
          <NowPanel status={status} />
          {progress && (
            <div className="grid items-start gap-3 lg:grid-cols-12">
              <div className="grid min-w-0 content-start gap-3 lg:col-span-7">
                <StepsPanel progress={progress} isRunning={status.is_alive && progress.state === "asking"} />
                <RecentPanel progress={progress} nowMs={status.now_ms} />
              </div>
              <div className="grid min-w-0 content-start gap-3 lg:col-span-5">
                <TroublesPanel troubles={progress.troubles} />
                <WeekPanel progress={progress} />
              </div>
            </div>
          )}
        </>
      )}
    </PageFrame>
  );
}
