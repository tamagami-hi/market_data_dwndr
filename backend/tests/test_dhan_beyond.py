"""The day's requests: a number the operator changes, and the one request over Dhan's own."""

from __future__ import annotations

import time

import pytest
from dhan_world import at, stock
from test_dhan_run import EVENING, TUE, Bench

from app.candles_dhan.beyond import Beyond
from app.candles_dhan.client import BlockWarning, RateLimited, Reply, ServerTrouble, TokenRefused
from app.candles_dhan.ist import DAY, day_start

# In the step of the shares, where all workers have something to ask.
DHANS_NUMBER, ALLOWED = 16, 22
FIRST = f"Request {DHANS_NUMBER + 1} of"
MIDNIGHT = day_start(TUE + DAY)


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """Dhan's number for a day is 16 here, and the operator allows 22. The night has more."""
    monkeypatch.setattr("app.candles_dhan.pace.DOCUMENTED", DHANS_NUMBER)
    made = []

    def make(per_day=ALLOWED, workers=1, answer=None):
        b = Bench(tmp_path / f"{len(made)}", per_day=per_day)
        b.list_rows += [stock(3_000 + n, f"SHARE{n}") for n in range(20)]
        if answer is not None:
            b.dhan.before = lambda ask, token: (
                answer() if len(b.dhan.asked) == DHANS_NUMBER + 1 else None
            )
        _restart(b, tmp_path, workers)
        made.append(b)
        return b

    yield make
    for b in made:
        b.store.close()


def _restart(b, tmp_path, workers=1) -> None:
    """A new process: it knows what is on the disk, and nothing else."""
    b.beyond = Beyond(tmp_path / "over.json", b.clock)
    b.run = b.new_run()
    b.run._asker._beyond = b.run._beyond = b.beyond
    b.run._asker._workers = workers
    b.run._pace._asked = b.store.requests(TUE)


def _raises(exc):
    def answer():
        raise exc

    return answer


def test_the_operators_number_ends_the_day_at_or_below_dhans(bench):
    b = bench(per_day=DHANS_NUMBER)

    report = b.run.once()

    assert len(b.dhan.asked) == DHANS_NUMBER
    assert "16 requests were asked" in report.stopped and report.resume_at == MIDNIGHT
    assert b.run.full_at == DHANS_NUMBER and b.beyond.said is None


@pytest.mark.parametrize("workers", [1, 4])
def test_if_the_one_over_it_is_answered_the_job_carries_on_to_the_operators_number(bench, workers):
    b = bench(workers=workers)

    report = b.run.once()

    assert len(b.dhan.asked) == ALLOWED == b.store.requests(TUE)
    assert b.beyond.said.is_answer and "Request 17 of 29 December, at " in b.beyond.said.words
    assert b.beyond.said.words.endswith("was answered")
    assert b.beyond.said.words in b.run._troubles()["notes"]
    assert b.run.full_at == ALLOWED and "of 22" in report.stopped


@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize(
    "problem",
    [
        RateLimited("HTTP 429, DH-904"),
        BlockWarning("HTTP 429, 805"),
        ServerTrouble("HTTP 502, no code"),
        TokenRefused("HTTP 401, 808"),
    ],
)
def test_if_it_is_not_answered_nothing_more_is_asked_that_day(bench, tmp_path, problem, workers):
    b = bench(answer=_raises(problem), workers=workers)

    report = b.run.once()

    assert len(b.dhan.asked) == DHANS_NUMBER + 1
    assert not b.beyond.said.is_answer and FIRST in report.stopped
    assert "Nothing more is asked today" in report.stopped and report.resume_at == MIDNIGHT
    # A higher number does not let it go on: that is not what it waits for.
    assert b.run.full_at is None

    # Nor does a restart, some hours later.
    _restart(b, tmp_path, workers)
    b.clock.now = at(TUE, "21:30")
    assert "Nothing more is asked today" in b.run.once().stopped
    assert len(b.dhan.asked) == DHANS_NUMBER + 1


@pytest.mark.parametrize("fails", [True, False])
def test_the_other_workers_wait_while_the_one_request_is_on_its_way(bench, fails):
    b, sent_meanwhile = bench(workers=4), []

    def slowly(ask, token):
        if len(b.dhan.asked) == DHANS_NUMBER + 1:
            time.sleep(0.15)
            sent_meanwhile.append(len(b.dhan.asked) - DHANS_NUMBER - 1)
            if fails:
                raise RateLimited("HTTP 429, DH-904")

    b.dhan.before = slowly
    b.run.once()

    assert sent_meanwhile[0] == 0
    assert len(b.dhan.asked) == (DHANS_NUMBER + 1 if fails else ALLOWED)


def test_a_contract_without_data_is_an_answer(bench):
    b = bench(answer=lambda: Reply('{"errorCode": "DH-907"}', "DH-907"))

    b.run.once()

    assert b.beyond.said.is_answer and len(b.dhan.asked) == ALLOWED


def test_a_refusal_after_it_carried_on_ends_the_day_as_well(bench):
    b = bench()
    b.dhan.before = lambda ask, token: (
        _raises(RateLimited("HTTP 429, DH-904"))() if len(b.dhan.asked) == 20 else None
    )

    report = b.run.once()

    assert len(b.dhan.asked) == 20
    assert "Request 20 of 29 December" in report.stopped and "DH-904" in report.stopped


