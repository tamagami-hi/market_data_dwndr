"""Make the fixtures from StrategySpace's own FYERS writers. Python 3.14 only.

    python3.14 tests/fixtures/dhan_candles/make.py <strategy_xspace checkout>

It imports that checkout's ``tools/fyers`` (nothing in it is changed), feeds it the invented
market of ``tests/dhan_tree.py`` as FYERS answers, and keeps the files it writes:

    tree.json.gz     every day file of the market: path -> base64
    mcx.json.gz      the same for MCX's commodities
    writers.json     small single files with the candles they were made from
"""

from __future__ import annotations

import base64
import gzip
import json
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [sys.argv[1], str(HERE.parents[1])]

import dhan_tree as market  # noqa: E402
from dhan_world import at  # noqa: E402
from tools.fyers.candles import (  # noqa: E402
    CandleHeader,
    Instrument,
    ZstdChecked,
    encode,
)
from tools.fyers.chain import candle, side  # noqa: E402
from tools.fyers.chainfile import ChainFrame, ChainHeader, encode_chain  # noqa: E402
from tools.fyers.dayfile import frames_of  # noqa: E402
from tools.fyers.expiries import write_expiries  # noqa: E402
from tools.fyers.fno import write_fno  # noqa: E402
from tools.fyers.fno_command import LEVEL  # noqa: E402
from tools.fyers.fnobook import places_of  # noqa: E402
from tools.fyers.fnorecords import Range  # noqa: E402
from tools.fyers.frames import write_frames  # noqa: E402
from tools.fyers.groups import CHAIN, groups  # noqa: E402
from tools.fyers.ist import day_end, day_start  # noqa: E402
from tools.fyers.kept import KeptPlaces  # noqa: E402
from tools.fyers.ladder import STEPS  # noqa: E402
from tools.fyers.masters import (  # noqa: E402
    EQUITY,
    FUTIDX,
    FUTSTK,
    INDEX,
    OPTIDX,
    OPTSTK,
    Listing,
    Master,
)
from tools.fyers.names import roots  # noqa: E402
from tools.fyers.rawstore import Raw, Zstd  # noqa: E402

MINUTE = STEPS[0]
GREEKS = [0.0] * 5


def say(line: str) -> None:
    print("  ", line)


def masters() -> dict[str, Master]:
    lists: dict[str, list[Listing]] = {"NSE_CM": [], "BSE_CM": [], "NSE_FO": [], "BSE_FO": []}
    tokens = {}
    for item in (*market.INDICES, *market.STOCKS):
        kind = INDEX if item.kind == "index" else EQUITY
        token = f"{item.exchange}{item.security}"
        tokens[(item.exchange, item.name)] = token
        lists[f"{item.exchange}_CM"].append(
            Listing(token, kind, None, item.fyers, item.name, None, "XX", "")
        )
    stocks = {item.name for item in market.STOCKS}
    for item in market.contracts():
        of_stock = item.name in stocks
        if item.kind == "future":
            kind = FUTSTK if of_stock else FUTIDX
        else:
            kind = OPTSTK if of_stock else OPTIDX
        lists[f"{item.exchange}_FO"].append(
            Listing(
                f"c{item.security}",
                kind,
                item.expiry,
                item.fyers,
                item.name,
                Decimal(str(item.strike)) if item.strike else None,
                item.side or "XX",
                tokens[(item.exchange, item.name)],
            )
        )
    return {name: Master(tuple(found), 0) for name, found in lists.items()}


def fill(raw: Raw) -> None:
    spots = {(i.exchange, i.name): i.fyers for i in (*market.INDICES, *market.STOCKS)}
    span = f"{day_start(market.BEFORE)}-{day_end(market.DAYS[-1])}"
    for item in market.everything():
        rows = market.candles(item)
        if item.expiry is None:
            state = "ok" if rows else "no_data"
            body = {"s": state, "candles": [row[:6] for row in rows]}
            key = f"1MIN/history/{item.fyers}/{span}"
            raw.keep(key, json.dumps(body), state, len(rows))
        else:
            place = f"{spots[(item.exchange, item.name)]}/{item.expiry}/{item.fyers}"
            keep_contract(raw, f"1MIN/history-oi/{place}/{span}", rows)


def keep_contract(raw: Raw, key: str, rows: list) -> None:
    names = ("timestamp", "open", "high", "low", "close", "volume", "open_interest")
    state = "ok" if rows else "no_data"
    body = {"s": state, "candles": rows, "columns": list(names)}
    raw.keep(key, json.dumps(body), state, len(rows))


def tree() -> dict[str, str]:
    first, last = market.DAYS[0], market.DAYS[-1]
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        raw = Raw(out, Zstd())
        fill(raw)
        lists = masters()
        codec = ZstdChecked()
        write_frames(raw, out, lists, (1, 2, 3, 4), MINUTE, first, last, codec, say)
        places = KeptPlaces(raw, MINUTE)
        for group in groups(lists, (1,)):
            if group.segment == CHAIN:
                index = [item for _, item in group.selected(places)]
                write_expiries(raw, out, group, index, MINUTE, (first, last), codec, say)
        found = read_tree(out)
    spots = {(i.exchange, i.name): i.fyers for i in (*market.INDICES, *market.STOCKS)}
    held = [
        (spots[(item.exchange, item.name)], item, market.candles(item))
        for item in market.contracts()
    ]
    return dict(sorted((found | wide(held, lists)).items()))


