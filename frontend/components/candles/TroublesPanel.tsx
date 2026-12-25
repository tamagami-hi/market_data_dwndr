import { Panel } from "@/components/ui/Panel";
import type { CandleTrouble } from "@/lib/candles/api";
import { troubleName } from "@/lib/candles/view";
import { formatIndianNumber } from "@/lib/numberFormat";

const SHOWN_AT_ONCE = 6;
const TONE_CLASS = {
  neutral: "text-primary",
  success: "text-success",
  warning: "text-warning",
  danger: "text-danger",
} as const;

export function TroublesPanel({ troubles }: { troubles: CandleTrouble[] }) {
  return (
    <Panel title="Needs a look" subtitle="losses are counted at the end of a run" className="panel-compact">
      {troubles.length === 0 ? (
        <p className="p-3 text-sm text-secondary">Nothing so far: no loss, no failure and no restart by itself.</p>
      ) : (
        <ul className="divide-y divide-border">
          {troubles.map((trouble) => (
            <TroubleRow key={trouble.kind} trouble={trouble} />
          ))}
        </ul>
      )}
    </Panel>
  );
}

function TroubleRow({ trouble }: { trouble: CandleTrouble }) {
  const { title, severity } = troubleName(trouble);
  const first = trouble.names.slice(0, SHOWN_AT_ONCE);
  const more = trouble.names.slice(SHOWN_AT_ONCE);
  const unnamed = trouble.count - trouble.names.length;
  return (
    <li className="px-3 py-2.5">
      <p className={`text-sm font-medium ${TONE_CLASS[severity]}`}>
        {title} <span className="font-mono text-xs">({formatIndianNumber(trouble.count, 0)})</span>
      </p>
      <Names names={first} />
      {(more.length > 0 || unnamed > 0) && (
        <details className="mt-1">
          <summary className="min-h-11 cursor-pointer content-center text-xs text-accent sm:min-h-0">
            {formatIndianNumber(more.length + unnamed, 0)} more
          </summary>
          <Names names={more} />
          {unnamed > 0 && (
            <p className="mt-1 text-xs text-muted">
              and {formatIndianNumber(unnamed, 0)} that are not named here
            </p>
          )}
        </details>
      )}
    </li>
  );
}

function Names({ names }: { names: string[] }) {
  return (
    <ul className="mt-1 grid gap-x-6 gap-y-1 text-xs leading-relaxed text-secondary lg:grid-cols-2">
      {names.map((name, place) => (
        <li key={`${place}-${name}`} className="min-w-0 break-words">
          {name}
        </li>
      ))}
    </ul>
  );
}
