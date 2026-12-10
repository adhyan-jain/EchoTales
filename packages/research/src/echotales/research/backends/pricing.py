"""Verified Bedrock prices, parsed from the AWS Pricing API (service code AmazonBedrock).

The budget guard is only as honest as its price table. The old placeholder table in bedrock.py is a guess; this module
holds prices that came from `pricing:GetProducts` (free control-plane call) and records the SKU and fetch time, so an
overspend can be traced to a price that was wrong rather than guessed. Anything not `pricing_api` is refused unless the
owner opts in with ECHOTALES_PRICE_MANUAL_OK=1, and the manual entry is then recorded in the file like any other.

Nothing here calls AWS at import time or in tests; `fetch_products` takes an injected pricing client.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[6]
VERIFIED_PRICING_PATH = ROOT / "data" / "eval" / "arch_factorial" / "verified_pricing.json"

MODES = ("on_demand", "on_demand_long", "batch", "cache_write", "cache_write_5m", "cache_write_1h", "cache_read", "flex")
#: pricing_api is pricing:GetProducts; aws_price_list_bulk_api is the public offer-file download of the same price list
#: (used because GetProducts was denied for the study's IAM user). Both are AWS-published; anything else is manual.
VERIFIED_SOURCES = ("pricing_api", "aws_price_list_bulk_api")
MANUAL_ENV = "ECHOTALES_PRICE_MANUAL_OK"


class PriceUnverified(RuntimeError):
    """A price is missing or not from the Pricing API."""


@dataclass(slots=True)
class PriceRow:
    model_id: str
    mode: str
    region: str
    usd_per_mtok_in: float
    usd_per_mtok_out: float
    source: str  # pricing_api | aws_price_list_bulk_api | manual
    sku: str
    fetched_at: str
    offer_url: str = ""


def _mode_of(usagetype: str, description: str) -> str:
    # Order matters: "cache-read-input-tokens-batch" style names would otherwise be classed as batch.
    s = f"{usagetype} {description}".lower()
    if "cache" in s and "write" in s:
        return "cache_write"
    if "cache" in s and "read" in s:
        return "cache_read"
    if "batch" in s:
        return "batch"
    if "flex" in s:
        return "flex"
    return "on_demand"


def _direction(attrs: dict[str, Any], usagetype: str, description: str) -> str | None:
    s = f"{attrs.get('inferenceType', '')} {usagetype} {description}".lower()
    if "input" in s:
        return "in"
    if "output" in s:
        return "out"
    return None


def _per_mtok(price_usd: float, unit: str) -> float:
    # The API quotes per 1K tokens for most Bedrock text models, per 1M for a few; converting wrongly would shift the
    # whole budget by 1000x, so an unknown unit is an error rather than a guess.
    u = unit.lower().replace(" ", "")
    if u in ("1ktokens", "1k", "1000tokens", "ktokens"):
        return price_usd * 1000.0
    if u in ("1mtokens", "1m", "mtokens", "1000000tokens"):
        return price_usd
    raise PriceUnverified(f"unrecognised price unit {unit!r}")


def parse_products(price_list: list[str | dict[str, Any]], *, fetched_at: str | None = None) -> list[PriceRow]:
    """Turn `get_products` PriceList entries into rows, pairing each (model, region, mode)'s input and output SKUs."""
    stamp = fetched_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    half: dict[tuple[str, str, str], dict[str, tuple[float, str]]] = {}
    for item in price_list:
        d = json.loads(item) if isinstance(item, str) else item
        attrs = d.get("product", {}).get("attributes", {})
        sku = d.get("product", {}).get("sku", "")
        usagetype = attrs.get("usagetype", "")
        model = attrs.get("model") or attrs.get("modelId") or ""
        region = attrs.get("regionCode") or attrs.get("location") or ""
        for term in d.get("terms", {}).get("OnDemand", {}).values():
            for dim in term.get("priceDimensions", {}).values():
                desc = dim.get("description", "")
                direction = _direction(attrs, usagetype, desc)
                if direction is None or not model:
                    continue
                usd = float(dim.get("pricePerUnit", {}).get("USD", "0"))
                key = (model, region, _mode_of(usagetype, desc))
                half.setdefault(key, {})[direction] = (_per_mtok(usd, dim.get("unit", "")), sku)
    rows = []
    for (model, region, mode), sides in sorted(half.items()):
        # Cache-read/write have an input side only; keep them with out=0 instead of dropping a priced mode.
        if "in" not in sides:
            continue
        pin, sku = sides["in"]
        pout = sides.get("out", (0.0, ""))[0]
        rows.append(PriceRow(model, mode, region, round(pin, 6), round(pout, 6), "pricing_api", sku, stamp))
    return rows


def fetch_products(pricing_client: Any, *, filters: list[dict[str, str]] | None = None) -> list[str]:
    """Paginate `get_products` for AmazonBedrock. `pricing_client` is boto3.client('pricing', region_name='us-east-1')."""
    out: list[str] = []
    token: str | None = None
    while True:
        kw: dict[str, Any] = {"ServiceCode": "AmazonBedrock", "FormatVersion": "aws_v1", "MaxResults": 100}
        if filters:
            kw["Filters"] = filters
        if token:
            kw["NextToken"] = token
        resp = pricing_client.get_products(**kw)
        out.extend(resp.get("PriceList", []))
        token = resp.get("NextToken")
        if not token:
            return out


def write_rows(rows: list[PriceRow], path: Path | None = None) -> Path:
    p = path or VERIFIED_PRICING_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"prices": [asdict(r) for r in rows]}, indent=1))
    return p


def load_rows(path: Path | None = None) -> list[PriceRow]:
    p = path or VERIFIED_PRICING_PATH
    if not p.exists():
        return []
    d = json.loads(p.read_text())
    out = []
    for r in d.get("prices", d.get("rows", [])):
        r = {k: r[k] for k in PriceRow.__dataclass_fields__ if k in r}
        r["usd_per_mtok_out"] = r.get("usd_per_mtok_out") or 0.0  # cache modes price input only; the file stores null
        out.append(PriceRow(**r))
    return out


def require_verified(model: str, mode: str, *, region: str | None = None, path: Path | None = None) -> PriceRow:
    """Return the price row or raise. A manual row passes only with ECHOTALES_PRICE_MANUAL_OK=1."""
    if mode not in MODES:
        raise PriceUnverified(f"unknown pricing mode {mode!r}")
    for r in load_rows(path):
        if r.model_id == model and (r.mode == mode or (mode == "cache_write" and r.mode == "cache_write_5m")) and (region is None or r.region == region):
            if r.source not in VERIFIED_SOURCES and os.environ.get(MANUAL_ENV) != "1":
                raise PriceUnverified(f"price for {model}/{mode} is {r.source!r}, not an AWS-published source; set {MANUAL_ENV}=1 to accept")
            return r
    raise PriceUnverified(f"no verified price for {model}/{mode}")


def record_manual(row: PriceRow, path: Path | None = None) -> None:
    """Persist a hand-entered price (source must be 'manual') so the choice is visible in the repo, not only in env."""
    if row.source != "manual":
        raise ValueError("record_manual only stores source='manual' rows")
    rows = [r for r in load_rows(path) if not (r.model_id == row.model_id and r.mode == row.mode and r.region == row.region)]
    write_rows([*rows, row], path)
