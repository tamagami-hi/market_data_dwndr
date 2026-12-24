"""Dhan's public instrument list, read into the instruments the job asks for.

An id means something only with its segment, so the segment is the one Dhan's candle
endpoint takes (``NSE_FNO``), not the list's own letter.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

LIST_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"

INDEX = "INDEX"
EQUITY = "EQUITY"
FUTURES = frozenset({"FUTIDX", "FUTSTK", "FUTCOM"})
OPTIONS = frozenset({"OPTIDX", "OPTSTK", "OPTFUT"})
CONTRACTS = FUTURES | OPTIONS
MCX_SEGMENT = "MCX_COMM"
CASH_SEGMENT = "NSE_EQ"
INDEX_SEGMENT = "IDX_I"

_SEGMENTS = {
    ("NSE", "I"): INDEX_SEGMENT,
    ("BSE", "I"): INDEX_SEGMENT,
    ("NSE", "E"): CASH_SEGMENT,
    ("NSE", "D"): "NSE_FNO",
    ("BSE", "D"): "BSE_FNO",
    ("MCX", "M"): MCX_SEGMENT,
}
# Shares, and the units of InvITs and REITs: what the EQUITY files hold. Funds and bonds
# trade in the same segment and are not in them.
_CASH_KINDS = frozenset({"ES", "InvITU", "REIT"})
# For some days after a corporate action Dhan types a share as "Other" (BOSCHLTD on
# 2026-12-25). A company's ISIN in a share series still says what it is.
_UNTYPED = "Other"
_SHARE_SERIES = frozenset({"EQ", "BE", "BZ", "SM", "ST", "SZ", "IT", "E1"})
_COMPANY_ISIN = "INE"
_COLUMNS = (
    "EXCH_ID",
    "SEGMENT",
    "SECURITY_ID",
    "ISIN",
    "INSTRUMENT",
    "INSTRUMENT_TYPE",
    "UNDERLYING_SYMBOL",
    "SERIES",
    "SM_EXPIRY_DATE",
    "STRIKE_PRICE",
    "OPTION_TYPE",
    "EXPIRY_FLAG",
)
_EXCHANGE_TEST_SUFFIX = "NSETEST"
_NOTHING = frozenset({"", "NA"})
_SIDES = frozenset({"CE", "PE"})
# Beyond any id or strike there is, and still a number every store can hold.
_MOST = 2**53


class ListError(Exception):
    """What was fetched is not Dhan's instrument list."""


@dataclass(frozen=True, slots=True)
class Instrument:
    exchange: str
    segment: str
    security_id: int
    kind: str
    name: str
    series: str = ""
    expiry: date | None = None
    strike_paise: int = 0
    side: str = ""
    # Dhan's own word for the expiry: W, M, Q or H.
    flag: str = ""

    @property
    def is_option(self) -> bool:
        return self.kind in OPTIONS

    @property
    def is_future(self) -> bool:
        return self.kind in FUTURES


@dataclass(frozen=True)
class Listing:
    instruments: tuple[Instrument, ...]
    refused: tuple[str, ...]


def read_list(lines: Iterable[str]) -> Listing:
    """Read the CSV. A row that cannot be named is refused; the rest is used."""
    reader = csv.DictReader(lines)
    missing = [name for name in _COLUMNS if name not in (reader.fieldnames or ())]
    if missing:
        raise ListError(f"the instrument list lacks {', '.join(missing)}")
    found: dict[tuple[str, int, date | None], Instrument] = {}
    refused: list[str] = []
    for row in reader:
        segment = _SEGMENTS.get((row["EXCH_ID"], row["SEGMENT"]))
        if segment is None or not _is_wanted(row):
            continue
        try:
            item = _instrument(row, segment)
        except (ValueError, InvalidOperation) as exc:
            refused.append(f"{segment} {row['SECURITY_ID']} {row['UNDERLYING_SYMBOL']}: {exc}")
            continue
        key = (segment, item.security_id, item.expiry)
        if key in found:
            refused.append(f"{segment} {item.security_id} {item.name}: listed twice")
            continue
        found[key] = item
    if not found:
        raise ListError("the instrument list holds nothing this job asks for")
    return Listing(tuple(found.values()), tuple(refused))


def _is_wanted(row: dict[str, str]) -> bool:
    if row["INSTRUMENT"] == EQUITY:
        return row["INSTRUMENT_TYPE"] in _CASH_KINDS or _is_untyped_share(row)
    if row["UNDERLYING_SYMBOL"].endswith(_EXCHANGE_TEST_SUFFIX):
        return False
    return row["INSTRUMENT"] == INDEX or row["INSTRUMENT"] in CONTRACTS


def _is_untyped_share(row: dict[str, str]) -> bool:
    return (
        row["INSTRUMENT_TYPE"] == _UNTYPED
        and row["SERIES"] in _SHARE_SERIES
        and row["ISIN"].startswith(_COMPANY_ISIN)
    )


def _instrument(row: dict[str, str], segment: str) -> Instrument:
    kind = row["INSTRUMENT"]
    name = row["UNDERLYING_SYMBOL"].strip()
    if name in _NOTHING or not name.strip("."):
        raise ValueError(f"name {name!r}")
    security = int(row["SECURITY_ID"])
    if not 0 < security < _MOST:
        raise ValueError("an id out of all bounds")
    base = (row["EXCH_ID"], segment, security, kind, name)
    if kind == INDEX:
        return Instrument(*base)
    if kind == EQUITY:
        series = row["SERIES"].strip()
        if series in _NOTHING:
            raise ValueError("no series")
        return Instrument(*base, series=series)
    expiry = date.fromisoformat(row["SM_EXPIRY_DATE"][:10])
    flag = row["EXPIRY_FLAG"].strip()
    if kind in FUTURES:
        return Instrument(*base, expiry=expiry, flag=flag)
    side = row["OPTION_TYPE"].strip()
    if side not in _SIDES:
        raise ValueError(f"side {side!r}")
    return Instrument(
        *base,
        expiry=expiry,
        strike_paise=_strike_paise(row["STRIKE_PRICE"]),
        side=side,
        flag=flag,
    )


def _strike_paise(text: str) -> int:
    paise = Decimal(text) * 100
    if not paise.is_finite() or not 0 < paise < _MOST or paise != paise.to_integral_value():
        raise ValueError(f"strike {text!r}")
    return int(paise)
