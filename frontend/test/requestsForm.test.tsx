import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { RequestsForm } from "@/components/candles/RequestsForm";
import { A_DAY, candlesStatus, EVENING } from "@/test/fixtures/candles";

const SENT = { today: 74_051, most: 1_00_000, per_second: 2.5, fastest: 2.5, refusals: 0 };
const status = (value = 80_000, nowMs = EVENING) => ({
  ...candlesStatus({ requests: SENT }, { nowMs }),
  requests_a_day: { ...A_DAY, value },
});

function answers(code: number, body: unknown) {
  const sent = vi.fn<(url: string, request: RequestInit) => Promise<Response>>();
  sent.mockResolvedValue(new Response(JSON.stringify(body), { status: code }));
  vi.stubGlobal("fetch", sent);
  return sent;
}

function change(value: string, key = "the-key") {
  fireEvent.click(screen.getByRole("button", { name: "Change the limit" }));
  fireEvent.change(aDay(), { target: { value } });
  fireEvent.change(screen.getByLabelText(/^Operator key/), { target: { value: key } });
}

const aDay = () => screen.getByRole("spinbutton", { name: /^Requests a day/ });
const save = () => fireEvent.submit(screen.getByRole("form", { name: "Requests a day" }));

afterEach(() => vi.unstubAllGlobals());

test("the limit and what was sent today are shown", () => {
  render(<RequestsForm status={status()} />);
  expect(screen.getByText("80,000")).toBeInTheDocument();
  expect(screen.getByText(/74,051 sent today/)).toBeInTheDocument();
});

test("a change is sent with the key, shown at once, and not overwritten by an older answer", async () => {
  const sent = answers(200, status(1_00_000, EVENING + 5_000));
  const { rerender } = render(<RequestsForm status={status()} />);
  change("100000");
  save();

  await waitFor(() => expect(screen.getByText("1,00,000")).toBeInTheDocument());
  const [url, request] = sent.mock.calls[0];
  expect(url).toMatch(/\/api\/candles\/requests$/);
  expect(request).toMatchObject({ method: "PUT", body: '{"a_day":100000}' });
  expect(request.headers).toMatchObject({ "X-Release-Maintenance-Token": "the-key" });
  expect(screen.getByRole("status")).toHaveTextContent("within half a minute");
  expect(screen.queryByRole("form")).not.toBeInTheDocument();

  rerender(<RequestsForm status={status(80_000, EVENING + 1_000)} />);
  expect(screen.getByText("1,00,000")).toBeInTheDocument();
  // Changed again somewhere else: the newer answer counts.
  rerender(<RequestsForm status={status(70_000, EVENING + 9_000)} />);
  expect(screen.getByText("70,000")).toBeInTheDocument();
});

test("a wrong key is told, and has to be typed again", async () => {
  answers(401, { detail: "no" });
  render(<RequestsForm status={status()} />);
  change("90000", "wrong");
  save();

  expect(await screen.findByRole("alert")).toHaveTextContent("Operator key was rejected.");
  expect(screen.getByLabelText(/^Operator key/)).toHaveValue("");
  expect(aDay()).toHaveValue(90_000);
  expect(screen.getByRole("button", { name: "Save the limit" })).toBeEnabled();
});

test("only over Dhan's own number is the rule for the first request told", () => {
  render(<RequestsForm status={status()} />);
  change("100000");
  expect(screen.queryByText(/sends one request first/)).not.toBeInTheDocument();
  fireEvent.change(aDay(), { target: { value: "100001" } });
  expect(screen.getByText(/sends one request first/)).toBeInTheDocument();
});

test("a backend that cannot change it shows nothing", () => {
  const { container } = render(<RequestsForm status={{ ...status(), requests_a_day: null }} />);
  expect(container).toBeEmptyDOMElement();
});
