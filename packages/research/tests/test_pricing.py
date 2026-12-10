"""Pricing parser against a saved-shape fixture; no AWS."""

from __future__ import annotations

import json

import pytest
from echotales.research.backends import pricing as p


def _product(sku, model, usagetype, inference, usd, unit="1K tokens", desc=""):  # type: ignore[no-untyped-def]
    return json.dumps({
        "product": {"sku": sku, "attributes": {"model": model, "usagetype": usagetype, "inferenceType": inference,
                                               "regionCode": "us-east-1"}},
        "terms": {"OnDemand": {"t": {"priceDimensions": {"d": {"unit": unit, "description": desc, "pricePerUnit": {"USD": usd}}}}}},
    })


FIX = [
    _product("A", "Claude Sonnet 4.6", "USE1-Claude4.6Sonnet-input-tokens", "Input tokens", "0.003"),
    _product("B", "Claude Sonnet 4.6", "USE1-Claude4.6Sonnet-output-tokens", "Output tokens", "0.015"),
    _product("C", "Claude Sonnet 4.6", "USE1-Claude4.6Sonnet-input-tokens-batch", "Input tokens", "0.0015"),
    _product("D", "Claude Sonnet 4.6", "USE1-Claude4.6Sonnet-output-tokens-batch", "Output tokens", "0.0075"),
    _product("E", "Claude Sonnet 4.6", "USE1-Claude4.6Sonnet-cache-read-input-token-count", "Input tokens", "0.0003"),
]


def test_parse_pairs_in_out_and_modes() -> None:
    rows = {r.mode: r for r in p.parse_products(FIX, fetched_at="t")}
    assert rows["on_demand"].usd_per_mtok_in == pytest.approx(3.0) and rows["on_demand"].usd_per_mtok_out == pytest.approx(15.0)
    assert rows["batch"].usd_per_mtok_in == pytest.approx(1.5) and rows["batch"].usd_per_mtok_out == pytest.approx(7.5)
    assert rows["cache_read"].usd_per_mtok_in == pytest.approx(0.3) and rows["cache_read"].usd_per_mtok_out == 0
    assert rows["batch"].sku == "C" and rows["batch"].source == "pricing_api"


def test_unknown_unit_is_an_error() -> None:
    with pytest.raises(p.PriceUnverified):
        p.parse_products([_product("X", "m", "u-input", "Input tokens", "1", unit="Hrs")])


def test_require_verified(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "v.json"
    p.write_rows(p.parse_products(FIX, fetched_at="t"), path)
    assert p.require_verified("Claude Sonnet 4.6", "batch", path=path).usd_per_mtok_in == pytest.approx(1.5)
    with pytest.raises(p.PriceUnverified):
        p.require_verified("Claude Sonnet 4.6", "flex", path=path)
    with pytest.raises(p.PriceUnverified):
        p.require_verified("nope", "batch", path=path)


def test_manual_needs_env(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "v.json"
    p.record_manual(p.PriceRow("m", "batch", "r", 1.0, 5.0, "manual", "", "t"), path)
    monkeypatch.delenv(p.MANUAL_ENV, raising=False)
    with pytest.raises(p.PriceUnverified):
        p.require_verified("m", "batch", path=path)
    monkeypatch.setenv(p.MANUAL_ENV, "1")
    assert p.require_verified("m", "batch", path=path).source == "manual"


def test_fetch_paginates() -> None:
    class C:
        n = 0

        def get_products(self, **kw):  # type: ignore[no-untyped-def]
            self.n += 1
            assert kw["ServiceCode"] == "AmazonBedrock"
            return {"PriceList": [FIX[self.n - 1]], **({"NextToken": "x"} if self.n < 2 else {})}

    assert len(p.fetch_products(C())) == 2


def test_loads_bulk_api_file_shape(tmp_path) -> None:  # type: ignore[no-untyped-def]
    f = tmp_path / "v.json"
    f.write_text(json.dumps({"note": "x", "prices": [
        {"model_id": "m", "mode": "cache_write_5m", "region": "r", "usd_per_mtok_in": 3.75, "usd_per_mtok_out": None,
         "source": "aws_price_list_bulk_api", "sku": "s", "offer_url": "u", "fetched_at": "t"}]}))
    assert p.require_verified("m", "cache_write", path=f).usd_per_mtok_in == 3.75
