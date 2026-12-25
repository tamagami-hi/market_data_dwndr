"use client";

import { useState, type FormEvent } from "react";

import { BUTTON_CLASS, Field, INPUT_CLASS, PRIMARY_BUTTON_CLASS } from "@/components/calendar/CalendarForms";
import { saveRequestsADay, type CandlesStatus, type RequestsADay } from "@/lib/candles/api";
import { formatIndianNumber } from "@/lib/numberFormat";

const whole = (value: number) => formatIndianNumber(value, 0);

/** The job's requests a day, and the form that changes them. */
export function RequestsForm({ status }: { status: CandlesStatus }) {
  const [saved, setSaved] = useState<CandlesStatus | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  // What was just saved holds until the page has asked again.
  const newest = saved !== null && saved.now_ms > status.now_ms ? saved : status;
  const allowed = newest.requests_a_day;
  if (allowed === null) return null;

  const today = status.progress?.requests.today;
  return (
    <div className="border-t border-border p-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 text-sm text-secondary">
          <span className="font-mono font-semibold text-primary">{whole(allowed.value)}</span> requests a day at most
          {today !== undefined && <span className="text-muted">, {whole(today)} sent today</span>}
        </p>
        {!isOpen && (
          <button type="button" className={BUTTON_CLASS} onClick={() => setIsOpen(true)}>
            Change the limit
          </button>
        )}
      </div>
      {isOpen && (
        <ChangeForm
          allowed={allowed}
          onSaved={(next) => {
            setSaved(next);
            setIsOpen(false);
          }}
          onCancel={() => setIsOpen(false)}
        />
      )}
      {!isOpen && saved !== null && (
        <p role="status" className="mt-2 text-xs text-success">
          Saved. The job follows it within half a minute.
        </p>
      )}
    </div>
  );
}

function ChangeForm({
  allowed,
  onSaved,
  onCancel,
}: {
  allowed: RequestsADay;
  onSaved: (status: CandlesStatus) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(String(allowed.value));
  const [operatorKey, setOperatorKey] = useState("");
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const isOver = Number(value) > allowed.documented;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setIsBusy(true);
    setProblem(null);
    try {
      onSaved(await saveRequestsADay(operatorKey, Number(value)));
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The change could not be saved.");
      setIsBusy(false);
      // One key entry per change, accepted or not.
      setOperatorKey("");
    }
  }

  return (
    <form onSubmit={handleSubmit} aria-label="Requests a day" className="mt-3 grid gap-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Requests a day" hint={`From ${whole(allowed.least)} to ${whole(allowed.most)}. Dhan's own limit is ${whole(allowed.documented)}, for all programs on the account together.`}>
          <input
            type="number"
            inputMode="numeric"
            required
            min={allowed.least}
            max={allowed.most}
            step={1}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            className={INPUT_CLASS}
          />
        </Field>
        <Field label="Operator key" hint="RELEASE_MAINTENANCE_TOKEN from the backend .env. Used for this one change and not kept.">
          <input
            type="password"
            autoComplete="off"
            required
            value={operatorKey}
            onChange={(e) => setOperatorKey(e.target.value)}
            className={INPUT_CLASS}
          />
        </Field>
      </div>
      {isOver && (
        <p className="text-xs text-warning">
          Over {whole(allowed.documented)} the job sends one request first. If Dhan answers, it carries on; if not, it
          stops for the day. Dhan warns that it may block an account for too many requests.
        </p>
      )}
      {problem && (
        <p role="alert" className="text-xs text-danger">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        <button type="submit" disabled={isBusy} className={PRIMARY_BUTTON_CLASS}>
          Save the limit
        </button>
        <button type="button" disabled={isBusy} className={BUTTON_CLASS} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
