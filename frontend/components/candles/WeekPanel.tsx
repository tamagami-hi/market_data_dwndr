import { Bar } from "@/components/candles/Bar";
import { Panel } from "@/components/ui/Panel";
import type { CandleProgress } from "@/lib/candles/api";
import { missingLines, percent } from "@/lib/candles/view";
import { shortDay } from "@/lib/candles/words";
import { formatIndianNumber } from "@/lib/numberFormat";

export function WeekPanel({ progress }: { progress: CandleProgress }) {
  const { week } = progress;
  return (
    <Panel title="The week" subtitle={week ? `from ${shortDay(week.monday, true)}` : undefined} className="panel-compact">
      {week === null ? (
        <p className="p-3 text-xs text-muted">The week is counted once the list of the day is read.</p>
      ) : (
        <div className="flex flex-1 flex-col justify-between gap-3 p-3">
          <div>
            <div className="mb-1.5 flex items-baseline justify-between gap-3">
              <span className="font-mono text-lg font-semibold text-primary">
                {formatIndianNumber(percent(week.held, week.due), 1)}%
              </span>
              <span className="font-mono text-xs text-secondary">
                {formatIndianNumber(week.held, 0)} of {formatIndianNumber(week.due, 0)} instruments
              </span>
            </div>
            <Bar label="The week" done={week.held} of={week.due} className="h-2" />
          </div>
          <p className="text-sm text-secondary">{week.state}</p>
          <dl className="space-y-2 text-xs">
            {missingLines(week.missing).map((line) => (
              <div key={line.why}>
                <dt className="text-primary">
                  {line.why}: <span className="font-mono">{formatIndianNumber(line.total, 0)}</span>
                </dt>
                <dd className="mt-0.5 text-muted">{line.kinds}</dd>
              </div>
            ))}
            {week.near_the_money > 0 && (
              <div>
                <dt className="text-primary">
                  Held only near the money: <span className="font-mono">{formatIndianNumber(week.near_the_money, 0)}</span>
                </dt>
              </div>
            )}
          </dl>
          {week.since && (
            <p className="text-xs text-muted">
              The job began on {shortDay(week.since)}. What expired before is not counted.
            </p>
          )}
        </div>
      )}
      <p className="mt-auto border-t border-border px-3 py-2 text-xs text-muted">
        {progress.writes_from
          ? `It writes day files from ${shortDay(progress.writes_from, true)} on.`
          : "It keeps Dhan's answers and writes no day file yet: DHAN_CANDLES_FROM is not set."}
      </p>
    </Panel>
  );
}
