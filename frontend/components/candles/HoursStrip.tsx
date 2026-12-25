import type { JobHours } from "@/lib/candles/api";
import { dayParts, hoursLine } from "@/lib/candles/hours";

/** The same gaps and insets as the tiles above it, so that the edges line up. */
const TILES = { wide: { gap: "gap-3", inset: "px-3 py-2" }, half: { gap: "gap-2", inset: "px-2 py-1.5" } } as const;
const COLUMNS = {
  2: { wide: "sm:grid-cols-2", half: "sm:grid-cols-2" },
  3: { wide: "sm:grid-cols-3", half: "sm:grid-cols-3" },
  4: { wide: "sm:grid-cols-2 lg:grid-cols-4", half: "sm:grid-cols-2" },
} as const;

/** The day's hours as equal tiles, with the present one marked while the job runs. */
export function HoursStrip({
  hours,
  nowMs,
  isRunning,
  width,
}: {
  hours: JobHours | null;
  nowMs: number;
  isRunning: boolean;
  width: "wide" | "half";
}) {
  if (hours === null) {
    return <p className="text-xs text-muted">The running job does not report its hours: it is an older version.</p>;
  }
  const parts = dayParts(hours, nowMs);
  const columns = COLUMNS[parts.length as keyof typeof COLUMNS][width];
  return (
    <div className="space-y-2">
      <ol aria-label="The day's hours" className={`grid grid-cols-1 ${TILES[width].gap} ${columns}`}>
        {parts.map((part) => {
          const isMarked = isRunning && part.isNow;
          return (
            <li
              key={part.time}
              aria-current={isMarked ? "time" : undefined}
              className={`rounded-lg border text-xs ${TILES[width].inset} ${
                isMarked ? "border-border-strong bg-surface-2" : "border-border"
              }`}
            >
              <span className={`block font-mono ${isMarked ? "font-semibold text-accent" : "text-primary"}`}>
                {part.time}
                {isMarked && <span className="ml-2 font-sans font-normal text-secondary">now</span>}
              </span>
              <span className="mt-0.5 block text-muted">{part.what}</span>
            </li>
          );
        })}
      </ol>
      <p className="text-xs text-muted">{hoursLine(hours)}</p>
    </div>
  );
}
