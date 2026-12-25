"""A small Dhan for the candle job's tests: list rows, candles, answers."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
COLUMNS = (
    "EXCH_ID",
    "SEGMENT",
    "SECURITY_ID",
    "ISIN",
    "INSTRUMENT",
    "UNDERLYING_SECURITY_ID",
    "UNDERLYING_SYMBOL",
    "SYMBOL_NAME",
    "DISPLAY_NAME",
    "INSTRUMENT_TYPE",
    "SERIES",
    "LOT_SIZE",
    "SM_EXPIRY_DATE",
    "STRIKE_PRICE",
    "OPTION_TYPE",
    "TICK_SIZE",
    "EXPIRY_FLAG",
)


def row(exchange, segment, security, instrument, name, **more) -> dict[str, str]:
    values = dict.fromkeys(COLUMNS, "NA")
    values |= {
        "EXCH_ID": exchange,
        "SEGMENT": segment,
        "SECURITY_ID": str(security),
        "INSTRUMENT": instrument,
        "INSTRUMENT_TYPE": instrument,
        "UNDERLYING_SYMBOL": name,
        "SYMBOL_NAME": name,
        "SM_EXPIRY_DATE": "",
        "STRIKE_PRICE": "",
        "OPTION_TYPE": "",
    }
    return values | {key.upper(): str(value) for key, value in more.items()}


def index(exchange, security, name) -> dict[str, str]:
    return row(exchange, "I", security, "INDEX", name, sm_expiry_date="0001-01-01")


def stock(security, name, series="EQ", kind="ES", exchange="NSE") -> dict[str, str]:
    return row(exchange, "E", security, "EQUITY", name, series=series, instrument_type=kind)


def future(exchange, security, name, expiry, kind="FUTIDX", segment="D") -> dict[str, str]:
    more = {"sm_expiry_date": expiry, "strike_price": "-0.01000", "option_type": "XX"}
    return row(exchange, segment, security, kind, name, expiry_flag="M", **more)


def option(
    exchange, security, name, expiry, strike, side, kind="OPTIDX", segment="D", flag="M"
) -> dict[str, str]:
    more = {"sm_expiry_date": expiry, "strike_price": f"{strike:.5f}", "option_type": side}
    return row(exchange, segment, security, kind, name, expiry_flag=flag, **more)


def listing(rows) -> str:
    """The rows as Dhan's CSV, whose header ends with a comma as the real one's does."""
    lines = [",".join(COLUMNS) + ","]
    lines += [",".join(item[column] for column in COLUMNS) + "," for item in rows]
    return "\n".join(lines) + "\n"


def at(day: date | str, clock: str) -> int:
    """Epoch seconds of an IST clock time."""
    return int(datetime.fromisoformat(f"{day}T{clock}:00").replace(tzinfo=IST).timestamp())


def answer(rows, oi=True) -> dict[str, list]:
    """Rows of (epoch, open, high, low, close, volume[, oi]) as Dhan's parallel lists."""
    names = ("timestamp", "open", "high", "low", "close", "volume", "open_interest")
    padded = [tuple(item) + (0,) * (len(names) - len(item)) for item in rows]
    lists = {name: [item[i] for item in padded] for i, name in enumerate(names)}
    return lists if oi else {k: v for k, v in lists.items() if k != "open_interest"}


class Clock:
    """A clock that only moves when somebody sleeps."""

    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0)


class FakeKeeper:
    """A token service that always has the next token."""

    def __init__(self, *failures: Exception):
        self.count = 0
        self.refusals: list[str] = []
        self.failures = list(failures)

    def token(self) -> str:
        if self.failures:
            raise self.failures.pop(0)
        return f"T{self.count}"

    def refused(self, token: str) -> None:
        self.refusals.append(token)
        self.count += 1

    def status(self):
        from app.candles_dhan.token import NOT_FETCHED, TokenState

        return TokenState(NOT_FETCHED)


class FakeDhan:
    """Answers from candles by (segment, id), and fails the way it is told to."""

    def __init__(self, candles: dict[tuple[str, int], list]):
        self.candles = candles
        self.asked: list = []
        # What the profile call answers, where a test does not leave it to say "Active".
        self.account = None
        # Called before each answer; may raise, or return a Reply of its own.
        self.before = lambda ask, token: None

    def ask(self, ask, token):
        import json

        from app.candles_dhan.client import Reply

        self.asked.append(ask)
        given = self.before(ask, token)
        if given is not None:
            return given
        item = ask.instrument
        first, last = at(ask.first, "00:00"), at(ask.last, "23:59") + 59
        rows = self.candles.get((item.segment, item.security_id), [])
        return Reply(json.dumps(answer([r for r in rows if first <= r[0] <= last])))

    def profile(self, token):
        # Not at the top: ``make.py`` reads this module where the app is not installed.
        from app.candles_dhan.client import Account

        return self.account(token) if self.account else Account("Active")

    def ids(self) -> list[int]:
        return [ask.instrument.security_id for ask in self.asked]
