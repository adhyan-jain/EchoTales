"""Ledger arithmetic and guards; filesystem only."""

from __future__ import annotations

import pytest
from echotales.research.backends import ledger as L


@pytest.fixture()
def path(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv(L.PAID_ENV, "1")
    monkeypatch.delenv(L.TAX_ENV, raising=False)
    monkeypatch.delenv(L.BUDGET_ENV, raising=False)
    return tmp_path / "ledger.jsonl"


def _res(path, job="j1", records=100, tin=1_000_000, mt=100, mode="batch"):  # type: ignore[no-untyped-def]
    return L.reserve(job, "E1", "m", mode, price_in=1.5, price_out=7.5, input_tokens=tin, max_tokens=mt, records=records,
                     path=path)


def test_reservation_formula(path) -> None:  # type: ignore[no-untyped-def]
    # pre-tax 1.5 + 100*100*7.5/1e6 = 1.575; x1.18 x1.10 + 0.05
    assert _res(path) == pytest.approx(1.575 * 1.18 * 1.10 + 0.05, rel=1e-6)


def test_paid_env_required(path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv(L.PAID_ENV)
    with pytest.raises(L.FrontierRefused, match=L.PAID_ENV):
        _res(path)
    assert not path.exists()


def test_budget_hard_cap_and_nothing_written_on_refusal(path) -> None:  # type: ignore[no-untyped-def]
    _res(path, "a", tin=5_000_000)  # ~ 9.6
    with pytest.raises(L.FrontierRefused, match="exceed"):
        _res(path, "b", tin=5_000_000)
    assert [e["job_id"] for e in L.read_entries(path)] == ["a"]


def test_settle_and_release_free_budget(path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv(L.TAX_ENV, "0")
    _res(path, "a", tin=5_000_000)
    g = L.settle("a", price_in=1.5, price_out=7.5, tokens_in=1_000_000, tokens_out=10_000, path=path)
    assert g == pytest.approx(1.575 + 0.05)
    s = L.summary(path)
    assert s["settled"] == pytest.approx(g) and s["reserved"] == 0 and s["remaining"] == pytest.approx(15 - g)
    _res(path, "b")
    L.release("b", path)
    assert L.summary(path)["reserved"] == 0
    with pytest.raises(L.FrontierRefused):
        L.release("b", path)


def test_duplicate_job_and_settle_without_reserve(path) -> None:  # type: ignore[no-untyped-def]
    _res(path, "a")
    with pytest.raises(L.FrontierRefused, match="already"):
        _res(path, "a")
    with pytest.raises(L.FrontierRefused):
        L.settle("zz", price_in=1, price_out=1, tokens_in=1, tokens_out=1, path=path)


def test_estimates_do_not_count(path) -> None:  # type: ignore[no-untyped-def]
    L.log_estimate("e", "E1", "m", "batch", 1, 1, 99.0, 99.0, path)
    assert L.summary(path)["remaining"] == 15.0
