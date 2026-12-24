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