def commodities() -> dict[str, str]:
    held = [(f"MCX:{i.name}", i, market.commodity_candles(i)) for i in market.commodities()]
    return wide(held, {})


def read_tree(out: Path) -> dict[str, str]:
    return {
        path.relative_to(out).as_posix(): base64.b64encode(path.read_bytes()).decode()
        for path in sorted((out / "1MIN").rglob("*.zst"))
    }


def wide(held: list[tuple], lists: dict[str, Master]) -> dict[str, str]:
    """What ``tools.fyers fno`` writes, FNO and MCX's futures alone.

    Every contract is kept as an answer of the ``expired`` endpoint, which gives each by
    itself. Of a live future ``fno`` takes only the days after the last expiry, because
    FYERS' history of one is by rank; the market here has no such copies.
    """
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        raw = Raw(out, Zstd())
        for underlying, item, rows in held:
            last = min(item.expiry, market.DAYS[-1])
            span = f"{day_start(market.BEFORE)}-{day_end(last)}"
            place = f"{underlying}/{item.expiry}/{item.fyers}"
            keep_contract(raw, f"1MIN/expired/{place}/{span}", rows)
        places = KeptPlaces(raw, MINUTE)
        chosen = places_of(places.underlyings, roots(lists))
        span = Range(market.DAYS[0], market.DAYS[-1])
        write_fno(raw, out, out, places, chosen, span, ZstdChecked(LEVEL), say)
        return read_tree(out)


def cells(rows: list[list]) -> dict[int, list]:
    return {row[0]: [*row[1:], *GREEKS] for row in rows}


def writer_cases() -> list[dict]:
    """Rows are [epoch, flags, o, h, l, c, volume, oi], prices in paise."""
    day = "2026-12-29"
    t = [at(day, clock) for clock in ("09:15", "09:16", "09:18")]
    future = [[t[0], 7, 100, 120, 90, 110, 75, 1000], [t[2], 3, 110, 111, 109, 110, 0, 0]]
    later = [[t[1], 7, 200, 220, 190, 210, 25, 0]]
    listed = [
        Instrument("NSE:M&M26DECFUT", "future", "2026-12-29", 0, ""),
        Instrument("NSE:M&M27JANFUT", "future", "2027-01-25", 0, ""),
    ]
    header = CandleHeader("1MIN", day, "FUTURES", "NSE", "M&M", "dhan", tuple(listed))
    order = [item.symbol for item in listed]
    table = dict(zip(order, (cells(future), cells(later)), strict=True))
    codec = ZstdChecked()
    candles = {
        "kind": "candles",
        "header": {
            "period": day,
            "segment": "FUTURES",
            "exchange": "NSE",
            "name": "M&M",
            "source": "dhan",
            "instruments": [[i.symbol, i.kind, i.expiry, i.strike_paise, i.side] for i in listed],
        },
        "rows": [future, later],
        "file": base64.b64encode(encode(header, frames_of(table, order), codec)).decode(),
    }
    spot = [[t[0], 3, 2500, 2510, 2490, 2505, 40, 0], [t[1], 1, 2505, 2505, 2505, 2505, 0, 0]]
    vix = [[t[0], 3, 1400, 1401, 1399, 1400, 0, 0]]
    call = [[t[0], 7, 50, 55, 45, 52, 75, 900], [t[2], 7, 52, 52, 52, 52, 0, 900]]
    put = [[t[1], 7, 60, 65, 55, 62, 150, 800]]
    strikes = (245_000, 250_000, 255_000)
    calls, puts = [call, [], []], [[], put, []]
    held = [[cells(rows) for rows in some] for some in (calls, puts)]
    stamps = sorted({row[0] for rows in (spot, vix, *calls, *puts) for row in rows})
    frames = tuple(
        ChainFrame(
            stamp * 1000,
            n,
            candle(cells(spot).get(stamp)),
            candle(cells(vix).get(stamp)),
            side(held[0], stamp),
            strikes,
            side(held[1], stamp),
        )
        for n, stamp in enumerate(stamps)
    )
    names = ("NSE", "M&M", day, "dhan", "NSE:M&M-EQ", "NSE:INDIAVIX-INDEX", 250_000)
    chain = {
        "kind": "chain",
        "header": dict(
            zip(
                (
                    "trading_date",
                    "exchange",
                    "underlying",
                    "expiry_date",
                    "source",
                    "spot_symbol",
                    "vix_symbol",
                    "atm_strike_paise",
                ),
                (day, *names),
                strict=True,
            )
        ),
        "spot": spot,
        "vix": vix,
        "calls": calls,
        "strikes": strikes,
        "puts": puts,
        "file": base64.b64encode(
            encode_chain(ChainHeader("1MIN", day, *names), frames, codec)
        ).decode(),
    }
    return [candles, chain]


def main() -> None:
    (HERE / "writers.json").write_text(json.dumps(writer_cases(), indent=1) + "\n")
    for name, found in (("tree", tree()), ("mcx", commodities())):
        packed = gzip.compress(json.dumps(found, indent=1).encode(), mtime=0)
        (HERE / f"{name}.json.gz").write_bytes(packed)
        print(name, len(found), "day files,", len(packed), "bytes")


main()
