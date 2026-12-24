"""One invented market, told once: FYERS' writers and ours both write its day files.

Everything here is computed, so ``fixtures/dhan_candles/make.py`` (which runs StrategySpace's
``tools/fyers`` under Python 3.14) and the tests see the same candles. Prices are invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from dhan_world import at

BEFORE = date(2026, 12, 24)
DAYS = (date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30))
CLOCK = ("09:15", "09:16", "09:17", "12:00", "15:29", "15:39")
LAST_OPTION_MINUTE = "15:44"


@dataclass(frozen=True)
class Listed:
    """One instrument, with what both brokers call it."""

    fyers: str
    exchange: str
    kind: str  # index | equity | future | option
    name: str
    security: int
    dhan_name: str = ""
    series: str = ""
    expiry: date | None = None
    strike: float = 0.0
    side: str = ""
    monthly: bool = True

    @property
    def called(self) -> str:
        return self.dhan_name or self.name


INDICES = (
    Listed("NSE:NIFTY50-INDEX", "NSE", "index", "NIFTY", 13),
    Listed("BSE:SENSEX-INDEX", "BSE", "index", "SENSEX", 51),
    Listed("NSE:INDIAVIX-INDEX", "NSE", "index", "INDIAVIX", 21, "INDIA VIX"),
    Listed("BSE:SNSX50-INDEX", "BSE", "index", "SENSEX50", 83, "SNSX50"),
)
STOCKS = (
    Listed("NSE:M&M-EQ", "NSE", "equity", "M&M", 2031, series="EQ"),
    Listed("NSE:IDEA-EQ", "NSE", "equity", "IDEA", 14366, series="EQ"),
    Listed("NSE:21STCENMGM-BE", "NSE", "equity", "21STCENMGM", 21, series="BE"),
    Listed("NSE:NEVERTRADED-SM", "NSE", "equity", "NEVERTRADED", 22, series="SM"),
)
QUIET_EXPIRY = date(2027, 1, 28)
# Underlying: exchange, spot, first strike, strike step, expiries (date, monthly, strikes).
CHAINS = {
    "NIFTY": (
        "NSE",
        25_010.0,
        22_000.0,
        50.0,
        (
            (date(2026, 12, 29), True, 121),
            (date(2027, 1, 5), False, 20),
            (date(2027, 1, 25), True, 20),
        ),
    ),
    "SENSEX": (
        "BSE",
        82_850.0,  # exactly between two strikes
        82_000.0,
        100.0,
        (
            (date(2026, 12, 31), True, 20),
            (date(2027, 1, 7), False, 20),
            (QUIET_EXPIRY, True, 12),
        ),
    ),
    "M&M": ("NSE", 3_655.0, 3_500.0, 50.0, ((date(2026, 12, 29), True, 7),)),
    "IDEA": (
        "NSE",
        12.4,
        7.5,
        0.5,
        ((date(2026, 12, 29), True, 21), (date(2027, 1, 25), True, 21)),
    ),
}
FUTURES = {
    "NIFTY": (date(2026, 12, 29), date(2027, 1, 25), date(2027, 2, 23)),
    "SENSEX": (date(2026, 12, 31),),
    "M&M": (date(2026, 12, 29), date(2027, 1, 25)),
}


def _months(day: date) -> str:
    return "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()[day.month - 1]


def _code(expiry: date, monthly: bool) -> str:
    if monthly:
        return f"{expiry:%y}{_months(expiry)}"
    return f"{expiry:%y}{'123456789OND'[expiry.month - 1]}{expiry:%d}"


def contracts() -> list[Listed]:
    found = []
    security = 40_000
    for name, (exchange, _, first, step, expiries) in CHAINS.items():
        for expiry, monthly, count in expiries:
            for n in range(count):
                strike = first + n * step
                for side in ("CE", "PE"):
                    symbol = f"{exchange}:{name}{_code(expiry, monthly)}{strike:g}{side}"
                    given = (security, "", "", expiry, strike, side, monthly)
                    found.append(Listed(symbol, exchange, "option", name, *given))
                    security += 1
    for name, expiries in FUTURES.items():
        exchange = CHAINS[name][0]
        for expiry in expiries:
            symbol = f"{exchange}:{name}{_code(expiry, True)}FUT"
            found.append(Listed(symbol, exchange, "future", name, security, "", "", expiry))
            security += 1
    return found


def commodities() -> list[Listed]:
    """MCX: two underlyings, each with two futures and options on the nearer one."""
    found, security = [], 60_000
    for name, first, step, options, futures in (
        ("CRUDEOIL", 5_300.0, 50.0, date(2027, 1, 14), (date(2027, 1, 19), date(2027, 2, 19))),
        ("GOLDM", 98_500.0, 100.0, date(2026, 12, 29), (date(2027, 1, 5), date(2027, 2, 5))),
    ):
        for expiry in futures:
            symbol = f"MCX:{name}{_code(expiry, True)}FUT"
            found.append(Listed(symbol, "MCX", "future", name, security, "", "", expiry))
            security += 1
        for n in range(4):
            for side in ("CE", "PE"):
                strike = first + n * step
                symbol = f"MCX:{name}{_code(options, True)}{strike:g}{side}"
                given = (security, "", "", options, strike, side)
                found.append(Listed(symbol, "MCX", "option", name, *given))
                security += 1
    return found


def commodity_candles(item: Listed) -> list[list]:
    """From nine in the morning to five to midnight, over every day."""
    rows = []
    for number, day in enumerate((BEFORE, *DAYS)):
        if day > item.expiry or (item.security % 7 == 3 and number == 2):
            continue
        clock = ("09:00", "09:01", "17:30", "23:29", "23:54")[item.security % 3 :]
        base = 5_000.0 if item.kind == "future" else 40.0 + item.security % 9
        rows += [_row(at(day, c), base + number, n, 10 * n, 500 + n) for n, c in enumerate(clock)]
    return rows


def everything() -> list[Listed]:
    return [*INDICES, *STOCKS, *contracts()]


def _price(value: float) -> float:
    return round(value * 20) / 20


def _row(stamp: int, base: float, n: int, volume: int, oi: int) -> list:
    wave = _price(base + (n % 5) * 0.35)
    return [stamp, wave, _price(wave + 1.15), _price(max(wave - 0.95, 0.05)), wave, volume, oi]


def candles(item: Listed) -> list[list]:
    """The instrument's candles over every day: [epoch, o, h, l, c, volume, oi]."""
    if item.name == "NEVERTRADED":
        return []
    rows = []
    for number, day in enumerate((BEFORE, *DAYS)):
        if item.expiry is not None and day > item.expiry:
            continue
        rows += _day_rows(item, number, day)
    return rows


