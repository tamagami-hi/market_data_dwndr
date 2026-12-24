"""The sequences three reviewers found in which a day could have been lost unseen."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, timedelta

import dhan_tree as market
import pytest
import zstandard
from dhan_world import answer, at, future, index, listing, option, stock
from test_dhan_build import MON, TUE, WED, Evenings, _fyers_tree, _tree, without_disk_syncs
from test_dhan_rolling import Dropped

from app.candles_dhan.book import Book
from app.candles_dhan.client import INTRADAY, ROLLING, Ask, RateLimited, Reply, ServerTrouble
from app.candles_dhan.dayfile import read_candles_file, read_chain_file
from app.candles_dhan.instruments import FUTURES, OPTIONS, Instrument
from app.candles_dhan.order import Phase
from app.candles_dhan.shelf import Shelf
from app.candles_dhan.store import NOTHING, Store

NOTHING_THERE = Reply('{"errorCode": "DH-907"}', "DH-907")


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    without_disk_syncs(monkeypatch)


@pytest.fixture
def evenings(tmp_path):
    made = []

    def make(kind=Evenings, **changes):
        made.append(
            kind(tmp_path, **({"source": "dhan"} | changes if kind is Evenings else changes))
        )
        return made[-1]

    yield make
    for one in made:
        one.close()


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path) as opened:
        yield opened


def _security(symbol: str) -> int:
    return next(i.security for i in market.contracts() if i.fyers == symbol)


def _wide(root, line, day):
    path = root / f"1MIN/FNO/{line}/{day:%Y}/{day}.bin.zst"
    header, rows = read_candles_file(path.read_bytes())
    return {i.symbol: found for i, found in zip(header.instruments, rows, strict=True)}


def _work(root) -> list[str]:
    return sorted(p.name for p in (root / "_state/dhan/work").rglob("*") if p.is_file())


# --- a contract's last day ------------------------------------------------------------------


@pytest.mark.parametrize("silence", [NOTHING_THERE, Reply(json.dumps(answer([])))])
def test_a_future_that_is_silent_on_its_last_day_is_named_and_asked_for_again(evenings, silence):
    job = evenings()
    job.on(MON)
    security = _security("NSE:NIFTY26DECFUT")
    job.interfere = lambda ask: silence if ask.instrument.security_id == security else None

    report = job.on(TUE)

    assert report.silent == ["NSE NIFTY 2026-12-29 future"]
    job.interfere = lambda ask: None
    serve, job.dhan.before = job.dhan.before, lambda ask, token: None  # Dhan still has it
    report = job.on(WED)
    job.dhan.before = serve
    assert security in [a.instrument.security_id for a in job.dhan.asked if a.last == TUE]
    assert report.silent == []
    assert "NSE:NIFTY26DECFUT" in _wide(job.root, "NSE/NIFTY", TUE)


def test_a_strike_that_simply_did_not_trade_on_its_last_day_is_no_alarm(evenings):
    job = evenings()
    job.on(MON)
    quiet = _security("NSE:NIFTY26DEC22100CE")
    rows = job.dhan.candles[("NSE_FNO", quiet)]
    job.dhan.candles[("NSE_FNO", quiet)] = [r for r in rows if r[0] < at(TUE, "00:00")]

    report = job.on(TUE)

    assert report.silent == []
    assert (job.root / f"1MIN/CHAIN/NSE/NIFTY/2026/{TUE}.bin.zst").is_file()


def test_what_stays_silent_is_given_up_after_three_sessions_and_stays_in_the_report(evenings):
    job = evenings()
    job.on(MON)
    security = _security("NSE:NIFTY26DECFUT")
    job.interfere = lambda ask: NOTHING_THERE if ask.instrument.security_id == security else None
    job.on(TUE)
    price = 25_000.0
    asked = []
    for day in (WED, date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6)):
        if day != WED:
            for key in (("IDX_I", 13), ("IDX_I", 21)):
                job.dhan.candles[key] += [(at(day, "09:15"), *[price] * 4, 1, 0)]
        before = len(job.dhan.asked)
        report = job.on(day)
        ids = [a.instrument.security_id for a in job.dhan.asked[before:]]
        asked.append(security in ids)

    assert asked == [True, True, False, False]
    assert any("NSE NIFTY 2026-12-29" in line for line in report.lost)


@pytest.mark.parametrize("kind", ["halt", "one failed strike"])
def test_a_restart_in_the_middle_of_an_expiry_goes_on_with_the_rest(evenings, kind):
    """The strikes near the money are held; those still missing did not trade today."""
    job = evenings()
    job.on(MON)
    expiring = {i.security for i in market.contracts() if i.name == "NIFTY" and i.expiry == TUE}
    seen = Counter()

    def interrupt(ask):
        if ask.instrument.security_id in expiring and ask.instrument.is_option:
            seen["asked"] += 1
            if kind == "halt" and seen["asked"] > 40:
                raise RateLimited("HTTP 429")
            if kind != "halt" and ask.instrument.strike_paise == 2_200_000:
                raise ServerTrouble("HTTP 502")
        return None

    job.interfere = interrupt
    job.on(TUE)
    job.interfere = lambda ask: None

    report = job.on(TUE, "19:00")

    assert report.unserved == []
    assert all(job.store.held(i).to == TUE for i in job.store.instruments(TUE, "NSE_FNO", "NIFTY"))
    name = f"1MIN/CHAIN/NSE/NIFTY/2026/{TUE}.bin.zst"
    ours, theirs = (read_chain_file(t[name]) for t in (_tree(job.root), _fyers_tree()))
    assert [r.tolist() for r in ours.calls] == [r.tolist() for r in theirs.calls]


def test_an_expiry_dropped_half_way_through_goes_to_the_fallback(evenings):
    job = evenings(Dropped)
    drop = job.interfere
    seen = Counter()

    def drops_later(ask):
        if ask.path == INTRADAY and ask.instrument.security_id in job.expiring:
            seen[job.today] += 1
            if seen[TUE] <= 40:
                return None
        return drop(ask)

    job.interfere = drops_later
    job.on(MON)

    report = job.on(TUE)

    assert report.unserved == ["NSE NIFTY 2026-12-29"]
    assert len([a for a in job.dhan.asked if a.path == ROLLING]) == 42


def test_a_contract_never_held_and_refused_to_the_end_is_told_as_lost(evenings):
    job = evenings()
    security = _security("NSE:NIFTY26DECFUT")
    job.interfere = lambda ask: NOTHING_THERE if ask.instrument.security_id == security else None
    job.on(TUE)
    for day in (WED, date(2027, 1, 4), date(2027, 1, 5)):
        if day != WED:
            for key in (("IDX_I", 13), ("IDX_I", 21)):
                job.dhan.candles[key] += [(at(day, "09:15"), *[25_000.0] * 4, 1, 0)]
        report = job.on(day)

    assert any("NSE NIFTY 2026-12-29" in line for line in report.lost)


def test_an_option_that_forgets_even_the_candles_we_have_is_not_believed(store):
    item = Instrument("NSE", "NSE_FNO", 7, "OPTIDX", "NIFTY", "", TUE, 2_500_000, "CE", "W")
    rows = answer([(at(MON, "09:15"), *[1.0] * 4, 1, 1)])

    def keep(body, day):
        ask = Ask.candles(item, MON, day)
        store.keep(ask, Reply(json.dumps(body)), session=day, asked_at=1, whole=True)

    keep(rows, MON)
    keep(answer([]), TUE)  # not even Monday's
    assert store.held(item).to == MON

    keep(rows, TUE)  # Monday's again, and no trade on Tuesday
    assert store.held(item).to == TUE


def test_refusals_from_strikes_that_never_traded_prove_nothing_on_bse(evenings):
    job = evenings()
    rows = market.dhan_rows
    many = [
        option("BSE", 70_000 + n, "TCS", str(TUE), 3_000 + 10 * n, "CE", kind="OPTSTK")
        for n in range(12)
    ]
    job.run._fetch_list = lambda: listing([*rows(job.today), *many]).encode()
    job.dhan.candles[("BSE_FNO", 70_011)] = [(at(TUE, "10:00"), *[5.0] * 4, 25, 25)]
    silent = range(70_000, 70_011)
    job.interfere = lambda ask: NOTHING_THERE if ask.instrument.security_id in silent else None

    report = job.on(TUE)

    assert report.unserved == []
    assert list(_wide(job.root, "BSE/TCS", TUE)) == ["BSE:TCS26DEC3110CE"]


# --- the fallback ---------------------------------------------------------------------------


def _is(ask, strike, side) -> bool:
    return ask.path == ROLLING and (ask.body["strike"], ask.body["drvOptionType"]) == (strike, side)


def test_a_distance_that_failed_is_asked_again_as_a_distance(evenings):
    job = evenings(Dropped)
    drop = job.interfere
    trouble = {"on": True}

    def one_fails(ask):
        if trouble["on"] and _is(ask, "ATM+1", "CALL"):
            raise ServerTrouble("HTTP 500")
        return drop(ask)

    job.interfere = one_fails
    job.on(MON)
    report = job.on(TUE)
    assert [u.name for u in job.store.unserved()] == ["NIFTY"]
    assert not any("comes from" in note for note in report.notes)
    asked = len([a for a in job.dhan.asked if a.path == ROLLING])

    trouble["on"] = False
    job.on(WED)

    later = [a for a in job.dhan.asked if a.path == ROLLING][asked:]
    assert [(a.body["strike"], a.body["drvOptionType"]) for a in later] == [("ATM+1", "CALL")]
    assert job.store.unserved() == []


def test_a_strike_only_the_fallback_knows_is_on_the_chain(evenings):
    """It first traded on its last day, so no earlier answer has a candle of it."""
    job = evenings(Dropped)
    near = [i for i in job.expiring.values() if i.side == "CE" and 25_000 <= i.strike <= 25_200]
    item = next(i for i in near if len(market.candles(i)) > 20)
    key = ("NSE_FNO", item.security)
    job.dhan.candles[key] = [r for r in job.dhan.candles[key] if r[0] >= at(TUE, "00:00")]
    job.on(MON)
    job.on(TUE)

    chain = read_chain_file((job.root / f"1MIN/CHAIN/NSE/NIFTY/2026/{TUE}.bin.zst").read_bytes())

    assert len(chain.calls[chain.strikes.index(round(item.strike * 100))]) > 0


@pytest.mark.parametrize(
    "spoil",
    [
        lambda part: part | {"strike": part["strike"][:-1]},
        lambda part: part | {"open": [p + 0.001 for p in part["open"]]},
        lambda part: part | {"strike": [99_999.0] * len(part["strike"])},
        lambda part: [part],
    ],
    ids=["torn lists", "odd prices", "a strike nobody listed", "another form"],
)
def test_a_fallback_answer_that_was_not_wholly_understood_is_kept(evenings, spoil):
    job = evenings(Dropped)
    drop = job.interfere

    def spoiled(ask):
        reply = drop(ask)
        if _is(ask, "ATM+2", "CALL"):
            data = json.loads(reply.text)
            data["data"]["ce"] = spoil(data["data"]["ce"])
            return Reply(json.dumps(data))
        return reply

    job.interfere = spoiled
    job.on(MON)

    report = job.on(TUE)

    assert "NSE_FNO.jsonl.zst" in _work(job.root)
    assert any("NIFTY" in note and "kept" in note for note in report.notes)


# --- files that are in the way ---------------------------------------------------------------


@pytest.mark.parametrize("content", [b"", b"damaged"])
def test_answers_stay_while_an_unreadable_file_sits_in_their_place(evenings, content):
    job = evenings()
    path = job.root / f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    report = job.on(MON)

    assert path.read_bytes() == content
    assert "NSE_EQ.jsonl.zst" in _work(job.root)
    assert any("EQUITY NSE" in note for note in report.notes)


def test_answers_stay_while_fyers_file_of_the_day_lacks_their_candles(evenings):
    job = evenings()
    name = f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst"
    other = f"1MIN/FNO/NSE/M_M/2026/{MON}.bin.zst"
    (job.root / name).parent.mkdir(parents=True, exist_ok=True)
    (job.root / name).write_bytes(_fyers_tree()[other])  # FYERS' own, but not these contracts

    report = job.on(MON)

    assert "NSE_FNO.jsonl.zst" in _work(job.root)
    assert any("IDEA" in note for note in report.notes)


def test_a_damaged_file_of_our_own_is_left_alone_and_the_answers_stay(evenings):
    job = evenings()
    job.on(MON)
    path = job.root / f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst"
    body = zstandard.ZstdDecompressor().decompress(path.read_bytes())
    torn = zstandard.ZstdCompressor().compress(body[:-9])
    path.write_bytes(torn)

    report = job.on(TUE)  # Tuesday's answers hold Monday again

    assert path.read_bytes() == torn
    assert "NSE_FNO.jsonl.zst" in _work(job.root)
    assert any("IDEA" in note for note in report.notes)


# --- the handover ------------------------------------------------------------------------------


def _fyers_wrote(root, day, *, but: str = "nothing") -> None:
    for name, data in _fyers_tree().items():
        if name.endswith(f"{day}.bin.zst") and but not in name:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)


def test_days_before_the_first_are_kept_until_fyers_has_them(evenings):
    job = evenings(since=WED)
    _fyers_wrote(job.root, MON)  # but not Tuesday yet

    report = job.on(TUE)

    assert "NSE_FNO.jsonl.zst" in _work(job.root)
    assert any(str(TUE) in note and "DHAN_CANDLES_FROM" in note for note in report.notes)

    _fyers_wrote(job.root, TUE)
    job.on(WED)
    assert _work(job.root) == []


def test_a_day_of_fyers_counts_as_written_file_by_file(evenings):
    """The index is there and IDEA's file is not: a FYERS night that ended half way."""
    job = evenings(since=TUE)
    _fyers_wrote(job.root, MON, but="FNO/NSE/IDEA")

    report = job.on(MON)

    assert _work(job.root) == ["NSE_FNO.jsonl.zst"]
    assert any("FNO NSE IDEA" in note for note in report.notes)

    _fyers_wrote(job.root, MON)
    job.on(MON, "18:00")
    assert _work(job.root) == []


