"""The raw store: Dhan's words kept whole, found again, and mended after a crash."""

from __future__ import annotations

import io
import json
from datetime import date

import pytest
import zstandard
from dhan_world import answer, at, index, listing, option, stock

from app.candles_dhan.answers import AnswerError
from app.candles_dhan.client import Ask, Reply
from app.candles_dhan.instruments import Instrument, ListError, read_list
from app.candles_dhan.store import Store, StoreBusy, StoreError

SAT, MON, TUE = date(2026, 12, 26), date(2026, 12, 28), date(2026, 12, 29)
CALL = Instrument(
    "NSE", "NSE_FNO", 40123, "OPTIDX", "NIFTY", "", date(2026, 12, 29), 2_540_000, "CE", "M"
)
SPOT = Instrument("NSE", "IDX_I", 13, "INDEX", "NIFTY")


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path) as opened:
        yield opened


def _row(day, clock, price=100.0, volume=75, oi=900):
    return (at(day, clock), price, price, price, price, volume, oi)


def _keep(store, item, first, last, rows, *, session=None, whole=True, refusal=None):
    text = json.dumps(answer(rows)) if refusal is None else json.dumps({"errorCode": refusal})
    return store.keep(
        Ask.candles(item, first, last),
        Reply(text, refusal),
        session=session or last,
        asked_at=at(last, "16:05"),
        whole=whole,
    )


def test_nothing_is_held_of_a_contract_never_asked(store):
    held = store.held(CALL)

    assert (held.to, held.first_stamp, held.last_day) == (None, None, None)


def test_an_answer_is_kept_word_for_word_with_what_was_asked(store, tmp_path):
    text = '{"open": [1.50], "high": [1.5], "low": [1.5], "close": [1.5], "volume": [1],'
    text += f' "timestamp": [{at(MON, "09:15")}], "note": "é"}}'
    store.keep(Ask.candles(CALL, MON, MON), Reply(text), session=MON, asked_at=5, whole=True)

    pack = tmp_path / "_state/dhan/work/2026-12-28/NSE_FNO.jsonl.zst"
    reader = zstandard.ZstdDecompressor().stream_reader(pack.open("rb"), read_across_frames=True)
    [line] = [json.loads(line) for line in reader.read().decode().splitlines()]

    assert line["answer"] == text
    assert line["ask"]["securityId"] == "40123"
    assert line["of"] == ["NSE", "NIFTY", "", "2026-12-29", 2_540_000, "CE", "M"]


def test_candles_are_read_back_for_the_days_asked(store):
    _keep(store, CALL, MON, MON, [_row(MON, "09:15"), _row(MON, "09:16")])
    _keep(store, CALL, TUE, TUE, [_row(TUE, "09:15")])

    assert store.rows(CALL, TUE, TUE)["stamp"].tolist() == [at(TUE, "09:15")]
    assert len(store.rows(CALL, MON, TUE)) == 3
    assert len(store.rows(SPOT, MON, TUE)) == 0


def test_what_is_held_reaches_the_last_day_asked_even_without_a_candle_on_it(store):
    _keep(store, CALL, SAT, TUE, [_row(MON, "09:15"), _row(MON, "11:00")])

    held = store.held(CALL)

    assert (held.to, held.last_day, held.first_stamp) == (TUE, MON, at(MON, "09:15"))


def test_a_refused_contract_is_held_and_has_no_candles(store):
    _keep(store, CALL, SAT, MON, [], refusal="DH-907")

    assert store.held(CALL).to == MON
    assert len(store.rows(CALL, SAT, MON)) == 0


def test_a_contract_first_asked_and_refused_on_its_last_day_is_never_taken_as_held(store):
    for _ in range(2):
        _keep(store, CALL, MON, TUE, [], refusal="DH-907")
        assert store.held(CALL).to is None


def test_a_contract_that_never_had_a_candle_is_believed_when_refused_on_its_last_day(store):
    _keep(store, CALL, SAT, MON, [])

    _keep(store, CALL, MON, TUE, [], refusal="DH-907")

    assert store.held(CALL).to == TUE


