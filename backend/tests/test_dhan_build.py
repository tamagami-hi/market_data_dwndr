"""The day files built from Dhan's answers are FYERS' files, byte for byte."""

from __future__ import annotations

import base64
import gzip
import json
from datetime import date
from pathlib import Path

import dhan_tree as market
import pytest
from dhan_world import Clock, FakeDhan, FakeKeeper, at, listing

from app.candles_dhan.build import DayBuilder
from app.candles_dhan.client import Reply, ServerTrouble
from app.candles_dhan.dayfile import source_of
from app.candles_dhan.pace import Pace
from app.candles_dhan.run import Run
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.store import Store

FIXTURES = Path(__file__).parent / "fixtures" / "dhan_candles"
MON, TUE, WED = market.DAYS


def without_disk_syncs(monkeypatch) -> None:
    monkeypatch.setattr("app.candles_dhan.packs.os.fsync", lambda _: None)
    monkeypatch.setattr("app.candles_dhan.store.SYNCHRONOUS", "OFF")


def _fyers_tree(name: str = "tree") -> dict[str, bytes]:
    packed = json.loads(gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes()))
    return {path: base64.b64decode(data) for path, data in packed.items()}


def _tree(root: Path) -> dict[str, bytes]:
    found = (root / "1MIN").rglob("*") if (root / "1MIN").is_dir() else ()
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in found if p.is_file()}
    return {name: data for name, data in files.items() if str(market.BEFORE) not in name}


def _fyers_wrote_before(root: Path) -> None:
    """FYERS has every day up to the one before the job's first."""
    for name, data in _fyers_tree().items():
        if name.endswith(f"{MON}.bin.zst"):
            path = root / name.replace(str(MON), str(market.BEFORE))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


@pytest.fixture(autouse=True)
def _no_disk_syncs(monkeypatch):
    """A sync after each of some thousand answers is most of the time these tests take."""
    without_disk_syncs(monkeypatch)


class Evenings:
    """The job on one evening after another, against the invented market."""

    def __init__(
        self, root: Path, *, since: date | None = MON, source: str = "fyers", keep: bool = False
    ):
        self.root = root
        _fyers_wrote_before(root)
        self.clock = Clock(at(MON, "16:05"))
        self.dhan = FakeDhan(market.dhan_candles())
        self.dhan.before = self._serve
        self.interfere = lambda ask: None
        self.store = Store(root)
        self.said: list[str] = []
        self.builder = DayBuilder(
            self.store,
            root,
            since=since,
            source=source,
            keep_answers=keep,
            clock=self.clock,
            say=self.said.append,
        )
        self.run = Run(
            self.store,
            self.dhan,
            FakeKeeper(),
            # After Wednesday comes a break, so that evening finishes the week.
            Sessions(frozenset({date(2026, 12, 31), date(2027, 1, 1)})),
            fetch_list=lambda: listing(market.dhan_rows(self.today)).encode(),
            files=self.builder,
            pace=Pace(clock=self.clock, sleep=self.clock.sleep),
            clock=self.clock,
            sleep=self.clock.sleep,
            say=self.said.append,
            workers=1,
        )

        self.run._free_bytes = lambda: 2**40

    today = MON

    def _serve(self, ask, token):
        given = self.interfere(ask)
        if given is not None:
            return given
        expiry = ask.instrument.expiry
        if expiry is not None and expiry < self.today:
            return Reply('{"errorCode": "DH-907"}', "DH-907")
        return None

    def on(self, day: date, clock: str = "16:05"):
        self.today = day
        self.clock.now = at(day, clock)
        return self.run.once()

    def close(self):
        self.store.close()


@pytest.fixture
def evenings(tmp_path):
    made = []

    def make(**changes):
        made.append(Evenings(tmp_path, **changes))
        return made[-1]

    yield make
    for one in made:
        one.close()


def test_three_evenings_of_dhan_give_the_same_tree_as_fyers(evenings, tmp_path):
    job = evenings()

    for day in market.DAYS:
        assert job.on(day).stopped is None

    ours, theirs = _tree(tmp_path), _fyers_tree()
    assert sorted(ours) == sorted(theirs)
    assert [path for path in theirs if ours[path] != theirs[path]] == []


def test_mcx_gives_the_same_files_as_strategyspaces_own_command(evenings, tmp_path):
    job = evenings()
    job.run._fetch_list = lambda: listing(
        [*market.dhan_rows(job.today), *market.dhan_commodities(job.today)]
    ).encode()
    job.dhan.candles |= {
        ("MCX_COMM", item.security): market.commodity_candles(item) for item in market.commodities()
    }

    for day in market.DAYS:
        assert job.on(day, "23:57").stopped is None

    ours = {name: data for name, data in _tree(tmp_path).items() if "/MCX/" in name}
    theirs = _fyers_tree("mcx")
    assert sorted(ours) == sorted(theirs)
    assert len(theirs) == 12
    assert [path for path in theirs if ours[path] != theirs[path]] == []


def test_only_the_source_differs_in_the_files_the_job_really_writes(evenings, tmp_path):
    job = evenings(source="dhan")
    job.on(MON)

    paths = [tmp_path / name for name in _tree(tmp_path)]

    assert len(paths) == 20
    assert {source_of(path) for path in paths} == {"dhan"}


def test_without_a_first_day_only_the_raw_answers_are_kept(evenings, tmp_path):
    job = evenings(since=None)

    job.on(MON)

    assert _tree(tmp_path) == {}
    assert not (tmp_path / "candles.changed.json").exists()
    assert len(job.dhan.asked) > 100


