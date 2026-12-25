"""A future's own candles join FYERS' files, and nothing that is in them is lost."""

from __future__ import annotations

import json
from datetime import date, timedelta

import dhan_tree as market
import numpy as np
import pytest
from dhan_world import at
from test_dhan_build import MON, TUE, WED, Evenings, _fyers_tree, without_disk_syncs

from app.candles_dhan import added, dayfile
from app.candles_dhan.dayfile import (
    CandleHeader,
    candles_file,
    candles_header,
    holds_all,
    read_candles_file,
    with_more,
)

JAN, FEB, DEC = "NSE:NIFTY27JANFUT", "NSE:NIFTY27FEBFUT", "NSE:NIFTY26DECFUT"
LIST = "_state/dhan/futures-from-dhan.json"
NAMED = "_state/dhan/futures-not-in-files.json"


@pytest.fixture(autouse=True)
def _no_disk_syncs(monkeypatch):
    without_disk_syncs(monkeypatch)


def _path(root, folder, day, line="NSE/NIFTY"):
    return root / f"1MIN/{folder}/{line}/{day:%Y}/{day}.bin.zst"


def _held(path) -> dict[str, list]:
    header, rows = read_candles_file(path.read_bytes())
    return {e.symbol: found.tolist() for e, found in zip(header.instruments, rows, strict=True)}


def _with_greeks(data: bytes) -> bytes:
    """What FYERS' own files hold beside the prices, and ours never do."""
    header, frames = dayfile._raw(data)
    body = bytearray(dayfile._opened(data, "candles", 2)[0])
    frames = np.frombuffer(body, dtype=frames.dtype, offset=len(body) - frames.nbytes)
    seen = frames["flags"] > 0
    frames["iv"][seen], frames["delta"][seen] = 0.15, -0.4
    frames["flags"][seen] |= 8 | 16
    return dayfile._compress(body, dayfile._level(header))


def _without(data: bytes, *symbols: str) -> bytes:
    header, rows = read_candles_file(data)
    pairs = zip(header.instruments, rows, strict=True)
    kept = [(e, r) for e, r in pairs if e.symbol not in symbols]
    if not kept:
        return b""
    head = [getattr(header, name) for name in ("period", "segment", "exchange", "name", "source")]
    return candles_file(CandleHeader(*head, tuple(e for e, _ in kept)), [r for _, r in kept])


def _fyers_wrote(root, *days: date, without=(JAN, FEB), only=lambda name: True) -> dict:
    """FYERS' files of these days, without the futures that were live when it was asked."""
    found = {}
    for name, data in _fyers_tree().items():
        if any(name.endswith(f"{day}.bin.zst") for day in days) and only(name):
            if "/FUTURES/NSE/NIFTY/" in name or "/FNO/NSE/NIFTY/" in name:
                data = _with_greeks(_without(data, *without))
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
            found[root / name] = data
    return found


def _trade_apart(candles) -> None:
    """In the invented market every month of a future trades alike, as no two do."""
    for item in market.contracts():
        if item.kind == "future" and item.expiry.month != 12:
            step = 3 * item.expiry.month + 4
            key = f"{item.exchange}_FNO", item.security
            candles[key] = [
                [*r[:5], 75 * (n * step % 11 + 1), r[6] + step] for n, r in enumerate(candles[key])
            ]


@pytest.fixture
def evenings(tmp_path):
    made = []

    def make(**changes):
        made.append(Evenings(tmp_path, **{"source": "dhan", "since": WED, **changes}))
        _trade_apart(made[-1].dhan.candles)
        return made[-1]

    yield make
    for one in made:
        one.close()


def _truth(symbol: str, day: date) -> list[int]:
    item = next(i for i in market.contracts() if i.fyers == symbol)
    return [r[0] for r in market.candles(item) if at(day, "00:00") <= r[0] < at(day, "23:59")]


def test_from_the_first_day_on_the_missing_futures_are_added(evenings, tmp_path):
    theirs = _fyers_wrote(tmp_path, MON, TUE)
    job = evenings()
    job.on(TUE)
    assert {p: p.read_bytes() for p in theirs} == theirs  # not before the first day
    assert not (tmp_path / LIST).exists()

    job.on(WED)

    for day in (MON, TUE):
        for folder in ("FUTURES", "FNO"):
            path = _path(tmp_path, folder, day)
            after = _held(path)
            assert [r[0] for r in after[JAN]] == _truth(JAN, day)
            assert [r[0] for r in after[FEB]] == _truth(FEB, day)
            assert holds_all(path.read_bytes(), theirs[path])
            header = candles_header(path)
            assert header.source == "fyers+dhan"
            by = "expiry" if folder == "FUTURES" else "symbol"
            order = [getattr(entry, by) for entry in header.instruments]
            assert order == sorted(order)
    listed = json.loads((tmp_path / LIST).read_text())
    assert listed[JAN] == listed[FEB] == [str(MON), str(TUE)]
    assert DEC not in listed
    mark = json.loads((tmp_path / "candles.changed.json").read_text())
    assert (mark["by"], mark["from"]) == ("dhan", str(MON))


