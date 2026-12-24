"""The names the day files use, built by rule from Dhan's own columns.

FYERS' spelling, which every file on disk already has. Only an index follows no rule;
its spelling is in ``data/indices.csv``.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from importlib.resources import files

from app.candles_dhan.instruments import Instrument

VIX = "NSE:INDIAVIX-INDEX"
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_WEEKLY_MONTHS = "123456789OND"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
# The one index whose options and spot Dhan spells differently.
_SPOT_SPELLINGS = {("BSE", "SENSEX50"): "SNSX50"}


@dataclass(frozen=True)
class IndexName:
    name: str
    symbol: str


def folder_name(name: str) -> str:
    return _UNSAFE.sub("_", name)


def cash_symbol(item: Instrument) -> str:
    return f"{item.exchange}:{item.name}-{item.series}"


def future_symbol(exchange: str, name: str, expiry: date) -> str:
    return f"{exchange}:{name}{_monthly_code(expiry)}FUT"


def option_symbol(
    exchange: str, name: str, expiry: date, strike_paise: int, side: str, *, monthly: bool
) -> str:
    """``monthly``: the expiry is the last of its month for this underlying."""
    code = _monthly_code(expiry) if monthly else _weekly_code(expiry)
    rupees, paise = divmod(strike_paise, 100)
    strike = f"{rupees}.{paise:02d}".rstrip("0") if paise else str(rupees)
    return f"{exchange}:{name}{code}{strike}{side}"


def spot_index(exchange: str, underlying: str) -> str:
    """The name Dhan's own index row has for an underlying with F&O."""
    return _SPOT_SPELLINGS.get((exchange, underlying), underlying)


@lru_cache(maxsize=1)
def index_names() -> dict[tuple[str, str], IndexName]:
    """``(exchange, Dhan's name)`` to the name and symbol the files use."""
    table = files("app.candles_dhan") / "data" / "indices.csv"
    with table.open(encoding="utf-8", newline="") as handle:
        return {
            (row["exchange"], row["dhan_name"]): IndexName(row["name"], row["symbol"])
            for row in csv.DictReader(handle)
        }


def _monthly_code(day: date) -> str:
    return f"{day:%y}{_MONTHS[day.month - 1]}"


def _weekly_code(day: date) -> str:
    return f"{day:%y}{_WEEKLY_MONTHS[day.month - 1]}{day:%d}"
