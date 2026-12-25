import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { after, before, describe, it } from "node:test";

import AxePuppeteer from "@axe-core/puppeteer";
import puppeteer from "puppeteer";

import { candlesAnswer, HOLIDAY_HOURS } from "./candlesAnswer.mjs";

const PORT = process.env.DOWNLOADS_PORT || "13995";
const BASE = `http://127.0.0.1:${PORT}`;
const WIDTHS = [1540, 1280, 1024, 768, 375];
const AUTH = {
  configured: true,
  authenticated: true,
  trading_date: "2026-12-28",
  market_phase: "OPEN",
  credentials_present: true,
  external_token_source_configured: true,
  risk_free_rate: 0.0534,
  risk_free_rate_as_of: "2026-12-28",
  capture_ready: true,
  automation: { phase: "capture_window", last_action: "START_CAPTURE", capture_window: ["09:10", "15:40"] },
  capture: { available: true, running: true, trading_date: "2026-12-28", tokens: 1_548 },
};

let server;
let browser;

before(async () => {
  server = spawn("node", ["node_modules/next/dist/bin/next", "start", "-p", PORT], {
    cwd: process.cwd(),
    env: { ...process.env, HOSTNAME: "127.0.0.1", NEXT_PUBLIC_BACKEND_URL: "" },
    stdio: "ignore",
  });
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      if ((await fetch(BASE)).ok) break;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  browser = await puppeteer.launch({
    executablePath: process.env.CHROMIUM_PATH || "/usr/bin/chromium",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
});

after(async () => {
  await browser?.close();
  server?.kill("SIGTERM");
});

/** Opens a page of the same-origin build; `candles` null is a backend without the candle job's route. */
async function openPage(path, width, candles, expected) {
  const page = await browser.newPage();
  await page.setViewport({ width, height: 900 });
  await page.setRequestInterception(true);
  const answers = { "/api/auth/status": AUTH, "/api/candles": candles };
  page.on("request", (request) => {
    const { pathname } = new URL(request.url());
    if (!(pathname in answers)) return void request.continue();
    const body = answers[pathname];
    void request.respond({
      status: body === null ? 503 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: "gone" }),
    });
  });
  await page.goto(`${BASE}${path}`, { waitUntil: "networkidle2" });
  await page.waitForFunction((text) => document.body.innerText.includes(text), { timeout: 5_000 }, expected);
  return page;
}

/** Every unevenness a person would see: names what is off, so an empty list means it is even. */
function unevenness() {
  const isNear = (a, b) => Math.abs(a - b) <= 0.6;
  const box = (element) => element.getBoundingClientRect();
  const found = [];
  const header = box(document.querySelector(".page-header"));
  const panels = [...document.querySelectorAll("main .panel")];
  const left = Math.min(...panels.map((panel) => box(panel).left));
  const right = Math.max(...panels.map((panel) => box(panel).right));
  if (!isNear(left, header.left) || !isNear(right, header.right)) {
    found.push(`panels reach from ${left} to ${right}, the header from ${header.left} to ${header.right}`);
  }
  for (const grid of document.querySelectorAll("main .grid")) {
    const rows = Map.groupBy([...grid.children].map(box), (one) => Math.round(one.top));
    for (const row of rows.values()) {
      if (row.some((one) => !isNear(one.bottom, row[0].bottom) || !isNear(one.width, row[0].width))) {
        found.push(`a row of "${grid.className}" has tiles of different sizes`);
      }
    }
  }
  const { scrollWidth, clientWidth } = document.documentElement;
  if (scrollWidth > clientWidth) found.push(`the page is ${scrollWidth} wide in ${clientWidth}`);
  return found;
}

