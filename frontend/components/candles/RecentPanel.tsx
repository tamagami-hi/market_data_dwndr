import { Panel } from "@/components/ui/Panel";
import type { CandleProgress } from "@/lib/candles/api";
import { clockAt, stepName, workTitle } from "@/lib/candles/view";
import { formatIndianNumber } from "@/lib/numberFormat";

const MOST_SHOWN = 12;

export function RecentPanel({ progress, nowMs }: { progress: CandleProgress; nowMs: number }) {
  const shown = progress.recent.slice(0, MOST_SHOWN);
  return (
    <Panel title="Just downloaded" subtitle="newest first" className="panel-compact">
      {shown.length === 0 ? (
        <p className="p-3 text-xs text-muted">Nothing since the job was started.</p>
      ) : (
        <ul className="divide-y divide-border">
          {shown.map((work) => (
            <li
              key={`${work.at_ms}-${work.step}-${work.title}`}
              className="flex items-baseline justify-between gap-3 px-3 py-2"
            >
              <span className="min-w-0">
                <span className="block truncate text-sm text-primary">{workTitle(work.title)}</span>
                <span className="block text-xs text-muted">{stepName(work.step)}</span>
              </span>
              <span className="shrink-0 text-right text-xs text-secondary">
                <span className="block font-mono">{clockAt(work.at_ms, nowMs)}</span>
                <span className="block text-muted">
                  {formatIndianNumber(work.with_candles, 0)} of {formatIndianNumber(work.done, 0)} with candles
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