def test_answers_nobody_files_are_set_aside_after_a_fortnight_and_told(evenings):
    job = evenings()
    path = job.root / f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"damaged")
    job.on(MON)
    later = MON + timedelta(days=15)
    for key in (("IDX_I", 13), ("IDX_I", 21)):
        job.dhan.candles[key] += [(at(later, "09:15"), *[25_000.0] * 4, 1, 0)]

    report = job.on(later)

    aside = [p.relative_to(job.root).as_posix() for p in job.root.rglob("aside/*/*.zst")]
    assert f"_state/dhan/aside/{MON}/NSE_EQ.jsonl.zst" in aside
    assert not (job.root / f"_state/dhan/work/{MON}").exists()
    assert any("aside" in line for line in report.lost)


def test_chains_of_days_before_the_first_list_are_not_guessed(evenings):
    """What expired before the first list is not in it, so the nearest expiry is not known."""
    job = evenings(since=MON)
    job.on(WED)

    ours = [name for name in _tree(job.root) if str(WED) not in name]

    assert ours
    assert {name.split("/")[1] for name in ours} == {"INDEX", "FNO"}


def test_a_first_day_set_late_still_gets_every_file_since_then(evenings, tmp_path):
    job = evenings(since=None)
    job.on(MON)
    job.on(TUE)
    later = [WED + timedelta(days=n) for n in (12, 13)]
    for day in later:
        for key in (("IDX_I", 13), ("IDX_I", 21)):
            job.dhan.candles[key] += [(at(day, "09:15"), *[25_000.0] * 4, 1, 0)]
        job.on(day)
    job.builder.since = MON

    job.on(later[-1], "18:00")

    for folder in ("CHAIN/NSE/NIFTY", "EQUITY/NSE", "INDEX/NSE/NIFTY", "FUTURES/NSE/NIFTY"):
        assert (tmp_path / f"1MIN/{folder}/2026/{MON}.bin.zst").is_file(), folder


