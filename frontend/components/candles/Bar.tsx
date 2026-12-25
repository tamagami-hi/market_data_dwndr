import { percent } from "@/lib/candles/view";
import { formatIndianNumber } from "@/lib/numberFormat";

/** A progress bar that says its numbers to a screen reader as well. */
export function Bar({
  label,
  done,
  of,
  isMuted = false,
  className = "h-1.5",
}: {
  label: string;
  done: number;
  of: number;
  isMuted?: boolean;
  className?: string;
}) {
  const share = percent(done, of);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.floor(share)}
      aria-valuetext={`${formatIndianNumber(done, 0)} of ${formatIndianNumber(of, 0)}`}
      className={`overflow-hidden rounded bg-surface-3 ${className}`}
    >
      <div
        className={`h-full rounded transition-[width] duration-500 motion-reduce:transition-none ${
          share >= 100 ? "bg-success" : isMuted ? "bg-border-strong" : "bg-accent"
        }`}
        style={{ width: `${share}%` }}
      />
    </div>
  );
}
