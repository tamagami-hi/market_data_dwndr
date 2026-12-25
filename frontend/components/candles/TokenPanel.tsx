import { HoursStrip } from "@/components/candles/HoursStrip";
import { Metric } from "@/components/ui/Metric";
import { Panel } from "@/components/ui/Panel";
import type { CandlesStatus } from "@/lib/candles/api";
import { tokenFact, validUntilFact } from "@/lib/candles/facts";

export function TokenPanel({ status }: { status: CandlesStatus }) {
  return (
    <Panel title="Token and hours" subtitle="every day" className="panel-compact">
      <div className="space-y-2 p-3">
        <div className="grid gap-2 sm:grid-cols-2">
          <Metric compact {...tokenFact(status)} />
          <Metric compact {...validUntilFact(status)} />
        </div>
        <HoursStrip
          hours={status.progress?.hours ?? null}
          nowMs={status.now_ms}
          isRunning={status.is_alive}
          width="half"
        />
      </div>
    </Panel>
  );
}