def test_a_contract_that_traded_yesterday_and_is_refused_today_is_not_held(store):
    _keep(store, CALL, MON, MON, [_row(MON, "09:15")])

    for _ in range(3):
        _keep(store, CALL, MON, TUE, [], refusal="DH-907")
        assert store.held(CALL).to == MON

    _keep(store, CALL, MON, TUE, [_row(MON, "09:15"), _row(TUE, "09:15")])
    assert store.held(CALL).to == TUE


def test_an_ask_before_the_day_was_over_holds_nothing_but_is_kept(store):
    _keep(store, CALL, MON, TUE, [_row(TUE, "09:15")], whole=False)

    assert store.held(CALL).to is None
    assert len(store.rows(CALL, TUE, TUE)) == 1


def test_the_latest_answer_wins_a_minute_and_an_earlier_one_fills_what_it_lacks(store):
    _keep(store, CALL, MON, MON, [_row(MON, "09:15", 100.0), _row(MON, "09:16", 101.0)])
    _keep(store, CALL, MON, TUE, [_row(MON, "09:16", 105.0), _row(MON, "09:17", 106.0)])

    rows = store.rows(CALL, MON, MON)

    assert rows["open"].tolist() == [10_000, 10_500, 10_600]


def test_a_day_that_changed_since_it_was_first_answered_is_named_once(store):
    _keep(store, CALL, MON, MON, [_row(MON, "09:15")])
    assert store.changed() == []

    _keep(store, CALL, MON, TUE, [_row(MON, "09:15"), _row(MON, "15:29"), _row(TUE, "09:15")])

    assert store.changed() == [(CALL, MON)]
    store.settle_changed([(CALL, MON)])
    assert store.changed() == []


def test_a_contract_that_expired_before_it_was_held_is_named(store):
    expiring = [option("NSE", n, "NIFTY", "2026-12-28", 25000 + n, "CE") for n in (1, 2, 3)]
    store.save_list(MON, _list_of(*expiring, option("NSE", 4, "NIFTY", "2026-12-29", 1, "CE")))
    held, behind, never, _ = (i for i in store.instruments(MON) if i.is_option)
    _keep(store, held, MON, MON, [])
    _keep(store, behind, SAT, SAT, [])

    assert store.expired_unheld(SAT, TUE) == [behind, never]
    assert store.expired_unheld(TUE, TUE) == []


def test_an_expiry_dhan_stopped_serving_is_remembered_until_it_is_settled(tmp_path):
    with Store(tmp_path) as store:
        store.note_unserved(CALL)
        store.note_unserved(CALL)
    with Store(tmp_path) as store:
        [(found, expiry)] = [((u.segment, u.exchange, u.name), u.expiry) for u in store.unserved()]
        assert (found, expiry) == (("NSE_FNO", "NSE", "NIFTY"), TUE)
        store.settle_unserved(store.unserved()[0], rescued=False)
        assert store.unserved() == []


def test_the_same_day_answered_the_same_again_is_no_change(store):
    _keep(store, CALL, MON, MON, [_row(MON, "09:15")])
    _keep(store, CALL, MON, TUE, [_row(MON, "09:15"), _row(TUE, "09:15")])

    assert store.changed() == []


def test_failures_are_counted_by_session_until_an_answer_comes(store):
    for session in (MON, MON, TUE):
        store.note_failure(CALL, session)
    assert store.failures(CALL) == 2

    _keep(store, CALL, MON, TUE, [])

    assert store.failures(CALL) == 0


def test_requests_are_counted_by_day_across_a_restart(tmp_path):
    with Store(tmp_path) as store:
        store.count_requests(MON)
        store.count_requests(MON, 4)
    with Store(tmp_path) as store:
        assert (store.requests(MON), store.requests(TUE)) == (5, 0)


def _list_of(*rows) -> bytes:
    return listing([index("NSE", 13, "NIFTY"), *rows]).encode()


def test_a_contract_is_known_from_the_day_it_was_first_listed(store):
    expiring = option("NSE", 40123, "NIFTY", "2026-12-29", 25400, "CE")
    newer = option("NSE", 50001, "NIFTY", "2027-02-02", 25400, "CE")
    store.save_list(MON, _list_of(expiring))
    store.save_list(TUE, _list_of(newer))

    assert store.first_listed(CALL) is None  # there on the first list: since when is unknown
    [found] = [i for i in store.instruments(TUE) if i.security_id == 50001]
    assert store.first_listed(found) == TUE