def test_every_other_file_of_fyers_stays_as_it_was(evenings, tmp_path):
    theirs = _fyers_wrote(tmp_path, MON, TUE)
    job = evenings()
    job.on(TUE)
    job.on(WED)

    changed = {path for path, data in theirs.items() if path.read_bytes() != data}

    assert changed == {_path(tmp_path, f, d) for f in ("FUTURES", "FNO") for d in (MON, TUE)}
    assert not list((tmp_path / "_state/dhan/work").rglob("*.zst"))  # each answer is filed


def test_a_contract_the_file_holds_is_never_touched(evenings, tmp_path):
    """FYERS gave January itself, with other prices: its word stays."""
    theirs = _fyers_wrote(tmp_path, MON, TUE, without=(FEB,))
    job = evenings()
    job.on(TUE)
    key = next(i.security for i in market.contracts() if i.fyers == JAN)
    rows = job.dhan.candles["NSE_FNO", key]
    job.dhan.candles["NSE_FNO", key] = [[r[0], 1.0, 1.0, 1.0, 1.0, 1, 1] for r in rows]
    job.on(WED)

    path = _path(tmp_path, "FUTURES", MON)
    before, after = read_candles_file(theirs[path]), read_candles_file(path.read_bytes())
    place = [e.symbol for e in after[0].instruments].index(JAN)
    assert after[1][place].tolist() == before[1][1].tolist()
    assert JAN not in json.loads((tmp_path / LIST).read_text())


def test_another_contracts_candles_are_not_added_and_are_named(evenings, tmp_path):
    """FYERS' way: the later contract holds what the nearest one traded."""
    _fyers_wrote(tmp_path, MON, TUE)
    job = evenings()
    keys = {i.fyers: i.security for i in market.contracts()}
    nearest = job.dhan.candles["NSE_FNO", keys[DEC]]
    many = [[at(day, "10:00") + 60 * n, *row[1:5], 100 + 7 * n, 50] for day in (MON, TUE)
            for n, row in enumerate(nearest * 3)][:200]  # fmt: skip
    job.dhan.candles["NSE_FNO", keys[JAN]] = many
    header, rows = read_candles_file(_path(tmp_path, "FUTURES", MON).read_bytes())
    copied = np.zeros(sum(r[0] < at(TUE, "00:00") for r in many), dayfile.CANDLE)
    for n, row in enumerate(r for r in many if r[0] < at(TUE, "00:00")):
        copied[n] = (row[0], 7, *[round(p * 100) for p in row[1:5]], *row[5:])
    for folder in ("FUTURES", "FNO"):
        path = _path(tmp_path, folder, MON)
        head, held = read_candles_file(path.read_bytes())
        held = [
            copied if e.symbol == DEC else r for e, r in zip(head.instruments, held, strict=True)
        ]
        path.write_bytes(candles_file(head, held))
    job.on(TUE)
    job.on(WED)

    assert JAN not in _held(_path(tmp_path, "FUTURES", MON))
    assert FEB in _held(_path(tmp_path, "FUTURES", MON))
    named = json.loads((tmp_path / NAMED).read_text())["not_its_own"]
    assert named[JAN][str(MON)] == f"the candles of {DEC}"
    assert any("not added" in text for text in job.said)
    assert list((tmp_path / "_state/dhan/work").rglob("NSE_FNO*"))  # the answer is kept