def _day_rows(item: Listed, number: int, day: date) -> list[list]:
    if item.kind in ("index", "equity"):
        return _spot_rows(item, number, day)
    if item.kind == "future":
        base = CHAINS[item.name][1] + 20 + item.expiry.month
        clock = (*CLOCK, LAST_OPTION_MINUTE)
        return [_row(at(day, c), base, n, 75 * n, 9_000 + n) for n, c in enumerate(clock)]
    return _option_rows(item, number, day)


def _spot_rows(item: Listed, number: int, day: date) -> list[list]:
    base = CHAINS[item.name][1] if item.name in CHAINS else 14.0 + item.security / 10
    clock = CLOCK
    if item.name == "INDIAVIX":  # India VIX ends at 15:29 and misses one minute
        clock = tuple(c for c in CLOCK if c not in ("15:39", "09:17"))
    if item.name == "21STCENMGM":  # thinly traded, and not at all on one day
        clock = () if number == 2 else ("12:00",)
    # From day to day the spot moves, so each day has its own ATM.
    base += number * (CHAINS[item.name][3] if item.name in CHAINS else 0.5)
    return [_row(at(day, c), base, n, n * 10, 0) for n, c in enumerate(clock)]


def _option_rows(item: Listed, number: int, day: date) -> list[list]:
    place = item.security % 11
    if place == 3:  # listed, never traded
        return []
    if item.expiry == QUIET_EXPIRY and number == 2:  # not one trade in the whole expiry
        return []
    if place == 5 and number < 2:  # first trades on the second day, after the open
        return []
    clock = [*CLOCK, LAST_OPTION_MINUTE]
    if place == 5 and number == 2:
        clock = ["12:00", "15:29"]
    if place == 7:  # skips the open
        clock = clock[2:]
    if item.expiry - day > timedelta(days=20) and place in (1, 2, 4):  # a quiet far strike
        clock = clock[:1] if number == 0 else []
    base = 5 + place + (item.expiry - day).days / 4
    volume = 0 if place == 9 else 25 * (place + 1)
    return [_row(at(day, c), base, n, volume, 1_000 * place) for n, c in enumerate(clock)]


# --- the same market as Dhan tells it ---------------------------------------------------


def dhan_rows(day: date) -> list[dict[str, str]]:
    """Dhan's list on ``day``: what has not expired."""
    from dhan_world import future, index, option, stock

    rows = [index(i.exchange, i.security, i.called) for i in INDICES]
    rows += [stock(i.security, i.name, series=i.series) for i in STOCKS]
    for item in contracts():
        if item.expiry < day:
            continue
        given = (item.exchange, item.security, item.name, item.expiry.isoformat())
        of_stock = item.name in {s.name for s in STOCKS}
        if item.kind == "future":
            rows.append(future(*given, kind="FUTSTK" if of_stock else "FUTIDX"))
        else:
            kind, flag = "OPTSTK" if of_stock else "OPTIDX", "M" if item.monthly else "W"
            rows.append(option(*given, item.strike, item.side, kind=kind, flag=flag))
    return rows


def dhan_commodities(day: date) -> list[dict[str, str]]:
    """MCX's part of Dhan's list on ``day``."""
    from dhan_world import future, option

    rows = []
    for item in commodities():
        if item.expiry < day:
            continue
        given = ("MCX", item.security, item.name, item.expiry.isoformat())
        if item.kind == "future":
            rows.append(future(*given, kind="FUTCOM", segment="M"))
        else:
            rows.append(option(*given, item.strike, item.side, kind="OPTFUT", segment="M"))
    return rows


def dhan_candles() -> dict[tuple[str, int], list]:
    """Every instrument's candles by Dhan's segment and id."""
    segments = {"index": "IDX_I", "equity": "NSE_EQ"}
    return {
        (segments.get(item.kind, f"{item.exchange}_FNO"), item.security): candles(item)
        for item in everything()
    }