def test_a_contract_the_evening_list_has_dropped_is_still_known_on_its_day(store):
    store.save_list(MON, _list_of(option("NSE", 40123, "NIFTY", "2026-12-29", 25400, "CE")))
    store.save_list(TUE, _list_of())

    assert CALL in store.instruments(TUE)
    assert CALL not in store.instruments(date(2026, 12, 30))


def test_a_stock_that_changed_series_goes_by_the_name_of_the_day(store):
    store.save_list(MON, _list_of(stock(77, "ABC", series="EQ")))
    store.save_list(TUE, _list_of(stock(77, "ABC", series="BE")))

    def series(day):
        return [i.series for i in store.instruments(day) if i.kind == "EQUITY"]

    assert (series(MON), series(TUE)) == (["EQ"], ["BE"])


def test_days_before_the_first_list_use_the_first_list(store):
    store.save_list(TUE, _list_of(stock(77, "ABC")))

    assert {i.name for i in store.instruments(SAT)} == {"NIFTY", "ABC"}


def test_the_list_is_kept_as_it_came(store, tmp_path):
    data = _list_of(stock(77, "ABC"))

    store.save_list(MON, data)

    kept = (tmp_path / "_state/dhan/lists/2026-12-28.csv.zst").read_bytes()
    assert zstandard.ZstdDecompressor().decompressobj().decompress(kept) == data
    assert store.newest_list() == MON
    assert read_list(io.StringIO(data.decode())).refused == ()


def test_a_list_cut_short_on_its_way_is_refused_and_the_last_one_stays(store):
    store.save_list(MON, _list_of(*(stock(n, f"S{n}") for n in range(1, 10))))

    with pytest.raises(ListError, match="holds 2"):
        store.save_list(TUE, _list_of(stock(1, "S1")))
    with pytest.raises(ListError, match="UTF-8"):
        store.save_list(TUE, b"\xff\xfe")

    assert store.newest_list() == MON
    assert len(store.instruments(TUE)) == 10


def test_a_contract_whose_expiry_was_moved_is_asked_once(store):
    moved = {"strike": 25400, "side": "CE"}
    store.save_list(MON, _list_of(option("NSE", 7, "NIFTY", "2027-03-30", **moved)))
    store.save_list(TUE, _list_of(option("NSE", 7, "NIFTY", "2027-03-29", **moved)))

    def expiries(day):
        return [str(i.expiry) for i in store.instruments(day) if i.security_id == 7]

    assert (expiries(MON), expiries(TUE)) == (["2027-03-30"], ["2027-03-29"])
    assert expiries(date(2027, 3, 30)) == []


def test_the_index_can_be_built_again_from_the_raw_files_alone(tmp_path):
    with Store(tmp_path) as store:
        store.save_list(MON, _list_of(option("NSE", 40123, "NIFTY", "2026-12-29", 25400, "CE")))
        _keep(store, CALL, MON, MON, [_row(MON, "09:15")])
        _keep(store, CALL, MON, TUE, [_row(TUE, "09:15")], whole=False)
        _keep(store, SPOT, MON, TUE, [], refusal="DH-907")
        before = [store.held(CALL), store.held(SPOT), store.instruments(MON)]
    for path in (tmp_path / "_state/dhan").glob("store.sqlite*"):
        path.unlink()

    with Store(tmp_path) as store:
        assert [store.held(CALL), store.held(SPOT), store.instruments(MON)] == before
        assert len(store.rows(CALL, MON, TUE)) == 2


