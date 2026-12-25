import Link from "next/link";

import { HoursStrip } from "@/components/candles/HoursStrip";
import { RequestsForm } from "@/components/candles/RequestsForm";
import { Metric } from "@/components/ui/Metric";
import { Panel } from "@/components/ui/Panel";
import { StateMessage } from "@/components/ui/StateMessage";
import type { CandlesPoll } from "@/hooks/useCandlesStatus";
import type { CandleProgress, CandlesStatus } from "@/lib/candles/api";
import { dayFilesFact, downloadFact, restartLine, tokenFact, validUntilFact } from "@/lib/candles/facts";
import { headline } from "@/lib/candles/view";
import { minuteClock } from "@/lib/candles/words";

/** The candle job on the Downloader page: its token, its download and its hours. */
export function DhanPanel({ status, hasFailed }: CandlesPoll) {
  const progress = status?.progress ?? null;
  return (
    <Panel
      title="Historical candles from Dhan"
      subtitle={progress ? `at ${minuteClock(progress.written_at_ms)}` : undefined}
      action={
        <Link
          href="/candles"
          aria-label="Details on the Dhan Candles page"
          className="inline-flex shrink-0 items-center text-xs font-semibold text-accent hover:text-primary"
        >
          Details
        </Link>
      }
      className="panel-compact"
    >
      {status && progress ? (
        <DhanFacts status={status} progress={progress} hasFailed={hasFailed} />
      ) : (
        <div className="p-3">
          <NoProgress status={status} hasFailed={hasFailed} />
        </div>
      )}
    </Panel>
  );
}

function NoProgress({ status, hasFailed }: CandlesPoll) {
  if (status) {
    const now = headline(status);
    return (
      <StateMessage title={now.title} severity={now.severity}>
        {now.detail}
      </StateMessage>
    );
  }
  if (!hasFailed) return <StateMessage title="Loading the candle job's progress" />;
  return (
    <StateMessage title="The candle job's progress could not be loaded" severity="warning">
      This page tries again every few seconds. What it says about Kite is not affected.
    </StateMessage>
  );
}

function DhanFacts({
  status,
  progress,
  hasFailed,
}: {
  status: CandlesStatus;
  progress: CandleProgress;
  hasFailed: boolean;
}) {
  const facts = [tokenFact(status), validUntilFact(status), downloadFact(status), dayFilesFact(progress)];
  const restarts = restartLine(progress);
  return (
    <>
      <div className="grid gap-3 p-3 sm:grid-cols-2 lg:grid-cols-4">
        {facts.map((fact) => (
          <Metric key={fact.label} {...fact} />
        ))}
      </div>
      <div className="space-y-2 border-t border-border p-3">
        <HoursStrip hours={progress.hours} nowMs={status.now_ms} isRunning={status.is_alive} width="wide" />
        {restarts && <p className="text-xs text-warning">{restarts}</p>}
        {hasFailed && (
          <p role="status" className="text-xs text-warning">
            The last request failed, so this is the last answer. This page tries again every few seconds.
          </p>
        )}
      </div>
      <RequestsForm status={status} />
    </>
  );
}
