import { Panel } from "@/components/ui/Panel";
import type { CandleProgress } from "@/lib/candles/api";
import { stepName, workTitle } from "@/lib/candles/view";
import { clockAt } from "@/lib/candles/words";
import { formatIndianNumber } from "@/lib/numberFormat";

/** Fills the rows of one, two and three columns alike. */
const MOST_SHOWN = 12;

export function RecentPanel({ progress, nowMs }: { progress: CandleProgress; nowMs: number }) {
  const shown = progress.recent.slice(0, MOST_SHOWN);
  return (
    <Panel title="Just downloaded" subtitle="newest first" className="panel-compact">
      {shown.length === 0 ? (
        <p className="p-3 text-xs text-muted">Nothing since the job was started.</p>
      ) : (
        <ul className="grid grid-cols-1 gap-2 p-3 md:grid-cols-2 lg:grid-cols-3">
          {shown.map((work) => (
            <li
              key={`${work.at_ms}-${work.step}-${work.title}`}
              className="min-w-0 rounded-lg border border-border px-2 py-1.5"
            >
              <span className="flex items-baseline justify-between gap-3">
                <span className="truncate text-sm text-primary">{workTitle(work.title)}</span>
                <span className="shrink-0 font-mono text-xs text-secondary">{clockAt(work.at_ms, nowMs)}</span>
              </span>
              <span className="flex items-baseline justify-between gap-3 text-xs text-muted">
                <span className="truncate">{stepName(work.step)}</span>
                <span className="shrink-0">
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
