import { act, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import CandlesPage from "@/app/candles/page";
import NavBar from "@/components/NavBar";
import { at, HELD, TRADING_DAY } from "@/test/fixtures/candles";

vi.mock("next/navigation", () => ({ usePathname: () => "/candles" }));
vi.mock("@/components/SessionBadge", () => ({ default: () => null }));
vi.mock("@/components/operator-events/NotificationCenter", () => ({ NotificationCenter: () => null }));

const NOW = Date.UTC(2026, 11, 29, 14, 30);

const STATUS = {
  now_ms: NOW,
  is_alive: true,
  error: null,
  progress: {
    version: "0.5.0",
    written_at_ms: NOW - 3_000,
    state: "asking",
    why: null,
    until_ms: null,
    pause: null,
    token: HELD,
    hours: TRADING_DAY,
    session: "2026-12-29",
    mcx_day: "2026-12-28",
    writes_from: null,
    current: {
      step: "nearest expiries",
      title: "NSE RELIANCE 2026-12-29",
      done: 34,
      of: 242,
      with_candles: 30,
      since_ms: NOW - 20_000,
    },
    steps: [
      { step: "index spots", done: 166, of: 166, with_candles: 158 },
      { step: "nearest expiries", done: 1_204, of: 6_512, with_candles: 990 },
      { step: "all other expiries", done: 0, of: 106_577, with_candles: 0 },
    ],
    recent: [
      { step: "expiring today", title: "NSE NIFTY 2026-12-29", done: 482, of: 482, with_candles: 471, since_ms: NOW, at_ms: NOW - 60_000 },
    ],
    requests: { today: 36_640, most: 80_000, per_second: 0.8, fastest: 2.5, refusals: 3 },
    week: {
      monday: "2026-12-28",
      through: "2026-12-29",
      mcx_through: "2026-12-28",
      state: "Not complete yet; there is time until 3 January.",
      due: 157_760,
      held: 41_180,
      near_the_money: 4,
      missing: { "not asked yet": { "NSE options": 71_310 } },
      waiting_files: 0,
      soon: [2_210, 12],
      since: "2026-12-25",
    },
    troubles: [{ kind: "lost", count: 9, names: ["a", "b", "c", "d", "e", "f", "g"] }],
  },
};

let answer: () => Promise<Response>;

function json(body: unknown, code = 200): Response {
  return new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  answer = async () => json(STATUS);
  vi.stubGlobal("fetch", vi.fn(() => answer()));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

test("the page says what is downloaded now, how far it is, and how fast", async () => {
  render(<CandlesPage />);

  expect(await screen.findByText("NSE RELIANCE, expiry 29 Dec")).toBeInTheDocument();
  expect(screen.getByText("downloading")).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "The current download" })).toHaveAttribute(
    "aria-valuetext",
    "34 of 242",
  );
  expect(screen.getByText("36,640")).toBeInTheDocument();
  expect(screen.getByText(/slowed from 2.5\/s, Dhan refused 3 times/)).toBeInTheDocument();
  const steps = screen.getByRole("heading", { name: "Step by step" }).closest("section")!;
  expect(within(steps).getByText("166 done")).toBeInTheDocument();
  expect(within(steps).getByRole("listitem", { current: "step" })).toHaveTextContent("Nearest expiries");
  expect(within(steps).getByText("1,06,577 to come")).toBeInTheDocument();
});

test("the week, the latest and the troubles are shown", async () => {
  render(<CandlesPage />);

  expect(await screen.findByText(/there is time until 3 January/)).toBeInTheDocument();
  expect(screen.getByText("71,310 NSE options")).toBeInTheDocument();
  expect(screen.getByText(/DHAN_CANDLES_FROM is not set/)).toBeInTheDocument();
  expect(screen.getByText("NSE NIFTY, expiry 29 Dec")).toBeInTheDocument();
  expect(screen.getByText(/Lost for good/)).toHaveTextContent("(9)");
  expect(screen.getByText("3 more")).toBeInTheDocument();
  expect(screen.getByText(/2 that are not named here/)).toBeInTheDocument();
});

test("a job that never ran is explained, with nothing else on the page", async () => {
  answer = async () => json({ now_ms: NOW, is_alive: false, progress: null, error: null });
  render(<CandlesPage />);

  expect(await screen.findByText("The candle job has not reported yet")).toBeInTheDocument();
  expect(screen.getByText(/COMPOSE_PROFILES=candles/)).toBeInTheDocument();
  expect(screen.queryByText("Step by step")).not.toBeInTheDocument();
});