# --- names that change ---------------------------------------------------------------------------


def test_a_renamed_underlying_keeps_every_day_under_the_name_of_that_day(evenings):
    job = evenings()
    rows = market.dhan_rows

    def renamed(day):
        found = rows(day)
        if day == WED:
            found = [
                r | {"UNDERLYING_SYMBOL": r["UNDERLYING_SYMBOL"].replace("IDEA", "VIDEA")}
                for r in found
            ]
        return found

    job.run._fetch_list = lambda: listing(renamed(job.today)).encode()
    january = {i.security for i in market.contracts() if i.name == "IDEA" and i.expiry > WED}
    job.on(MON)
    job.on(TUE)  # January is not asked on Tuesday, so Wednesday's answers hold it

    job.on(WED)

    assert any("IDEA27JAN" in s for s in _wide(job.root, "NSE/IDEA", TUE))
    assert any("VIDEA27JAN" in s for s in _wide(job.root, "NSE/VIDEA", WED))
    assert january and _work(job.root) == []


def test_a_stock_that_leaves_its_series_and_returns_goes_by_each_days_name(store):
    for day, series in ((MON, "EQ"), (TUE, "BE"), (WED, "EQ")):
        store.save_list(day, _only(day, stock(77, "ABC", series=series)))
    key = ("NSE_EQ", 77, "")
    book = Book(store, Shelf(store.root))

    assert [book.form(key, day).series for day in market.DAYS] == ["EQ", "BE", "EQ"]
    for day, series in zip(market.DAYS, ("EQ", "BE", "EQ"), strict=True):
        assert [i.series for i in store.instruments(day, "NSE_EQ")] == [series]


