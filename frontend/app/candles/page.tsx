"use client";

import { NowPanel } from "@/components/candles/NowPanel";
import { RecentPanel } from "@/components/candles/RecentPanel";
import { StepsPanel } from "@/components/candles/StepsPanel";
import { TokenPanel } from "@/components/candles/TokenPanel";
import { TroublesPanel } from "@/components/candles/TroublesPanel";
import { WeekPanel } from "@/components/candles/WeekPanel";
import { PageFrame } from "@/components/ui/PageFrame";
import { PageHeader } from "@/components/ui/PageHeader";
import { StateMessage } from "@/components/ui/StateMessage";
import { StatusIndicator } from "@/components/ui/StatusIndicator";
import { useCandlesStatus } from "@/hooks/useCandlesStatus";
import { headline, isDownloading } from "@/lib/candles/view";

export default function CandlesPage() {
  const { status, hasFailed } = useCandlesStatus();

  const now = status ? headline(status) : null;
  const progress = status?.progress ?? null;

  return (
    <PageFrame>
      <PageHeader
        title="Dhan Candles"
        eyebrow="Daily 1-minute download"
        description="What is being downloaded now, how far the day and the week are, and what needs a look."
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
            <>
              {/* How long this one is depends on the night, so it stands alone: beside
                  another panel it would leave a hole. */}
              <TroublesPanel troubles={progress.troubles} />
              <div className="grid gap-3 lg:grid-cols-2">
                <StepsPanel progress={progress} isRunning={isDownloading(status)} />
                <div className="grid min-w-0 gap-3 lg:grid-rows-[auto_1fr]">
                  <TokenPanel status={status} />
                  <WeekPanel progress={progress} />
                </div>
              </div>
              <RecentPanel progress={progress} nowMs={status.now_ms} />
            </>
          )}
        </>
      )}
    </PageFrame>
  );
}
