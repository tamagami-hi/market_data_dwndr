import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import DownloaderPage from "@/app/login/page";
import type { CandlesStatus } from "@/lib/candles/api";
import { at, candlesStatus, HELD, NO_MARKET, step } from "@/test/fixtures/candles";

const AUTH = {
  configured: true,
  authenticated: true,
  external_token_source_configured: true,
  capture_ready: true,
  trading_date: "2026-12-29",
  market_phase: "OPEN",
  risk_free_rate: 0.06,
  capture: { available: true, running: true, tokens: 400, trading_date: "2026-12-29" },
  automation: { phase: "capture_window", last_action: "Capture online", capture_window: ["09:10", "15:40"] },
};

function json(body: unknown, code = 200): Response {
  return new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
}

function serve(candles: () => Response): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => (String(url).endsWith("/api/candles") ? candles() : json(AUTH))),
  );
}

async function dhanPanel(): Promise<HTMLElement> {
  const heading = await screen.findByRole("heading", { name: "Historical candles from Dhan" });
  return heading.closest("section")!;
}

function show(candles: CandlesStatus): Promise<HTMLElement> {
  serve(() => json(candles));
  render(<DownloaderPage />);
  return dhanPanel();
}

beforeEach(() => serve(() => json(candlesStatus({}))));
afterEach(() => vi.unstubAllGlobals());

test("the page tells how the Dhan token, the download and the day's hours stand", async () => {
  const current = { ...step("futures", 3, 40), title: "NSE NIFTY 2026-12-29", since_ms: at("19:58") };
  const panel = await show(candlesStatus({ current, steps: [step("futures", 50, 100)] }));

  expect(await within(panel).findByText("fetched")).toBeInTheDocument();
  expect(within(panel).getByText("today at 08:31:38")).toBeInTheDocument();
  expect(within(panel).getByText("tomorrow, next fetch at 08:31:37")).toBeInTheDocument();
  expect(within(panel).getByText("downloading")).toBeInTheDocument();
  expect(within(panel).getByText("NSE NIFTY, expiry 29 Dec")).toBeInTheDocument();
  expect(within(panel).getByText("50.0%")).toBeInTheDocument();
  expect(within(panel).getAllByRole("listitem")).toHaveLength(4);
  expect(within(panel).getByRole("listitem", { current: "time" })).toHaveTextContent("16:00 to 06:00");
  expect(within(panel).getByRole("link", { name: /^Details/ })).toHaveAttribute("href", "/candles");
});

test("a day without a market is said to rest for the login alone", async () => {
  const panel = await show(candlesStatus({ hours: NO_MARKET }, { nowMs: at("07:00") }));

  expect(await within(panel).findByText(/^No market today: the download rests only for the morning's login, from 07:30/)).toBeInTheDocument();
  expect(within(panel).queryByText(/^Pause/)).not.toBeInTheDocument();
  expect(within(panel).getByText("Rest for the morning's login")).toBeInTheDocument();
  expect(within(panel).getByRole("listitem", { current: "time" })).toHaveTextContent("Until 07:30");
});

test("an older job that reports neither token nor hours is still shown", async () => {
  const older = candlesStatus({ token: HELD });
  const { token, hours, pause, ...progress } = older.progress!;
  expect([token, hours, pause]).not.toContain(undefined);
  serve(() => json({ ...older, progress }));
  render(<DownloaderPage />);
  const panel = await dhanPanel();

  expect(await within(panel).findByText("not reported")).toBeInTheDocument();
  expect(within(panel).getByText(/does not report its hours/)).toBeInTheDocument();
  expect(within(panel).getByText("downloading")).toBeInTheDocument();
});

test("a dead job marks no hour as the present one", async () => {
  const panel = await show(candlesStatus({}, { isAlive: false }));

  expect(await within(panel).findByText("not running")).toBeInTheDocument();
  expect(within(panel).queryByRole("listitem", { current: "time" })).not.toBeInTheDocument();
});

test.each([
  ["cannot be loaded", () => json({ detail: "gone" }, 503), "The candle job's progress could not be loaded"],
  ["is not there", () => json(candlesStatus(null)), "The candle job has not reported yet"],
  ["is something else", () => json({ hello: 1 }), "The candle job's progress could not be loaded"],
])("when the candle job's data %s, the Kite part is as before", async (_, candles, words) => {
  serve(candles);
  render(<DownloaderPage />);
  const panel = await dhanPanel();

  expect(await within(panel).findByText(words)).toBeInTheDocument();
  expect(await screen.findByText("Downloader is running")).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "Automation progress" })).toHaveAttribute("aria-valuenow", "100");
  expect(screen.getByText("validated")).toBeInTheDocument();
  expect(screen.getByText("09:10 to 15:40")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