test("a dead job is not shown as downloading", async () => {
  answer = async () => json({ ...STATUS, is_alive: false });
  render(<CandlesPage />);

  expect(await screen.findByText("The candle job gives no sign of life")).toBeInTheDocument();
  expect(screen.queryByRole("progressbar", { name: "The current download" })).not.toBeInTheDocument();
  expect(screen.queryByRole("listitem", { current: "step" })).not.toBeInTheDocument();
  expect(screen.getByText("shown while it downloads")).toBeInTheDocument();
});

test("when the backend goes away the last answer stays, and says it is old", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<CandlesPage />);
  await screen.findByText("NSE RELIANCE, expiry 29 Dec");

  answer = async () => json({ detail: "gone" }, 503);
  await act(() => vi.advanceTimersByTimeAsync(3_100));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("the last answer"));
  expect(screen.getByText("NSE RELIANCE, expiry 29 Dec")).toBeInTheDocument();

  answer = async () => json(STATUS);
  await act(() => vi.advanceTimersByTimeAsync(3_100));
  await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
});

test.each([[{ hello: 1 }], [{ now_ms: 1, is_alive: true, progress: { state: "asking" } }], ["words"]])(
  "an answer of another shape is refused (%#)",
  async (body) => {
    answer = async () => json(body);
    render(<CandlesPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Backend unreachable");
  },
);

test("an evening without a plan, a week or trouble has words for it", async () => {
  answer = async () =>
    json({
      ...STATUS,
      progress: {
        ...STATUS.progress,
        state: "waiting",
        until_ms: NOW + 60_000,
        current: null,
        steps: [],
        recent: [],
        week: null,
        troubles: [],
        writes_from: "2027-01-04",
      },
    });
  render(<CandlesPage />);

  expect(await screen.findByText("Everything that is due is downloaded")).toBeInTheDocument();
  expect(screen.getByText(/The plan is made when/)).toBeInTheDocument();
  expect(screen.getByText(/Nothing since the job was started/)).toBeInTheDocument();
  expect(screen.getByText(/no loss, no failure and no restart/)).toBeInTheDocument();
  expect(screen.getByText(/writes day files from 4 Jan 2027 on/)).toBeInTheDocument();
});

test("the token and the day's hours are shown, with the present part marked", async () => {
  render(<CandlesPage />);

  const panel = (await screen.findByRole("heading", { name: "Token and hours" })).closest("section")!;
  expect(within(panel).getByText("today at 08:31:38")).toBeInTheDocument();
  expect(within(panel).getByRole("listitem", { current: "time" })).toHaveTextContent("16:00 to 06:00");
});

test("the pause of the early morning is not called the market's", async () => {
  answer = async () =>
    json({
      ...STATUS,
      now_ms: at("06:10"),
      progress: { ...STATUS.progress, state: "quiet", pause: "morning", until_ms: at("08:31:37"), current: null },
    });
  render(<CandlesPage />);

  expect(await screen.findByText("Done for the night")).toBeInTheDocument();
  expect(screen.getByText("done for the night")).toBeInTheDocument();
  expect(screen.getByText("goes on at 08:31:37")).toBeInTheDocument();
  expect(screen.queryByText(/market's hours/)).not.toBeInTheDocument();
});

test("while the token is waited for, nothing is shown as downloading", async () => {
  const token = { ...HELD, state: "waiting", next_at_ms: at("20:05"), why: "no Dhan token yet today" };
  answer = async () => json({ ...STATUS, progress: { ...STATUS.progress, token } });
  render(<CandlesPage />);

  expect(await screen.findByText("Waiting for the Dhan token")).toBeInTheDocument();
  expect(screen.getAllByText("No Dhan token yet today. Next try at 20:05.")).toHaveLength(2);
  expect(screen.queryByRole("progressbar", { name: "The current download" })).not.toBeInTheDocument();
  expect(screen.queryByRole("listitem", { current: "step" })).not.toBeInTheDocument();
});

test("the menu leads to it, on a phone too", () => {
  render(<NavBar />);

  const links = screen.getAllByRole("link", { name: "Dhan Candles" });
  expect(links).toHaveLength(2);
  for (const link of links) {
    expect(link).toHaveAttribute("href", "/candles");
    expect(link).toHaveAttribute("aria-current", "page");
  }
});
