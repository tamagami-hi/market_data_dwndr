"""An instrument's candles on a day, wherever they are: still an answer, or filed."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np

from app.candles_dhan.catalogue import Key
from app.candles_dhan.dayfile import NO_CANDLES, HeaderInstrument
from app.candles_dhan.instruments import EQUITY, INDEX, OPTIONS, Instrument
from app.candles_dhan.names import cash_symbol, future_symbol, index_names, option_symbol
from app.candles_dhan.rolling import Strikes, strikes_of
from app.candles_dhan.shelf import EQUITY as EQUITY_FOLDER
from app.candles_dhan.shelf import INDEX_FOLDER, WIDE, Shelf
from app.candles_dhan.store import Store, merged


class Book:
    def __init__(self, store: Store, shelf: Shelf) -> None:
        self._store = store
        self._shelf = shelf
        self._months: dict[tuple[str, str], set[date]] = {}
        self._rescued: dict[tuple[str, str, date], Strikes] = {}
        self._forms: dict[Key, list[tuple[Instrument, date]]] = {}

    def begin(self) -> None:
        """Forget what a new list or a new answer may have changed."""
        self._months.clear()
        self._rescued.clear()
        self._forms.clear()

    def entry(self, item: Instrument) -> HeaderInstrument:
        """How a file's header names the instrument."""
        if item.kind == INDEX:
            return HeaderInstrument(index_names()[(item.exchange, item.name)].symbol, "index")
        if item.kind == EQUITY:
            return HeaderInstrument(cash_symbol(item), "equity")
        expiry = item.expiry.isoformat()
        if item.is_future:
            symbol = future_symbol(item.exchange, item.name, item.expiry)
            return HeaderInstrument(symbol, "future", expiry)
        symbol = option_symbol(
            item.exchange,
            item.name,
            item.expiry,
            item.strike_paise,
            item.side,
            monthly=item.expiry in self._monthly(item),
        )
        return HeaderInstrument(symbol, "option", expiry, item.strike_paise, item.side)

    def home(self, item: Instrument, day: date) -> Path:
        """The one file that holds the instrument's candles of the day for good."""
        if item.kind == INDEX:
            name = index_names()[(item.exchange, item.name)].name
            return self._shelf.path(INDEX_FOLDER, item.exchange, name, day)
        if item.kind == EQUITY:
            return self._shelf.path(EQUITY_FOLDER, item.exchange, "", day)
        return self._shelf.path(WIDE, item.exchange, item.name, day)

    def answered(self, item: Instrument, day: date) -> np.ndarray:
        """The candles among the answers that are not filed yet."""
        rows = self._store.rows(item, day, day)
        if len(rows) or item.expiry != day or not item.is_option:
            return rows
        return self._fallback(item).rows.get((item.strike_paise, item.side), rows)

    def filed(self, item: Instrument, day: date) -> np.ndarray:
        held = self._shelf.contents(self.home(item, day)).get(self.entry(item).symbol)
        return held[1] if held else NO_CANDLES

    def form(self, key: Key, day: date) -> Instrument | None:
        """The instrument as it was listed on ``day``: its name and strike can change."""
        if key not in self._forms:
            self._forms[key] = self._store.forms(key)
        forms = self._forms[key]
        listed = [item for item, first in forms if first <= day]
        return listed[-1] if listed else forms[0][0] if forms else None

    def rows(self, item: Instrument, day: date) -> np.ndarray:
        """All candles known; an answer that is not filed yet is the later word."""
        filed, answered = self.filed(item, day), self.answered(item, day)
        if not len(filed) or not len(answered):
            return answered if len(answered) else filed
        return merged([answered, filed])

    def _fallback(self, item: Instrument) -> Strikes:
        """An expiry's last day by distance from the money, if that is where it comes from."""
        place = (item.segment, item.name, item.expiry)
        if place not in self._rescued:
            records = self._store.rolling(*place) if self._store.is_rescued(item) else []
            self._rescued[place] = strikes_of((r.reply.text for r in records), item.expiry)
        return self._rescued[place]

    def _monthly(self, item: Instrument) -> set[date]:
        """The last option expiry of each month, which a symbol names by its month alone."""
        line = (item.exchange, item.name)
        if line not in self._months:
            expiries = self._store.expiries(*line, OPTIONS)
            self._months[line] = set({(d.year, d.month): d for d in expiries}.values())
        return self._months[line]