@pytest.mark.parametrize(("factor", "refused"), [(1.0, True), (1.006, False)])
def test_a_few_trades_are_a_copy_only_with_the_same_turnover(evenings, tmp_path, factor, refused):
    """December trades once at noon, and January too: at December's price, or at its own."""
    _fyers_wrote(tmp_path, MON, TUE)
    day = np.zeros(1, dayfile.CANDLE)
    day[0] = (at(MON, "12:00"), 7, *[2_500_000] * 4, 75, 10)
    for folder in ("FUTURES", "FNO"):
        path = _path(tmp_path, folder, MON)
        head, held = read_candles_file(path.read_bytes())
        held = [day if e.symbol == DEC else r for e, r in zip(head.instruments, held, strict=True)]
        path.write_bytes(candles_file(head, held))
    job = evenings()
    key = "NSE_FNO", next(i.security for i in market.contracts() if i.fyers == JAN)
    later = [r for r in job.dhan.candles[key] if r[0] > at(TUE, "00:00")]
    job.dhan.candles[key] = [[at(MON, "12:00"), *[25_000.0 * factor] * 4, 75, 20], *later]
    job.on(TUE)
    job.on(WED)

    assert (JAN not in _held(_path(tmp_path, "FUTURES", MON))) is refused
    named = json.loads((tmp_path / NAMED).read_text())["not_its_own"]
    assert ("too few trades" in named.get(JAN, {}).get(str(MON), "")) is refused


def test_a_day_fyers_has_not_written_yet_waits_for_it(evenings, tmp_path):
    job = evenings(since=TUE)
    job.on(MON)
    job.on(TUE)

    assert not _path(tmp_path, "FUTURES", MON).exists()
    named = json.loads((tmp_path / NAMED).read_text())["not_added"]
    assert "no file of FYERS" in named[JAN][str(MON)]

    _fyers_wrote(tmp_path, MON)
    job.on(WED)

    assert JAN in _held(_path(tmp_path, "FUTURES", MON))
    assert json.loads((tmp_path / NAMED).read_text())["not_added"] == {}


def test_an_underlying_fyers_had_nothing_of_gets_a_file_after_a_week(
    evenings, tmp_path, monkeypatch
):
    _fyers_wrote(tmp_path, MON, TUE, only=lambda name: "/M_M/" not in name)
    job = evenings()
    job.on(TUE)
    path = _path(tmp_path, "FUTURES", MON, "NSE/M_M")
    job.on(WED)
    # FYERS may still write it, and then with everything in it.
    assert not path.exists()
    named = json.loads((tmp_path / NAMED).read_text())["not_added"]
    assert "no file of FYERS" in named["NSE:M&M27JANFUT"][str(MON)]

    monkeypatch.setattr(added, "_NO_MORE_AFTER", timedelta(days=1))
    job.run._gaps_done = None
    job.on(WED, "20:00")

    assert "NSE:M&M27JANFUT" in _held(path)
    assert candles_header(path).source == "dhan"


def test_what_a_crash_left_between_the_two_files_is_finished(evenings, tmp_path, monkeypatch):
    _fyers_wrote(tmp_path, MON)
    job = evenings(since=TUE)
    job.on(MON)
    place, calls = added.place_over, []

    def fails_once(path, *given):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("no space left")
        return place(path, *given)

    monkeypatch.setattr(added, "place_over", fails_once)
    job.on(TUE)
    assert JAN in _held(calls[0]) and JAN not in _held(calls[1])

    job.on(WED)

    assert JAN in _held(calls[1])
    assert len(_held(calls[0])) == len(set(_held(calls[0])))


def test_a_file_that_another_program_just_wrote_is_left_alone(evenings, tmp_path, monkeypatch):
    _fyers_wrote(tmp_path, MON, TUE)
    job = evenings()
    job.on(TUE)
    path = _path(tmp_path, "FUTURES", MON)
    newer = path.read_bytes() + b""
    more = added.with_more

    def meanwhile(data, *given):
        path.unlink()
        path.write_bytes(newer)
        return more(data, *given)

    monkeypatch.setattr(added, "with_more", meanwhile)
    job.on(WED)

    assert path.read_bytes() == newer
    named = json.loads((tmp_path / NAMED).read_text())["not_added"]
    assert "another program" in named[JAN][str(MON)]


def test_an_evening_adds_for_so_long_and_goes_on_the_next(evenings, tmp_path, monkeypatch):
    _fyers_wrote(tmp_path, MON)
    job = evenings(since=TUE)
    job.on(MON)
    monkeypatch.setattr(added, "MOST_SECONDS", 0)
    job.on(TUE)
    assert JAN not in _held(_path(tmp_path, "FNO", MON))

    monkeypatch.undo()
    without_disk_syncs(monkeypatch)
    job.on(WED)

    assert JAN in _held(_path(tmp_path, "FNO", MON))


def test_answers_are_not_set_aside_while_their_days_are_still_being_added(
    evenings, tmp_path, monkeypatch
):
    monkeypatch.setattr("app.candles_dhan.filing.ASIDE_AFTER_DAYS", 0)
    _fyers_wrote(tmp_path, MON)
    job = evenings(since=TUE)
    job.on(MON)
    monkeypatch.setattr(added, "MOST_SECONDS", 0)
    job.on(TUE)
    job.run._gaps_done = None
    job.on(TUE, "20:00")
    assert not (tmp_path / "_state/dhan/aside").exists()

    monkeypatch.setattr(added, "MOST_SECONDS", 60)
    job.on(WED)

    assert JAN in _held(_path(tmp_path, "FNO", MON))