def test_a_contract_the_evening_list_drops_keeps_its_name_for_the_answers_it_has(store):
    store.save_list(MON, _only(MON, stock(77, "ABC"), stock(78, "GONE")))
    store.save_list(MON, _only(MON, stock(77, "ABC")))

    assert [i.name for i in store.instruments(MON, "NSE_EQ")] == ["ABC"]
    assert Book(store, Shelf(store.root)).form(("NSE_EQ", 78, ""), MON).name == "GONE"


def _only(day, *rows) -> bytes:
    return listing([index("NSE", 13, "NIFTY"), *rows]).encode()


def test_an_expiry_that_was_moved_no_longer_counts_as_its_months_last(store):
    old, new = "2027-01-26", "2027-01-25"
    for day, expiry in ((MON, old), (TUE, new)):
        rows = (option("NSE", 7, "NIFTY", expiry, 25_000, "CE"), future("NSE", 8, "NIFTY", expiry))
        store.save_list(day, _only(day, *rows))

    assert store.expiries("NSE", "NIFTY", OPTIONS) == [date(2027, 1, 25)]
    assert store.expiries("NSE", "NIFTY", FUTURES) == [date(2027, 1, 25)]


def test_an_expiry_that_passed_still_counts_although_a_list_is_missing(store):
    store.save_list(MON, _only(MON, option("NSE", 7, "NIFTY", str(TUE), 25_000, "CE")))
    store.save_list(WED, _only(WED, option("NSE", 9, "NIFTY", "2027-01-25", 25_000, "CE")))

    assert store.expiries("NSE", "NIFTY", OPTIONS) == [TUE, date(2027, 1, 25)]