class Killed(BaseException):
    """As when the system ends the process."""


def test_after_a_crash_with_the_one_request_on_its_way_no_second_one_is_sent(bench, tmp_path):
    b = bench(answer=_raises(Killed()))
    with pytest.raises(Killed):
        b.run.once()
    assert len(b.dhan.asked) == DHANS_NUMBER + 1

    _restart(b, tmp_path)
    # What was on its way when it crashed is not in the store's count.
    b.run._pace._asked = DHANS_NUMBER - 3

    assert "failed: Killed. Nothing more is asked" in b.run.once().stopped
    assert len(b.dhan.asked) == DHANS_NUMBER + 1


def test_a_fault_of_our_own_ends_the_day_too_with_the_others_waiting(bench):
    b = bench(workers=4)

    def breaks(ask, token):
        if len(b.dhan.asked) == DHANS_NUMBER + 1:
            time.sleep(0.15)
            raise RecursionError

    b.dhan.before = breaks
    with pytest.raises(RecursionError):
        b.run.once()

    assert len(b.dhan.asked) == DHANS_NUMBER + 1
    assert "failed: RecursionError" in b.beyond.said.words


def test_after_an_error_nothing_goes_out_though_the_count_is_lower_again(bench, tmp_path):
    b = bench(answer=_raises(RateLimited("HTTP 429, DH-904")))
    b.run.once()

    _restart(b, tmp_path)
    b.run._pace._asked = 2
    b.run.once()

    assert len(b.dhan.asked) == DHANS_NUMBER + 1


def test_if_the_computer_goes_down_meanwhile_the_disk_says_that_it_has_no_answer(tmp_path):
    path = tmp_path / "over.json"
    Beyond(path, lambda: EVENING).sending(TUE, 100_001)

    said = Beyond(path, lambda: EVENING).said

    assert not said.is_answer
    assert said.words == "Request 100,001 of 29 December, at 16:00:00, was sent and has no answer"


def test_it_is_not_sent_if_that_cannot_be_written_down(bench, monkeypatch):
    b = bench()

    def full(*_):
        raise OSError("no space left")

    monkeypatch.setattr("app.candles_dhan.beyond.write_json", full)

    assert "could not be written down first" in b.run.once().stopped
    assert len(b.dhan.asked) == DHANS_NUMBER


def test_a_late_refusal_of_an_earlier_request_is_not_taken_for_its_answer(bench):
    """Request 8 is refused while 9 is on its way: 8 is within Dhan's number."""
    b = bench()
    asker, order = b.run._asker, []
    b.dhan.before = lambda ask, token: (
        _raises(RateLimited("HTTP 429, DH-904"))() if len(b.dhan.asked) == DHANS_NUMBER else None
    )
    too_fast = asker._too_fast
    asker._too_fast = lambda exc: (order.append(len(b.dhan.asked)), too_fast(exc))

    b.run.once()

    assert order == [DHANS_NUMBER]
    assert b.beyond.said.is_answer and len(b.dhan.asked) == ALLOWED


def test_what_was_sent_before_midnight_says_nothing_of_the_new_day(bench):
    b, noted = bench(), []
    note = b.beyond._note
    b.beyond._note = lambda said: noted.append(said.words) or note(said)

    def answered_after_midnight(ask, token):
        if len(b.dhan.asked) == DHANS_NUMBER + 1:
            b.clock.now = MIDNIGHT + 5

    b.clock.now = MIDNIGHT - 60
    b.dhan.before = answered_after_midnight
    b.run.once()

    # The new day counts from the start, and has a first one of its own.
    assert [words[: words.index(",")] for words in noted] == [
        "Request 17 of 29 December",
        "Request 17 of 30 December",
    ]


def test_the_next_day_begins_anew(bench):
    b = bench(answer=_raises(RateLimited("HTTP 429, DH-904")))
    b.run.once()

    b.clock.now = MIDNIGHT + 60

    assert b.beyond.said is None
    assert "Nothing more" not in (b.run.once().stopped or "")
    assert len(b.dhan.asked) > DHANS_NUMBER + 1


def test_below_dhans_number_a_refusal_is_waited_out_as_ever(bench):
    b = bench()
    refusals = iter([RateLimited("HTTP 429, DH-904")])
    b.dhan.before = lambda ask, token: _raises(next(refusals))() if len(b.dhan.asked) == 3 else None

    b.run.once()

    assert len(b.dhan.asked) == ALLOWED and b.beyond.said.is_answer


@pytest.mark.parametrize("text", ["", "[]", '{"day": "x"}', '{"day": "2026-12-29"}'])
def test_a_note_that_makes_no_sense_counts_as_none(tmp_path, text):
    path = tmp_path / "over.json"
    path.write_text(text)

    assert Beyond(path, lambda: EVENING).said is None


def test_the_number_is_followed_while_the_job_asks(bench):
    b = bench(per_day=DHANS_NUMBER)
    allowed = iter([6] * 4 + [3] * 99)
    b.run._pace._per_day = lambda: next(allowed)

    report = b.run.once()

    assert len(b.dhan.asked) == 4 and "of 3" in report.stopped