def test_an_answer_written_but_not_indexed_is_found_and_a_torn_one_is_cut(tmp_path):
    with Store(tmp_path) as store:
        _keep(store, CALL, MON, MON, [_row(MON, "09:15")], session=MON)
    pack = tmp_path / "_state/dhan/work/2026-12-28/NSE_FNO.jsonl.zst"
    first = pack.read_bytes()
    state = (tmp_path / "_state/dhan/store.sqlite").read_bytes()
    with Store(tmp_path) as store:
        _keep(store, CALL, MON, TUE, [_row(TUE, "09:15")], session=MON)
    second = pack.read_bytes()[len(first) :]
    (tmp_path / "_state/dhan/store.sqlite").write_bytes(state)
    pack.write_bytes(first + second + second[:-7])

    with Store(tmp_path) as store:
        assert store.held(CALL).to == TUE
        assert pack.read_bytes() == first + second
        _keep(store, CALL, TUE, TUE, [_row(TUE, "09:16")], session=MON)
        assert len(store.rows(CALL, MON, TUE)) == 3


def test_two_jobs_never_write_one_store(tmp_path):
    with Store(tmp_path), pytest.raises(StoreBusy):
        Store(tmp_path)


def test_a_folder_that_cannot_be_written_is_said_plainly(tmp_path):
    closed = tmp_path / "closed"
    closed.mkdir(mode=0o500)

    with pytest.raises(StoreError, match="cannot write"):
        Store(closed)


def test_it_writes_nowhere_but_under_its_own_names(tmp_path):
    with Store(tmp_path) as store:
        store.save_list(MON, _list_of())
        _keep(store, CALL, MON, MON, [_row(MON, "09:15")])

    assert {p.relative_to(tmp_path).parts[:2] for p in tmp_path.rglob("*") if p.is_file()} == {
        ("_state", "dhan")
    }


def test_a_pack_can_be_forgotten_and_what_is_held_stays_known(tmp_path):
    with Store(tmp_path) as store:
        store.save_list(MON, _list_of(option("NSE", 40123, "NIFTY", "2026-12-29", 25400, "CE")))
        _keep(store, CALL, MON, MON, [_row(MON, "09:15")])
        [pack] = store.packs()
        assert [(line.segment, line.name) for line in store.lines()] == [("NSE_FNO", "NIFTY")]

        store.forget(pack.name)

        assert (store.packs(), store.lines()) == ([], [])
        assert len(store.rows(CALL, MON, MON)) == 0
        assert store.held(CALL).last_day == MON
    assert not list((tmp_path / "_state/dhan/work").rglob("*.zst"))
    with Store(tmp_path) as store:
        assert store.held(CALL).to == MON


def test_a_pack_says_which_of_its_answers_must_not_be_lost(store):
    _keep(store, CALL, MON, MON, [_row(MON, "09:15"), _row(MON, "09:16", 100.001)])
    _keep(store, SPOT, MON, MON, [_row(MON, "09:15")])
    with pytest.raises(AnswerError):
        store.keep(
            Ask.candles(SPOT, MON, MON),
            Reply('{"timestamp": 5}'),
            session=MON,
            asked_at=1,
            whole=True,
        )

    odd = {pack.name: pack.odd for pack in store.packs()}

    assert odd == {"2026-12-28/IDX_I.jsonl.zst": 1, "2026-12-28/NSE_FNO.jsonl.zst": 1}


def test_an_id_that_a_new_contract_took_over_does_not_hide_the_one_that_expired(store):
    old = option("NSE", 7, "NIFTY", "2026-12-28", strike=25400, side="CE")
    new = option("NSE", 7, "NIFTY", "2027-01-26", strike=27000, side="PE")
    store.save_list(MON, _list_of(old))
    store.save_list(TUE, _list_of(new))

    expired = [(i.security_id, str(i.expiry)) for i in store.expired_unheld(MON, TUE)]

    assert (7, "2026-12-28") in expired


def test_a_contract_that_was_moved_never_expired_on_its_old_day(store):
    moved = {"strike": 25400, "side": "CE"}
    wed, thu = date(2026, 12, 30), date(2026, 12, 31)
    store.save_list(MON, _list_of(option("NSE", 7, "NIFTY", str(wed), **moved)))
    store.save_list(TUE, _list_of(option("NSE", 7, "NIFTY", "2027-01-05", **moved)))
    store.save_list(thu, _list_of(option("NSE", 7, "NIFTY", "2027-01-05", **moved)))

    assert 7 not in [i.security_id for i in store.expired(MON, thu)]
