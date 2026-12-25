"""The nightly comparison: the job's kept answers beside FYERS' files, end to end."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import date, datetime

import dhan_tree as market
import numpy as np
import pytest
from dhan_world import IST, at, listing
from test_dhan_build import Evenings, _fyers_tree, without_disk_syncs
from test_dhan_compare import _change

from app.candles_dhan.build import DayBuilder
from app.candles_dhan.client import Reply, ServerTrouble
from app.candles_dhan.dayfile import read_candles_file, source_of
from app.candles_dhan.nightly import looks
from app.candles_dhan.nightly.against import Asked, Group, Part, compare_day
from app.candles_dhan.nightly.numbers import SCHEMA, is_complete
from app.candles_dhan.nightly.view import DayView
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.store import StoreError

MON, TUE, WED = market.DAYS
SESSIONS = Sessions(frozenset({date(2026, 12, 31), date(2027, 1, 1)}))
PARTS = [("NIFTY", "price"), ("NIFTY", "options"), ("SENSEX", "futures"), ("Cash stocks", "price")]


class Nights:
    """The job keeps its answers and writes no file; FYERS writes them all."""

    def __init__(self, root):
        self.root, self.into = root, root / "_trial" / "dhan-nightly"
        self.job = Evenings(root, since=None)
        self.job.run._fetch_list = lambda: listing(
            [*market.dhan_rows(self.job.today), *market.dhan_commodities(self.job.today)]
        ).encode()
        self.job.dhan.candles |= {
            ("MCX_COMM", i.security): market.commodity_candles(i) for i in market.commodities()
        }

    def night(self, day):
        self.job.on(day, "16:05")
        self.job.on(day, "23:57")

    def fyers_writes(self, *days, leave_out=()):
        for name, data in {**_fyers_tree(), **_fyers_tree("mcx")}.items():
            if any(str(day) in name for day in days) and not any(o in name for o in leave_out):
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

    def look(self, day, clock="23:58"):
        now = at(day, clock)
        return looks.look_at(self.root, self.into, day, SESSIONS, clock=lambda: now)

    def report(self, day) -> str:
        return looks.report_path(self.into, day).read_text()


@pytest.fixture
def nights(tmp_path, monkeypatch):
    without_disk_syncs(monkeypatch)
    made = Nights(tmp_path / "ohlc")
    yield made
    made.job.close()


def _untouched(nights) -> tuple:
    """Everything the comparison may only read."""
    files = {p: p.read_bytes() for p in (nights.root / "1MIN").rglob("*.zst")}
    packs = {p: p.read_bytes() for p in (nights.root / "_state").rglob("*.jsonl.zst")}
    rows = {
        table: nights.job.store._db.execute(f"SELECT * FROM {table}").fetchall()
        for table in ("answer", "held", "changed", "lacking", "lost", "unserved", "pinned")
    }
    return files, packs, rows


def test_the_same_night_from_both_sides_is_the_same_in_everything(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    before, asked = _untouched(nights), len(nights.job.dhan.asked)

    kept = nights.look(MON)  # beside the job, which holds its store open

    for group, part in PARTS:
        one = kept["groups"][group]["parts"][part]
        assert one["minutes"] == one["same_close"] == one["same_four"] == one["same_volume"] > 0
        assert one["widest"] is None and one["typical_paise"] == 0
        assert one["alone_ours"]["count"] == one["alone_theirs"]["count"] == 0
    assert kept["groups"]["Commodities"]["ready"] == 2
    assert kept["findings"]["count"] == 0 and kept["same_files"] > 0
    assert is_complete(kept)
    assert "FYERS has finished the whole day" in nights.report(MON)
    # Nothing was asked, and nothing of the job's or of FYERS' was changed.
    assert len(nights.job.dhan.asked) == asked
    assert _untouched(nights) == before
    written = list((nights.into / "1MIN").rglob("*.zst"))
    assert written and {source_of(path) for path in written} == {"dhan"}


def test_only_the_one_day_is_written(nights):
    for day in (MON, TUE):
        nights.night(day)
    nights.fyers_writes(MON, TUE)

    nights.look(MON)

    written = {str(path) for path in (nights.into / "1MIN").rglob("*.zst")}
    assert written and all(str(MON) in path for path in written)


def test_a_later_look_goes_on_after_the_last_answer_and_finds_the_same(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    first = nights.look(MON)
    files = {p: p.read_bytes() for p in (nights.into / "1MIN").rglob("*.zst")}

    again = nights.look(MON, "23:59")

    assert (first["look"], again["look"]) == (1, 2)
    assert again["groups"] == first["groups"]
    assert {p: p.read_bytes() for p in (nights.into / "1MIN").rglob("*.zst")} == files


def test_what_fyers_has_not_finished_is_named_and_not_counted(nights):
    nights.night(MON)
    # Of IDEA the wide file is there, made too early; of M&M nothing; no cash file; no MCX.
    out = ("CHAIN/NSE/IDEA", "FUTURES/NSE/IDEA", "NSE/M_M", "EQUITY", "MCX")
    nights.fyers_writes(MON, leave_out=out)

    kept = nights.look(MON)

    assert sorted(kept["groups"]["F&O stocks"]["unfinished"]) == ["IDEA", "M_M"]
    assert kept["groups"]["F&O stocks"]["parts"] == {}
    assert kept["groups"]["Cash stocks"]["parts"] == {}
    assert len(kept["groups"]["Commodities"]["unfinished"]) == 2
    assert not is_complete(kept)
    text = nights.report(MON)
    assert "Not finished at FYERS, so left out: Commodities; F&O stocks; Cash stocks" in text
    assert "Not compared in full yet: 28 Dec" in text
    assert kept["groups"]["NIFTY"]["parts"]["options"]["minutes"] > 0


def test_a_wide_file_without_its_options_is_not_finished(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    name = f"1MIN/FNO/MCX/CRUDEOIL/2026/{MON}.bin.zst"
    _change(nights.root, name, lambda s, rows: rows if s.endswith("FUT") else rows[:0])

    kept = nights.look(MON)

    assert kept["groups"]["Commodities"]["unfinished"] == ["CRUDEOIL"]
    assert kept["groups"]["Commodities"]["ready"] == 1


def test_before_midnight_commodities_are_left_out_and_later_they_are_not(nights):
    nights.job.on(MON, "16:05")
    nights.fyers_writes(MON)
    early = nights.look(MON, "22:00")
    assert early["groups"]["Commodities"] == {
        "ready": 0,
        "unfinished": [],
        "not_ours": [],
        "parts": {},
    }
    assert "Commodities, whose day ends near midnight" in nights.report(MON)
    assert not is_complete(early)

    nights.job.on(MON, "23:57")
    late = nights.look(MON)

    futures = late["groups"]["Commodities"]["parts"]["futures"]
    assert futures["minutes"] == futures["same_four"] > 0
    assert is_complete(late)


def test_what_expired_is_awaited_from_fyers_and_the_rest_compared(nights):
    for day in (MON, TUE):
        nights.night(day)
    nights.fyers_writes(TUE)
    whole = nights.look(TUE)
    assert whole["expiring"]["both"] > 0 and not whole["expiring"]["awaited"]
    assert whole["expiring"]["listed"] >= whole["expiring"]["both"]
    assert "all answered to their last day" in nights.report(TUE)

    def without_what_expired(symbol, rows):
        return rows[:0] if "26DEC" in symbol else rows

    _change(nights.root, f"1MIN/FNO/NSE/NIFTY/2026/{TUE}.bin.zst", without_what_expired)
    _change(nights.root, f"1MIN/FUTURES/NSE/NIFTY/2026/{TUE}.bin.zst", without_what_expired)

    kept = nights.look(TUE, "23:59")

    assert kept["expiring"]["awaited"] == ["NSE NIFTY"]
    # How many Dhan served is known at once.
    assert kept["expiring"]["both"] + kept["expiring"]["only_ours"] == whole["expiring"]["both"]
    options = kept["groups"]["NIFTY"]["parts"]["options"]
    assert options["alone_ours"]["count"] == 0  # what expired is not called Dhan's alone
    assert options["minutes"] == options["same_four"] > 0
    assert not any("NSE NIFTY" in name for name in kept["findings"]["names"][:1])
    assert "what expired that day (NSE NIFTY)" in nights.report(TUE)


def test_a_gap_is_told_in_rupees_and_per_cent_with_its_contract_and_minute(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    name = f"1MIN/FUTURES/NSE/NIFTY/2026/{MON}.bin.zst".replace("FUTURES", "FNO")

    def move(symbol, rows):
        if symbol == "NSE:NIFTY26DECFUT":
            rows["close"][3] += 1_250
        return rows

    _change(nights.root, name, move)

    kept = nights.look(MON)

    widest = kept["groups"]["NIFTY"]["parts"]["futures"]["widest"]
    assert (widest["symbol"], widest["paise"]) == ("NSE:NIFTY26DECFUT", 1_250)
    assert widest["stamp"] == at(MON, "12:00")
    assert "₹12.50" in nights.report(MON) and "NIFTY26DECFUT at 12:00" in nights.report(MON)


def test_a_contract_dhan_was_not_asked_for_is_no_difference(nights):
    """Far expiries are asked once a week."""
    kept_back = {i.security for i in market.contracts() if i.expiry == market.QUIET_EXPIRY}

    def fail(ask):
        if ask.instrument.security_id in kept_back:
            raise ServerTrouble("down")

    nights.job.interfere = fail
    nights.night(MON)
    nights.fyers_writes(MON)

    kept = nights.look(MON)

    options = kept["groups"]["SENSEX"]["parts"]["options"]
    assert options["not_answered"] > 0
    assert options["alone_theirs"]["count"] == 0
    assert kept["night"]["waiting"]["count"] > 0
    assert "Not asked of Dhan yet" in nights.report(MON)


def test_an_instrument_only_fyers_has_is_counted_if_it_traded(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    for name in (f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst",):
        _change(nights.into, name, lambda s, rows: rows[:0] if s == "NSE:21STCENMGM-BE" else rows)
    # The side folder is only written again for what is new, so the change stays.
    kept = nights.look(MON, "23:59")

    cash = kept["groups"]["Cash stocks"]["parts"]["price"]
    alone = cash["alone_theirs"]["count"] + cash["alone_quiet"]
    assert alone == 1


def test_an_answer_that_changes_a_day_is_in_the_next_look(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    future = next(i for i in market.contracts() if i.kind == "future" and i.name == "NIFTY")
    rows = [list(row) for row in nights.job.dhan.candles["NSE_FNO", future.security]]
    name = future.fyers
    [changed] = [row for row in rows if row[0] == at(MON, "15:29")]
    before = round(changed[4] * 100)
    changed[4] += 1
    nights.job.dhan.candles["NSE_FNO", future.security] = rows
    nights.night(TUE)

    kept = nights.look(MON, "23:59")

    futures = kept["groups"]["NIFTY"]["parts"]["futures"]
    assert futures["minutes"] - futures["same_close"] == 1
    # The files that are written once are written again for it, not the wide one alone.
    for folder in ("FUTURES", "FNO"):
        path = nights.into / f"1MIN/{folder}/NSE/NIFTY/2026/{MON}.bin.zst"
        header, rows = read_candles_file(path.read_bytes())
        [mine] = [r for i, r in zip(header.instruments, rows, strict=True) if i.symbol == name]
        assert mine["close"][mine["stamp"] == at(MON, "15:29")] == before + 100


def test_a_store_that_is_not_there_is_named(tmp_path):
    with pytest.raises(StoreError, match="cannot be read"):
        looks.look_at(tmp_path, tmp_path / "into", MON, SESSIONS, clock=lambda: at(MON, "23:58"))


def test_the_store_is_opened_to_read_alone(nights):
    nights.night(MON)
    with DayView(nights.root, MON) as view:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            view.count_requests(MON)
        nights.job.store.count_requests(MON)  # the job goes on writing meanwhile


def test_two_looks_are_never_under_way_at_once(nights):
    nights.night(MON)
    with looks._alone(nights.into), pytest.raises(looks.LookBusy):
        nights.look(MON)


# --- when -------------------------------------------------------------------------------------


def _kept(into, day, looked_at, *, complete=True):
    unfinished = [] if complete else ["IDEA"]
    kept = {
        "schema": SCHEMA,
        "day": f"{day}",
        "looked_at": looked_at,
        "groups": {"F&O stocks": {"unfinished": unfinished, "not_ours": []}},
        "expiring": {"awaited": []},
        "unreadable": {"count": 0},
        "night": {"with_mcx": True, "waiting": {"count": 0}},
    }
    (into / "days").mkdir(parents=True, exist_ok=True)
    (into / "days" / f"{day}.json").write_text(json.dumps(kept))


def _due(into, day, clock, **given):
    now = datetime.fromtimestamp(at(day, clock), IST)
    found = looks.due(into, now, SESSIONS, **{"first": date(2026, 12, 25), "until": None, **given})
    return found[0] if found else None


@pytest.mark.parametrize(
    ("last", "now", "is_due"),
    [
        (None, (MON, "21:59"), False),
        (None, (MON, "22:00"), True),
        ((MON, "22:00"), (MON, "23:59"), False),
        ((MON, "22:00"), (TUE, "01:00"), True),
        ((TUE, "01:00"), (TUE, "06:59"), False),
        ((TUE, "01:00"), (TUE, "07:00"), True),  # in the pause before the token
        ((TUE, "01:00"), (TUE, "12:00"), False),  # never in the market's hours
        ((TUE, "07:00"), (TUE, "20:30"), True),
        ((TUE, "20:30"), (WED, "07:00"), False),  # all was there
    ],
)
def test_a_day_is_looked_at_in_the_night_the_morning_and_the_next_evening(
    tmp_path, last, now, is_due
):
    if last is not None:
        _kept(tmp_path, MON, at(*last))

    found = _due(tmp_path, *now)

    assert (found == MON) is is_due


def test_a_day_that_was_not_finished_gets_one_more_look(tmp_path):
    _kept(tmp_path, TUE, at(WED, "07:00"))
    _kept(tmp_path, MON, at(TUE, "20:30"), complete=False)

    assert _due(tmp_path, WED, "07:05") == MON


def test_the_newest_day_comes_first_and_none_before_the_first_list_or_after_fyers(tmp_path):
    assert _due(tmp_path, WED, "07:00") == TUE
    assert _due(tmp_path, WED, "07:00", first=WED) is None
    assert _due(tmp_path, WED, "07:00", first=None) is None
    assert _due(tmp_path, WED, "07:00", until=TUE) == MON
    assert _due(tmp_path, date(2027, 1, 1), "23:00") == WED  # a holiday is no day of its own


def test_numbers_of_another_version_are_made_anew(tmp_path):
    _kept(tmp_path, MON, at(TUE, "07:00"))
    path = tmp_path / "days" / f"{MON}.json"
    path.write_text(path.read_text().replace(f'"schema": {SCHEMA}', '"schema": 0'))

    assert looks.read_day(tmp_path, MON) is None
    assert looks.all_days(tmp_path) == []


def test_what_is_kept_is_plain_json(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    kept = nights.look(MON)

    assert looks.read_day(nights.into, MON) == json.loads(json.dumps(kept))
    assert not any(isinstance(value, np.generic) for value in kept["night"].values())


def test_an_underlying_without_one_candle_on_either_side_is_not_waited_for(nights):
    """SENSEX50 has listed options and no trade: the job makes a chain, FYERS no file."""
    nights.night(MON)
    nights.fyers_writes(MON, leave_out=("NSE/IDEA/",))
    nights.look(MON)
    (nights.into / f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst").unlink()

    found = compare_day(nights.into, nights.root, MON)

    assert found.unfinished == {}
    # A file more than FYERS has is told, and is no fault.
    assert found.not_at_fyers == ["CHAIN NSE IDEA"] and found.findings == []


def test_a_chain_dhan_cannot_have_is_told_with_the_index_it_does_not_list(nights):
    """NIFTYFPI: Dhan has its contracts and not its spot, and a chain needs the spot."""
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    for folder in ("INDEX", "CHAIN"):
        (nights.into / f"1MIN/{folder}/NSE/NIFTY/2026/{MON}.bin.zst").unlink()

    def asked(symbol):
        return Asked.NOT_LISTED if symbol == "NSE:NIFTY50-INDEX" else Asked.ANSWERED

    found = compare_day(nights.into, nights.root, MON, asked)

    assert found.findings == []
    assert found.not_listed == ["NSE NIFTY", "CHAIN NSE NIFTY"]
    # Were the index listed, a chain that is not there would be a fault.
    faults = compare_day(nights.into, nights.root, MON).findings
    assert faults == ["CHAIN NSE NIFTY: only from FYERS"]


def test_an_indexs_so_called_volume_excuses_no_last_price(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)

    def end_elsewhere(symbol, rows):
        if symbol in ("NSE:NIFTY50-INDEX", "NSE:M&M-EQ"):
            last = rows["stamp"] == at(MON, "15:29")
            rows["close"][last] += rows["close"][last] // 100
            rows["volume"][last] += 1
        return rows

    for name in ("INDEX/NSE/NIFTY", "EQUITY/NSE"):
        _change(nights.into, f"1MIN/{name}/2026/{MON}.bin.zst", end_elsewhere)

    parts = compare_day(nights.into, nights.root, MON).parts

    index, shares = (parts[(g, Part.PRICE)].measure for g in (Group.NIFTY, Group.STOCKS))
    assert (index.far_lasts, index.fuller_lasts) == (1, 0)
    assert (shares.far_lasts, shares.fuller_lasts) == (1, 1)


def test_a_chain_that_fyers_lacks_is_a_fault_if_it_has_the_contracts(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    (nights.root / f"1MIN/CHAIN/BSE/SENSEX/2026/{MON}.bin.zst").unlink()

    found = compare_day(nights.into, nights.root, MON)

    assert found.not_at_fyers == []
    assert found.unfinished == {Group.SENSEX: ["SENSEX"]}


def test_of_a_day_before_the_first_list_the_numbers_say_so(nights):
    nights.night(TUE)
    nights.fyers_writes(MON, TUE)

    assert nights.look(MON, "23:58")["expiring"]["before_lists"] is True
    assert nights.look(TUE)["expiring"]["before_lists"] is False


def test_an_underlying_dhan_has_no_candle_of_is_told_by_its_contracts(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    (nights.into / f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst").unlink()

    found = compare_day(nights.into, nights.root, MON)

    options = found.parts[(Group.STOCKS, Part.OPTIONS)]
    assert options.only_theirs and all("IDEA" in symbol for symbol in options.only_theirs)
    assert options.lacking_minutes > 0
    assert found.not_ours == {}


def test_a_file_that_waits_for_an_answer_is_no_finding(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    paths = [f"FUTURES/NSE/NIFTY/2026/{MON}", f"EXPIRY/NSE/NIFTY/2026/{MON}/2027-01-05"]
    for path in paths:
        (nights.into / f"1MIN/{path}.bin.zst").unlink()

    found = compare_day(nights.into, nights.root, MON)
    assert len(found.findings) == 2

    awaited = [path.replace("/", " ") for path in paths]
    assert compare_day(nights.into, nights.root, MON, awaited=awaited).findings == []


def test_a_contract_that_traded_busily_and_dhan_lacks_is_named(nights, monkeypatch):
    monkeypatch.setattr("app.candles_dhan.nightly.against.BUSY_MINUTES", 3)
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    gone = "NSE:NIFTY26DECFUT"
    name = f"1MIN/FNO/NSE/NIFTY/2026/{MON}.bin.zst"
    _change(nights.into, name, lambda s, rows: rows[:0] if s == gone else rows)

    futures = compare_day(nights.into, nights.root, MON).parts[(Group.NIFTY, Part.FUTURES)]

    assert futures.only_theirs == futures.lacking_busy == [gone]
    assert futures.lacking_minutes >= 3

    # One that traded a little is counted, and not called busy.
    monkeypatch.setattr("app.candles_dhan.nightly.against.BUSY_MINUTES", 300)
    futures = compare_day(nights.into, nights.root, MON).parts[(Group.NIFTY, Part.FUTURES)]
    assert (futures.only_theirs, futures.lacking_busy) == ([gone], [])


def test_contracts_dhan_drops_on_their_last_evening_are_missing_and_not_merely_late(nights):
    """The question of Tuesday 29 December. Not answered would sound as if there were time."""
    nights.night(MON)
    gone = {
        i.security
        for i in market.contracts()
        if i.expiry == TUE and i.kind == "option" and i.name == "IDEA"
    }

    def refuse(ask):
        if nights.job.today == TUE and ask.instrument.security_id in gone:
            return Reply('{"errorCode": "DH-907"}', "DH-907")
        return None

    nights.job.interfere = refuse
    nights.night(TUE)
    nights.fyers_writes(TUE)

    kept = nights.look(TUE)

    assert kept["expiring"]["unserved"]["count"] > 0
    assert all("IDEA" in name for name in kept["expiring"]["unserved"]["names"])
    assert kept["expiring"]["only_theirs"]["count"] > 0
    assert "Dhan did not serve" in nights.report(TUE)


# --- what a second reader broke without a test to notice ---------------------------------------


def test_what_is_answered_while_a_look_is_under_way_is_not_called_missing(nights, monkeypatch):
    """The job goes on asking: a contract answered after its file was made is no gap of Dhan's."""
    late = {i.security for i in market.contracts() if i.expiry == market.QUIET_EXPIRY}

    def fail(ask):
        if ask.instrument.security_id in late:
            raise ServerTrouble("down")

    nights.job.interfere = fail
    nights.night(MON)
    nights.fyers_writes(MON)
    settle = DayBuilder.settle

    def answered_meanwhile(self, *days):
        notes = settle(self, *days)
        if isinstance(self._store, DayView):
            nights.job.interfere = lambda ask: None
            nights.job.on(MON, "23:59")
        return notes

    monkeypatch.setattr(DayBuilder, "settle", answered_meanwhile)

    options = nights.look(MON)["groups"]["SENSEX"]["parts"]["options"]

    assert options["not_answered"] > 0
    assert (options["alone_theirs"]["count"], options["lacking_minutes"]) == (0, 0)


