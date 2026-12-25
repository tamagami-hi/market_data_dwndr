import { Bar } from "@/components/candles/Bar";
import { Panel } from "@/components/ui/Panel";
import type { CandleProgress, CandleStep } from "@/lib/candles/api";
import { percent, REST_STEP, stepName } from "@/lib/candles/view";
import { shortDay } from "@/lib/candles/words";
import { formatIndianNumber } from "@/lib/numberFormat";

export function StepsPanel({ progress, isRunning }: { progress: CandleProgress; isRunning: boolean }) {
  const active = isRunning ? progress.current?.step : undefined;
  const session = progress.session ? `trading day ${shortDay(progress.session, true)}` : undefined;
  return (
    <Panel title="Step by step" subtitle={session} className="panel-compact">
      {progress.steps.length === 0 ? (
        <p className="grid flex-1 place-items-center p-3 text-xs text-muted">The plan is made when the next download begins.</p>
      ) : (
        <ol className="flex flex-1 flex-col divide-y divide-border">
          {progress.steps.map((step) => (
            <StepRow key={step.step} step={step} isActive={step.step === active} />
          ))}
        </ol>
      )}
    </Panel>
  );
}

function StepRow({ step, isActive }: { step: CandleStep; isActive: boolean }) {
  const isDone = step.done >= step.of;
  const isBegun = step.done > 0;
  const name = stepName(step.step);
  const count = `${formatIndianNumber(step.done, 0)} of ${formatIndianNumber(step.of, 0)}`;
  return (
    <li
      aria-current={isActive ? "step" : undefined}
      className={`grid flex-1 content-center gap-1.5 px-3 py-2 ${isActive ? "bg-surface-2" : ""}`}
    >
      <div className="flex items-baseline justify-between gap-3">
        <span
          className={`min-w-0 text-sm ${
            isActive ? "font-semibold text-accent" : isBegun ? "text-primary" : "text-secondary"
          }`}
        >
          {name}
          {isActive && <span className="ml-2 text-xs font-normal text-secondary">now</span>}
        </span>
        <span className={`shrink-0 font-mono text-xs ${isDone ? "text-success" : "text-secondary"}`}>
          {isDone
            ? `${formatIndianNumber(step.done, 0)} done`
            : isBegun
              ? `${formatIndianNumber(percent(step.done, step.of), 1)}%`
              : `${formatIndianNumber(step.of, 0)} to come`}
        </span>
      </div>
      <Bar label={name} done={step.done} of={step.of} isMuted={!isActive} />
      {(isActive || (isBegun && !isDone)) && (
        <div className="flex justify-between gap-3 text-xs text-muted">
          <span className="font-mono">{count}</span>
          <span>{formatIndianNumber(step.with_candles, 0)} with candles</span>
        </div>
      )}
      {step.step === REST_STEP && !isBegun && (
        <p className="text-xs text-muted">No day file waits for these. They fill the nights and the weekend.</p>
      )}
    </li>
  );
}