def test_a_contract_whose_expiry_moved_is_asked_from_where_it_was_held(store):
    old, new = date(2027, 1, 26), date(2027, 1, 25)
    store.save_list(MON, _only(MON, option("NSE", 7, "NIFTY", str(old), 25_000, "CE")))
    [item] = [i for i in store.instruments(MON) if i.is_option]
    before = date(2026, 12, 21)
    store.keep(
        Ask.candles(item, before, before),
        Reply(json.dumps(answer([]))),
        session=before,
        asked_at=1,
        whole=True,
    )
    store.save_list(WED, _only(WED, option("NSE", 7, "NIFTY", str(new), 25_000, "CE")))
    [moved] = [i for i in store.instruments(WED) if i.is_option]

    assert moved.expiry == new
    assert store.first_listed(moved) == before + timedelta(days=1)


def test_the_second_list_of_a_day_replaces_the_first(store):
    store.save_list(MON, _only(MON, stock(77, "ABC")))
    store.save_list(TUE, _only(TUE, stock(77, "ABC"), stock(78, "OLD"), stock(79, "GONE")))
    store.save_list(TUE, _only(TUE, stock(77, "ABC"), stock(78, "NEW"), stock(80, "MORE")))

    assert [i.name for i in store.instruments(TUE, "NSE_EQ")] == ["ABC", "NEW", "MORE"]
    assert [i.name for i in store.instruments(MON, "NSE_EQ")] == ["ABC"]