def test_a_later_look_takes_in_only_what_is_new_but_all_of_it_once_mcx_is_over(nights):
    nights.job.on(MON, "16:05")
    nights.fyers_writes(MON)
    first = nights.look(MON, "22:00")
    seen = []
    init = DayView.__init__

    def note(self, root, day, *, after=0, with_mcx=True):
        seen.append((after, with_mcx))
        init(self, root, day, after=after, with_mcx=with_mcx)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(DayView, "__init__", note)
        nights.look(MON, "22:30")
        nights.job.on(MON, "23:57")
        nights.look(MON)
        last = nights.look(MON, "23:59")
        shutil.rmtree(nights.into / "1MIN")
        nights.look(MON, "23:59")

    upto = first["night"]["upto"]
    assert upto > 0
    # Again before midnight; all at once when MCX is over; only the new; all, for want of files.
    assert seen == [(upto, False), (0, True), (last["night"]["upto"], True), (0, True)]


def test_the_view_shows_only_the_answers_after_the_last_look(nights):
    nights.night(MON)
    with DayView(nights.root, MON) as view:
        assert view.lines() and view.unfiled("IDX_I")
        newest = view.newest_answer
    with DayView(nights.root, MON, after=newest) as view:
        assert view.lines() == [] and view.unfiled("IDX_I") == []


