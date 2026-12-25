import { Bar } from "@/components/candles/Bar";
import { Metric } from "@/components/ui/Metric";
import { Panel } from "@/components/ui/Panel";
import type { CandlesStatus } from "@/lib/candles/api";
import {
  clockAt,
  eveningSums,
  headline,
  isSameDay,
  percent,
  roughly,
  shortDay,
  sumAtWork,
  timeLeft,
} from "@/lib/candles/view";
import { formatIndianNumber, formatIstClock } from "@/lib/numberFormat";

const TITLE_CLASS = {
  neutral: "text-primary",
  success: "text-primary",
  warning: "text-warning",
  danger: "text-danger",
} as const;

function whole(value: number): string {
  return formatIndianNumber(value, 0);
}

export function NowPanel({ status }: { status: CandlesStatus }) {
  const { progress, now_ms: nowMs } = status;
  const now = headline(status);
  const isAsking = status.is_alive && progress?.state === "asking";
  const current = isAsking ? progress.current : null;
  return (
    <Panel
      title="Now"
      subtitle={progress ? `reported at ${formatIstClock(progress.written_at_ms)}` : undefined}
      className="panel-compact"
    >
      <div className="space-y-3 p-3 sm:p-4">
        <div aria-live="polite">
          {now.detail && current && <p className="label text-accent">{now.detail}</p>}
          <p className={`text-xl font-semibold tracking-tight sm:text-2xl ${TITLE_CLASS[now.severity]}`}>
            {now.title}
          </p>
          {now.detail && !current && <p className="mt-1 max-w-3xl text-sm text-secondary">{now.detail}</p>}
        </div>
        {current && (
          <div className="space-y-1.5">
            <Bar label="The current download" done={current.done} of={current.of} className="h-2" />
            <div className="flex flex-wrap justify-between gap-x-4 text-xs text-secondary">
              <span className="font-mono">
                {whole(current.done)} of {whole(current.of)} instruments
              </span>
              <span>
                {whole(current.with_candles)} with candles, since {clockAt(current.since_ms, nowMs)}
              </span>
            </div>
          </div>
        )}
      </div>
      {progress && <Facts status={status} />}
    </Panel>
  );
}

function Facts({ status }: { status: CandlesStatus }) {
  const progress = status.progress;
  if (progress === null) return null;
  const { requests } = progress;
  const { needed } = eveningSums(progress.steps);
  const atWork = sumAtWork(progress);
  const isAsking = status.is_alive && progress.state === "asking";
  const left = isAsking ? timeLeft(atWork.sum, requests.per_second) : null;
  const isSlowed = requests.per_second > 0 && requests.per_second < requests.fastest;
  return (
    <div className="grid grid-cols-2 gap-2 border-t border-border p-3 lg:grid-cols-4">
      <Metric
        compact
        label={progress.session ? `For the files of ${shortDay(progress.session)}` : "For the day files"}
        value={needed.of > 0 ? `${formatIndianNumber(percent(needed.done, needed.of), 1)}%` : "--"}
        detail={needed.of > 0 ? `${whole(needed.done)} of ${whole(needed.of)} instruments` : "nothing asked yet"}
        severity={needed.of > 0 && needed.done >= needed.of ? "success" : "neutral"}
      />
      <Metric
        compact
        label="Time left"
        value={left === null ? "--" : roughly(left)}
        detail={
          left === null
            ? "shown while it downloads"
            : atWork.isNeeded
              ? "for the day files, at this speed"
              : "for the other expiries, at this speed"
        }
      />
      <Metric
        compact
        label={isSameDay(progress.written_at_ms, status.now_ms) ? "Requests today" : "Requests the day before"}
        value={whole(requests.today)}
        detail={`of ${whole(requests.most)} a day`}
        severity={requests.most > 0 && requests.today >= requests.most ? "warning" : "neutral"}
      />
      <Metric
        compact
        label="Speed"
        value={`${formatIndianNumber(requests.per_second, 1)}/s`}
        detail={
          isSlowed
            ? `slowed from ${formatIndianNumber(requests.fastest, 1)}/s, Dhan refused ${requests.refusals} times`
            : "full speed"
        }
        severity={isSlowed ? "warning" : "neutral"}
      />
    </div>
  );
}