def test_the_evening_list_may_drop_what_expires_that_day(store):
    store.save_list(TUE, _only(TUE, option("NSE", 7, "NIFTY", str(TUE), 25_000, "CE")))
    store.save_list(TUE, _only(TUE, stock(77, "ABC")))

    assert any(i.is_option for i in store.instruments(TUE))


# --- faults on our own side --------------------------------------------------------------


def test_a_disk_that_refuses_a_file_does_not_stop_the_asking(evenings, monkeypatch):
    job = evenings()
    gold = future("MCX", 900, "GOLD", str(MON), kind="FUTCOM", segment="M")
    rows = market.dhan_rows
    job.run._fetch_list = lambda: listing([*rows(job.today), gold]).encode()

    def refuse(*_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(job.builder, "build", refuse)

    report = job.on(MON)

    assert report.stopped is None
    assert report.phases[Phase.REST]["asked"] > 0
    assert 900 in job.dhan.ids()
    assert any("Permission denied" in note for note in report.notes)
    assert len(_work(job.root)) >= 4


def test_a_disk_that_is_nearly_full_stops_the_asking(evenings):
    job = evenings()
    job.run._free_bytes = lambda: 5 * 2**30

    report = job.on(MON)

    assert job.dhan.asked == []
    assert "GB free" in report.stopped


def test_an_answer_in_a_new_shape_is_kept_word_for_word(evenings):
    job = evenings()
    text = json.dumps({"candles": [[1, 2, 3]]})
    security = _security("NSE:NIFTY26DECFUT")
    job.interfere = lambda ask: Reply(text) if ask.instrument.security_id == security else None
    job.on(TUE)

    data = b"".join(
        zstandard.ZstdDecompressor().stream_reader(p.open("rb"), read_across_frames=True).read()
        for p in (job.root / "_state/dhan/work").rglob("NSE_FNO.jsonl.zst")
    )

    assert text in [json.loads(line)["answer"] for line in data.decode().splitlines()]


def test_a_store_whose_answers_vanished_opens_and_asks_again(tmp_path):
    with Store(tmp_path) as store:
        store.save_list(MON, _only(MON, stock(77, "ABC")))
        item = store.instruments(MON, "NSE_EQ")[0]
        rows = answer([(at(MON, "09:15"), *[1.0] * 4, 1)])
        ask = Ask.candles(item, MON, MON)
        store.keep(ask, Reply(json.dumps(rows)), session=MON, asked_at=1, whole=True)
    for pack in (tmp_path / "_state/dhan/work").rglob("*.zst"):
        pack.unlink()

    with Store(tmp_path) as store:
        assert store.packs() == []
        assert len(store.rows(item, MON, MON)) == 0
        assert store.held(item) == NOTHING
        assert any("NSE_EQ" in line for line in store.lost(MON))


@pytest.mark.parametrize("huge", ["9" * 30, "0", "-5"])
def test_an_id_no_store_can_hold_is_a_refused_row(huge):
    import io

    from app.candles_dhan.instruments import read_list

    found = read_list(io.StringIO(listing([index("NSE", 13, "NIFTY"), stock(huge, "ODD")])))

    assert len(found.refused) == 1


@pytest.mark.parametrize("name", [".", ".."])
def test_a_name_that_is_a_way_through_folders_is_a_refused_row(name):
    import io

    from app.candles_dhan.instruments import read_list

    found = read_list(io.StringIO(listing([index("NSE", 13, "NIFTY"), stock(5, name)])))

    assert len(found.refused) == 1


@pytest.mark.parametrize("field", ["timestamp", "volume", "open_interest", "open"])
@pytest.mark.parametrize("value", [10**400, 10**25, 1e300])
def test_a_number_beyond_reason_is_odd_and_never_an_error(field, value):
    from app.candles_dhan.answers import read_candles

    given = answer([(at(MON, "09:15"), *[1.0] * 4, 5, 5), (at(MON, "09:16"), *[1.0] * 4, 5, 5)])
    given[field][0] = value

    found = read_candles(json.dumps(given), has_oi=True)

    assert len(found.rows) >= 1
    assert found.rows["stamp"][-1] == at(MON, "09:16")


def test_an_instrument_that_answers_after_a_file_was_written_without_it_is_put_in(evenings):
    job = evenings()

    def fails(ask):
        if ask.instrument.security_id == 14366:
            raise ServerTrouble("HTTP 502")

    job.interfere = fails
    for day in market.DAYS:
        report = job.on(day)
    path = f"1MIN/EQUITY/NSE/2026/{WED}.bin.zst"
    assert "NSE:IDEA-EQ" not in _wide_names(job.root / path)
    assert any("IDEA" in line for line in report.lacking)

    job.interfere = lambda ask: None
    later = date(2027, 1, 4)
    for key in (("IDX_I", 13), ("IDX_I", 21)):
        job.dhan.candles[key] += [(at(later, "09:15"), *[25_000.0] * 4, 1, 0)]
    report = job.on(later)

    assert "NSE:IDEA-EQ" in _wide_names(job.root / path)
    assert report.lacking == []


def test_a_file_that_waits_past_the_look_back_is_not_forgotten(evenings):
    job = evenings()
    trouble = {"on": True}

    def fails(ask):
        if trouble["on"] and ask.instrument.security_id == 14366:
            raise ServerTrouble("HTTP 502")

    job.interfere = fails
    job.on(MON)  # IDEA fails once, and the next run is only a fortnight later
    trouble["on"] = False
    path = job.root / f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst"
    later = MON + timedelta(days=14)
    for key in (("IDX_I", 13), ("IDX_I", 21)):
        job.dhan.candles[key] += [(at(later, "09:15"), *[25_000.0] * 4, 1, 0)]
    assert not path.exists()
    job.builder.build(later, later)
    assert any("EQUITY NSE 2026 2026-12-28" in line for line in job.store.lost(MON))

    report = job.on(later)

    assert path.is_file()
    assert not any("EQUITY" in line for line in report.lost)


def _wide_names(path) -> list[str]:
    return [i.symbol for i in read_candles_file(path.read_bytes())[0].instruments]


def test_a_contract_never_seen_to_trade_is_asked_for_its_whole_window_each_time():
    from app.candles_dhan.order import first_day
    from app.candles_dhan.store import Held

    window = TUE - timedelta(days=87)
    assert first_day(Held(to=MON), TUE, None) == window
    assert first_day(Held(to=MON, last_day=date(2026, 11, 3)), TUE, None) == date(2026, 11, 3)
    assert first_day(Held(to=MON), TUE, date(2026, 12, 21)) == date(2026, 12, 21)