describe("the download pages", () => {
  for (const width of WIDTHS) {
    for (const [path, expected] of [["/login", "tomorrow, next fetch at 08:31:37"], ["/candles", "NSE HINDZINC"]]) {
      it(`${path} is even at ${width}px`, async () => {
        const page = await openPage(path, width, candlesAnswer(), expected);
        try {
          assert.deepEqual(await page.evaluate(unevenness), []);
        } finally {
          await page.close();
        }
      });
    }
  }

  it("the steps end where the token and the week beside them end", async () => {
    const page = await openPage("/candles", 1540, candlesAnswer(), "Token and hours");
    try {
      const [steps, token, week] = await page.evaluate(() =>
        ["Step by step", "Token and hours", "The week"].map((title) => {
          const heading = [...document.querySelectorAll("h2")].find((item) => item.textContent === title);
          const { top, bottom, width } = heading.closest(".panel").getBoundingClientRect();
          return { top: Math.round(top), bottom: Math.round(bottom), width: Math.round(width) };
        }),
      );
      assert.equal(steps.top, token.top);
      assert.equal(steps.bottom, week.bottom);
      assert.equal(steps.width, week.width);
    } finally {
      await page.close();
    }
  });

  it("a restart that nobody asked for is told on both pages", async () => {
    const names = ["25 Dec, 18:02, while it asked for cash stocks", "25 Dec, 17:54, while it asked for cash stocks"];
    const answer = candlesAnswer({ troubles: [{ kind: "restarts", count: 2, names }] });
    for (const width of [390, 1540]) {
      for (const [path, expected] of [["/login", `by itself 2 times. The latest: ${names[0]}`], ["/candles", names[1]]]) {
        const page = await openPage(path, width, answer, expected);
        try {
          assert.deepEqual(await page.evaluate(unevenness), [], `${path} at ${width}px`);
        } finally {
          await page.close();
        }
      }
    }
  });

  it("the daily limit is changed with the operator key, and the page stays even", async () => {
    for (const width of [390, 1540]) {
      const page = await openPage("/login", width, candlesAnswer(), "1,00,000 requests a day at most");
      try {
        const sent = [];
        page.on("request", (request) => {
          if (request.method() === "PUT") sent.push([new URL(request.url()).pathname, request.postData(), request.headers()["x-release-maintenance-token"]]);
        });
        await page.evaluate(() => [...document.querySelectorAll("button")].find((one) => one.innerText === "Change the limit").click());
        await page.waitForSelector('form[aria-label="Requests a day"]');
        const [aDay, key] = await page.$$('form[aria-label="Requests a day"] input');
        await aDay.evaluate((input) => input.select());
        await aDay.type("110000");
        await key.type("the-key");
        await page.waitForFunction(() => document.body.innerText.includes("sends one request first"));
        assert.deepEqual(await page.evaluate(unevenness), [], `${width}px`);
        const { violations } = await new AxePuppeteer(page).analyze();
        assert.deepEqual(violations.filter(({ impact }) => ["serious", "critical"].includes(impact)).map(({ id }) => id), []);
        await page.evaluate(() => document.querySelector('form[aria-label="Requests a day"] button[type="submit"]').click());
        await page.waitForFunction(() => /could not|refused|Saved|rejected|malformed/.test(document.body.innerText));
        assert.deepEqual(sent, [["/api/candles/requests", '{"a_day":110000}', "the-key"]]);
      } finally {
        await page.close();
      }
    }
  });

  it("a day without a market rests for the login alone", async () => {
    const answer = candlesAnswer({ hours: HOLIDAY_HOURS });
    const page = await openPage("/login", 1540, answer, "No market today: the download rests only for the morning's login");
    try {
      const parts = await page.$$eval('[aria-label="The day\'s hours"] li', (items) => items.map((item) => item.innerText));
      assert.equal(parts.length, 3);
      assert.deepEqual(await page.evaluate(unevenness), []);
    } finally {
      await page.close();
    }
  });

  it("without the candle job's data the Kite part stands", async () => {
    const page = await openPage("/login", 1540, null, "The candle job's progress could not be loaded");
    try {
      const text = await page.evaluate(() => document.body.innerText);
      assert.match(text, /Downloader is running/);
      assert.match(text, /validated/);
      assert.deepEqual(await page.evaluate(unevenness), []);
    } finally {
      await page.close();
    }
  });

  it("both pages pass Axe serious and critical checks with data", async () => {
    for (const [path, expected] of [["/login", "next fetch"], ["/candles", "NSE HINDZINC"]]) {
      const page = await openPage(path, 1440, candlesAnswer(), expected);
      try {
        const { violations } = await new AxePuppeteer(page).analyze();
        const blocking = violations.filter(({ impact }) => ["serious", "critical"].includes(impact));
        assert.deepEqual(blocking.map(({ id }) => id), [], path);
      } finally {
        await page.close();
      }
    }
  });
});