def _late(job, symbol, *days):
    """Dhan has these days of the contract only later. Returns all it will have."""
    key = "NSE_FNO", next(i.security for i in market.contracts() if i.fyers == symbol)
    whole = job.dhan.candles[key]
    job.dhan.candles[key] = [
        r for r in whole if not any(at(d, "00:00") <= r[0] <= at(d, "23:59") for d in days)
    ]
    return key, whole


def test_a_day_that_came_late_and_was_not_added_at_once_is_not_lost(
    evenings, tmp_path, monkeypatch
):
    """The first answer covers the day without having it: that one must not be kept in its
    place. The day would be in no file, in no answer, and never asked for again."""
    _fyers_wrote(tmp_path, MON)
    job = evenings(since=TUE)
    key, whole = _late(job, JAN, MON)
    job.on(MON)
    job.dhan.candles[key] = whole
    monkeypatch.setattr(added, "MOST_SECONDS", 0)
    job.on(TUE)
    item = next(i for i in job.store.instruments(TUE) if (i.segment, i.security_id) == key)
    assert len(job.store.rows(item, MON, MON)) == 7

    monkeypatch.setattr(added, "MOST_SECONDS", 60)
    job.on(WED)

    assert JAN in _held(_path(tmp_path, "FNO", MON))


def test_a_day_that_cannot_be_added_yet_waits_however_long(evenings, tmp_path, monkeypatch):
    monkeypatch.setattr("app.candles_dhan.filing.ASIDE_AFTER_DAYS", 0)
    job = evenings(since=TUE)  # FYERS has not written Monday
    job.on(MON)
    job.on(TUE)
    assert not list((tmp_path / "_state/dhan/aside").rglob("NSE_FNO*"))

    _fyers_wrote(tmp_path, MON)
    job.on(WED)

    assert JAN in _held(_path(tmp_path, "FNO", MON))


def test_a_day_refused_for_good_is_set_aside_in_time_and_stays_named(
    evenings, tmp_path, monkeypatch
):
    monkeypatch.setattr("app.candles_dhan.filing.ASIDE_AFTER_DAYS", 0)
    monkeypatch.setattr(added.Adding, "_why_not", lambda *_: "the candles of another")
    _fyers_wrote(tmp_path, MON)
    job = evenings(since=TUE)
    job.on(MON)
    job.on(TUE)
    job.on(WED)

    assert list((tmp_path / "_state/dhan/aside").rglob("NSE_FNO*"))
    named = json.loads((tmp_path / NAMED).read_text())
    assert named["not_its_own"][JAN] == {str(MON): "the candles of another"}
    assert JAN not in named["not_added"]


def test_even_a_day_that_never_comes_does_not_wait_for_ever(evenings, tmp_path, monkeypatch):
    monkeypatch.setattr("app.candles_dhan.filing.WAITING_AFTER_DAYS", 0)
    monkeypatch.setattr("app.candles_dhan.filing.ASIDE_AFTER_DAYS", 0)
    job = evenings(since=TUE)  # FYERS never writes Monday
    job.on(MON)
    report = job.on(TUE)

    assert list((tmp_path / "_state/dhan/aside").rglob("NSE_FNO*"))
    assert any("NSE_FNO" in text and "set aside" in text for text in report.lost)


def test_a_damaged_file_of_the_busiest_costs_its_own_day_alone(evenings, tmp_path):
    _fyers_wrote(tmp_path, MON, TUE)
    path = _path(tmp_path, "FUTURES", MON)
    path.write_bytes(path.read_bytes()[:40])
    job = evenings()
    job.on(TUE)
    job.on(WED)

    assert JAN in _held(_path(tmp_path, "FUTURES", TUE))
    named = json.loads((tmp_path / NAMED).read_text())["not_added"]
    assert named[JAN][str(MON)].startswith("its file:")


def test_an_answer_stays_while_fyers_file_cannot_be_read_to_its_end(evenings, tmp_path):
    """Its header still names the contract."""
    _fyers_wrote(tmp_path, MON, TUE, without=())
    path = _path(tmp_path, "FNO", MON)
    path.write_bytes(path.read_bytes()[:-200])
    job = evenings()
    job.on(TUE)
    job.on(WED)

    assert list((tmp_path / "_state/dhan/work").rglob("NSE_FNO*"))
    assert any("no file of FYERS holds" in text for text in job.said)