def test_no_day_before_the_first_is_written(evenings, tmp_path):
    job = evenings(since=TUE)

    job.on(MON)
    assert _tree(tmp_path) == {}
    job.on(TUE)

    assert {path[-18:-8] for path in _tree(tmp_path) if "EXPIRY" not in path} == {str(TUE)}


def test_a_day_that_has_a_file_is_never_replaced(evenings, tmp_path):
    taken = tmp_path / "1MIN/INDEX/NSE/NIFTY/2026/2026-12-28.bin.zst"
    taken.parent.mkdir(parents=True, exist_ok=True)
    taken.write_bytes(b"FYERS' own")

    evenings().on(MON)

    assert taken.read_bytes() == b"FYERS' own"
    assert (tmp_path / "1MIN/INDEX/BSE/SENSEX/2026/2026-12-28.bin.zst").is_file()


def test_the_mark_that_makes_strategyspace_scan_names_the_days(evenings, tmp_path):
    job = evenings()
    job.on(MON)

    mark = json.loads((tmp_path / "candles.changed.json").read_text())

    assert (mark["by"], mark["step"]) == ("dhan", "1MIN")
    assert (mark["from"], mark["to"]) == (str(MON), str(MON))
    assert mark["files"] == 12  # EXPIRY's four and FNO's four are not scanned
    assert mark["written_at"].endswith("+00:00")


def test_a_run_that_writes_nothing_leaves_the_mark_alone(evenings, tmp_path):
    job = evenings()
    job.on(MON)
    (tmp_path / "candles.changed.json").unlink()

    job.on(MON, "18:00")

    assert not (tmp_path / "candles.changed.json").exists()


def _fails(job, security):
    def trouble(ask):
        if ask.instrument.security_id == security:
            raise ServerTrouble("HTTP 502")

    job.interfere = trouble


def test_a_file_waits_for_every_answer_it_needs_and_is_whole_the_next_evening(evenings, tmp_path):
    job = evenings()
    _fails(job, 2031)  # M&M's cash
    job.on(MON)
    day = f"2026/{MON}.bin.zst"
    assert not (tmp_path / "1MIN/EQUITY/NSE" / day).exists()
    assert not (tmp_path / "1MIN/CHAIN/NSE/M_M" / day).exists()
    assert (tmp_path / "1MIN/CHAIN/NSE/IDEA" / day).exists()
    assert any("EQUITY NSE" in line for line in job.builder.waiting)

    job.interfere = lambda ask: None
    job.on(TUE)

    ours, theirs = _tree(tmp_path), _fyers_tree()
    for folder in ("1MIN/EQUITY/NSE", "1MIN/CHAIN/NSE/M_M"):
        assert ours[f"{folder}/{day}"] == theirs[f"{folder}/{day}"]


def test_what_fails_on_three_evenings_no_longer_holds_a_file_up(evenings, tmp_path):
    job = evenings()
    _fails(job, 22)  # NEVERTRADED

    for day in market.DAYS:
        job.on(day)

    ours, theirs = _tree(tmp_path), _fyers_tree()
    path = f"1MIN/EQUITY/NSE/2026/{WED}.bin.zst"
    assert ours[path] == theirs[path]


def test_a_candle_that_came_late_has_the_day_written_again(evenings, tmp_path):
    job = evenings(source="dhan")
    whole = job.dhan.candles[("IDX_I", 13)]
    job.dhan.candles[("IDX_I", 13)] = [r for r in whole if r[0] != at(MON, "15:39")]
    job.on(MON)
    index = tmp_path / f"1MIN/INDEX/NSE/NIFTY/2026/{MON}.bin.zst"
    chain = tmp_path / f"1MIN/CHAIN/NSE/NIFTY/2026/{MON}.bin.zst"
    before = index.read_bytes(), chain.read_bytes()

    job.dhan.candles[("IDX_I", 13)] = whole
    job.on(TUE)

    assert index.read_bytes() != before[0]
    assert chain.read_bytes() != before[1]
    assert job.store.changed() == []


def test_a_late_candle_never_touches_a_file_of_another_source(evenings, tmp_path):
    job = evenings(source="dhan")
    whole = job.dhan.candles[("IDX_I", 13)]
    job.dhan.candles[("IDX_I", 13)] = [r for r in whole if r[0] != at(MON, "15:39")]
    job.on(MON)
    name = f"1MIN/INDEX/NSE/NIFTY/2026/{MON}.bin.zst"
    path, before = tmp_path / name, _fyers_tree()[name]
    path.write_bytes(before)

    job.dhan.candles[("IDX_I", 13)] = whole
    job.on(TUE)

    assert path.read_bytes() == before


def test_an_index_without_a_spelling_is_named_and_not_asked_for(evenings, tmp_path):
    job = evenings()
    job.dhan.candles[("IDX_I", 999)] = job.dhan.candles[("IDX_I", 13)]
    rows = market.dhan_rows

    def with_new_index(day):
        from dhan_world import index

        return [*rows(day), index("NSE", 999, "NIFTY BRAND NEW")]

    job.run._fetch_list = lambda: listing(with_new_index(job.today)).encode()
    job.on(MON)

    assert 999 not in job.dhan.ids()
    assert not list((tmp_path / "1MIN/INDEX").rglob("*BRAND*"))
    assert any("NIFTY BRAND NEW" in line for line in job.said)


def test_the_files_can_be_built_again_elsewhere_while_the_answers_are_kept(evenings, tmp_path):
    job = evenings(keep=True)
    for day in market.DAYS:
        job.on(day)
    asked = len(job.dhan.asked)
    into = tmp_path / "elsewhere"

    again = DayBuilder(job.store, into, since=MON, source="fyers", say=lambda _: None)
    again.build(WED, WED, back=10)
    again.settle(WED, WED)

    assert _tree(into) == _fyers_tree()
    assert len(job.dhan.asked) == asked