def test_a_special_session_has_hours_of_its_own(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    ordinary = nights.look(MON)["groups"]["NIFTY"]["parts"]["price"]

    special = Sessions(SESSIONS.holidays, special=frozenset({MON}))
    now = at(MON, "23:59")
    kept = looks.look_at(nights.root, nights.into, MON, special, clock=lambda: now)

    assert ordinary["late_theirs"] > 0
    assert kept["groups"]["NIFTY"]["parts"]["price"]["late_theirs"] == 0


def test_a_chain_of_another_expiry_and_a_file_that_is_torn_are_told(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    chains = nights.into / "1MIN/CHAIN"
    path = chains / f"NSE/NIFTY/2026/{MON}.bin.zst"
    path.write_bytes(
        (chains.parent / f"EXPIRY/NSE/NIFTY/2026/{MON}/2027-01-05.bin.zst").read_bytes()
    )
    (nights.into / f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst").write_bytes(b"torn")

    found = compare_day(nights.into, nights.root, MON)

    assert any("Dhan's is of 2027-01-05, FYERS' of 2026-12-29" in one for one in found.findings)
    assert any("IDEA of Dhan" in one for one in found.unreadable)


def test_a_futures_file_with_more_than_the_wide_one_is_a_file_made_too_early(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    name = f"1MIN/FNO/NSE/NIFTY/2026/{MON}.bin.zst"
    _change(nights.root, name, lambda s, rows: rows[:0] if s == "NSE:NIFTY27JANFUT" else rows)

    assert compare_day(nights.into, nights.root, MON).unfinished == {Group.NIFTY: ["NIFTY"]}


def test_a_share_that_is_off_all_day_is_named_however_many_there_are(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)

    def raise_by_a_hundredth(symbol, rows):
        if symbol == "NSE:M&M-EQ":
            rows["close"] += rows["close"] // 100
        return rows

    _change(nights.into, f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst", raise_by_a_hundredth)

    levels = compare_day(nights.into, nights.root, MON).levels

    assert list(levels) == ["NSE:M&M-EQ"]
    assert levels["NSE:M&M-EQ"] == pytest.approx(1, abs=0.05)


def test_a_contract_without_a_trade_on_one_side_alone_is_only_counted(nights):
    nights.night(MON)
    nights.fyers_writes(MON)
    nights.look(MON)
    quiet = {i.fyers for i in market.contracts() if i.kind == "option" and i.security % 11 == 9}
    name = f"1MIN/FNO/NSE/NIFTY/2026/{MON}.bin.zst"
    for root, other in ((nights.into, "only_theirs"), (nights.root, "only_ours")):
        before = (root / name).read_bytes()
        _change(root, name, lambda s, rows: rows[:0] if s in quiet else rows)
        options = compare_day(nights.into, nights.root, MON).parts[(Group.NIFTY, Part.OPTIONS)]
        assert options.only_quiet > 0 and getattr(options, other) == []
        (root / name).write_bytes(before)


def test_a_look_that_was_given_up_does_not_hold_up_an_older_day(tmp_path):
    now = datetime.fromtimestamp(at(WED, "07:05"), IST)
    given = {"first": date(2026, 12, 25), "until": None}
    newest = looks.due(tmp_path, now, SESSIONS, **given)
    assert newest[0] == TUE

    assert looks.due(tmp_path, now, SESSIONS, **given, given_up={newest})[0] == MON


def test_an_underlying_fyers_never_wrote_is_not_waited_for_once_the_rest_is_there(tmp_path):
    """SENSEX50 on 23 December: Dhan has a few candles of its options, FYERS has no file."""
    names = [f"STOCK{n}" for n in range(8)]
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    sample = _fyers_tree()[f"1MIN/FNO/NSE/M_M/2026/{MON}.bin.zst"]

    def write(root, some):
        for name in some:
            path = root / f"1MIN/FNO/NSE/{name}/2026/{MON}.bin.zst"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(sample)

    write(ours, names)
    write(theirs, names[:5])
    early = compare_day(ours, theirs, MON)
    assert early.unfinished[Group.STOCKS] == names[5:]
    assert early.not_at_fyers == []

    write(theirs, names[:7])
    late = compare_day(ours, theirs, MON)
    assert late.unfinished == {Group.CASH: ["all shares"]}
    assert late.not_at_fyers == ["FNO STOCK7"]