def test_a_file_that_would_lose_a_value_is_not_replaced(evenings, tmp_path, monkeypatch):
    theirs = _fyers_wrote(tmp_path, MON, TUE)
    job = evenings()
    job.on(TUE)
    monkeypatch.setattr(added, "with_more", lambda data, more, source: candles_file(
        CandleHeader(str(MON), "FUTURES", "NSE", "NIFTY", source, tuple(e for e, _ in more)),
        [r for _, r in more],
    ))  # fmt: skip
    job.on(WED)

    assert {p: p.read_bytes() for p in theirs} == theirs
    named = json.loads((tmp_path / NAMED).read_text())["not_added"]
    assert "not keep every value" in named[JAN][str(MON)]


def test_what_was_not_added_stays_named_on_an_evening_that_ends_early(
    evenings, tmp_path, monkeypatch
):
    job = evenings(since=TUE)
    job.on(MON)
    job.on(TUE)
    monkeypatch.setattr(
        added.Adding, "add", lambda self, session, **_: added.Added(is_cut_short=True)
    )
    job.on(WED)

    named = json.loads((tmp_path / NAMED).read_text())["not_added"]
    assert "no file of FYERS" in named[JAN][str(MON)]


# --- the file itself --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def wide() -> tuple[bytes, list]:
    whole = _fyers_tree()[f"1MIN/FNO/NSE/NIFTY/2026/{MON}.bin.zst"]
    header, rows = read_candles_file(whole)
    pairs = list(zip(header.instruments, rows, strict=True))
    more = [(e, r) for e, r in pairs if e.symbol in (JAN, FEB)]
    return _with_greeks(_without(whole, JAN, FEB)), more


def test_joining_gives_the_file_that_would_have_been_written_whole(wide):
    whole = _fyers_tree()[f"1MIN/FNO/NSE/NIFTY/2026/{MON}.bin.zst"]
    plain = _without(whole, JAN, FEB)

    assert with_more(plain, wide[1], "fyers") == whole


def test_iv_the_greeks_and_every_flag_stay(wide):
    before, more = wide
    after = with_more(before, more)

    (new_header, new), (old_header, old) = dayfile._raw(after), dayfile._raw(before)
    places = [new_header.instruments.index(e) for e in old_header.instruments]
    at_old = np.isin(new["stamp"], old["stamp"])
    assert (new["iv"][at_old][:, places] == old["iv"]).all() and (old["iv"] > 0).any()
    assert (new["flags"][at_old][:, places] == old["flags"]).all()
    assert new_header.source == "fyers+dhan"


def test_a_minute_only_the_new_contract_has_is_empty_for_the_others(wide):
    before, [(entry, rows), *_] = wide
    late = rows.copy()
    late["stamp"] += 30 * 86_400

    after = with_more(before, [(entry, late)])

    assert holds_all(after, before)
    header, found = read_candles_file(after)
    assert found[header.instruments.index(entry)].tolist() == late.tolist()


@pytest.mark.parametrize("column", ["iv", "close", "flags", "oi"])
def test_a_lost_or_changed_value_is_noticed(wide, column):
    before, more = wide
    after = with_more(before, more)
    header, frames = dayfile._raw(after)
    body = bytearray(dayfile._opened(after, "candles", 2)[0])
    frames = np.frombuffer(body, dtype=frames.dtype, offset=len(body) - frames.nbytes)
    place = next(n for n, e in enumerate(header.instruments) if e.kind == "option")
    at = np.flatnonzero(frames["flags"][:, place])[0]
    frames[column][at, place] = 0

    assert holds_all(after, before)
    assert not holds_all(dayfile._compress(body, 3), before)


def test_a_contract_is_not_added_twice(wide):
    before, more = wide

    with pytest.raises(dayfile.DayFileError, match="already"):
        with_more(with_more(before, more), more)


def test_a_file_is_whole_only_if_it_can_be_read_to_its_end(wide, tmp_path):
    data, _ = wide
    path = tmp_path / "day.bin.zst"
    for held, whole in ((data, True), (data[:-5], False), (data[:2_000], False), (b"", False)):
        path.write_bytes(held)
        assert dayfile.is_whole(path) is whole
    body, _ = dayfile._opened(data, "candles", 2)
    path.write_bytes(dayfile._compress(bytearray(body[:-3])))
    assert not dayfile.is_whole(path)
    assert not dayfile.is_whole(tmp_path / "gone")
