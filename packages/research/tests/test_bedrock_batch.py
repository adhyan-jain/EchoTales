"""Batch submit/collect and cached converse with fakes; no AWS, no money."""

from __future__ import annotations

import json

import pytest
from echotales.research.backends import bedrock_batch as bb
from echotales.research.backends import ledger, pricing
from echotales.research.backends.pricing import PriceRow

M = "global.test-model"


class FakeS3:
    def __init__(self) -> None:
        self.objs: dict[str, bytes] = {}

    def put_object(self, Bucket, Key, Body):  # type: ignore[no-untyped-def]
        self.objs[Key] = Body

    def delete_object(self, Bucket, Key):  # type: ignore[no-untyped-def]
        self.objs.pop(Key, None)

    def list_objects_v2(self, Bucket, Prefix):  # type: ignore[no-untyped-def]
        return {"Contents": [{"Key": k} for k in self.objs if k.startswith(Prefix)]}

    def get_object(self, Bucket, Key):  # type: ignore[no-untyped-def]
        import io
        return {"Body": io.BytesIO(self.objs[Key])}


class FakeBedrock:
    def __init__(self, fail=False) -> None:  # type: ignore[no-untyped-def]
        self.fail, self.created = fail, []

    def create_model_invocation_job(self, **kw):  # type: ignore[no-untyped-def]
        if self.fail:
            raise RuntimeError("validation")
        self.created.append(kw)
        return {"jobArn": "arn:job/1"}

    def get_model_invocation_job(self, jobIdentifier):  # type: ignore[no-untyped-def]
        return {"status": "Completed"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(ledger, "LEDGER_PATH", tmp_path / "l.jsonl")
    monkeypatch.setenv(ledger.PAID_ENV, "1")
    monkeypatch.setenv("ECHOTALES_BEDROCK_S3_BUCKET", "b")
    monkeypatch.setenv("ECHOTALES_BEDROCK_ROLE_ARN", "arn:role")
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({"allowed": ["chartom_qa"]}))
    monkeypatch.setattr("echotales.research.backends.bedrock.ALLOWLIST_PATH", allow)
    vp = tmp_path / "vp.json"
    pricing.write_rows([PriceRow(M, m, "r", i, o, "pricing_api", "s", "t") for m, i, o in
                        [("batch", 1.5, 7.5), ("on_demand", 3, 15), ("cache_write_5m", 3.75, 0), ("cache_read", 0.3, 0)]], vp)
    monkeypatch.setattr(pricing, "VERIFIED_PRICING_PATH", vp)
    vb = tmp_path / "vb.json"
    vb.write_text(json.dumps({"models": {M: {"min_records_per_job": 3}}}))
    monkeypatch.setattr(bb, "VERIFIED_BEDROCK_PATH", vb)


def _recs(n):  # type: ignore[no-untyped-def]
    return [bb.build_record(f"r{i}", system="s", messages=[{"role": "user", "content": "q" * 40}], max_tokens=16) for i in range(n)]


def test_record_shape_and_thinking() -> None:
    r = _recs(1)[0]["modelInput"]
    assert r["anthropic_version"] == "bedrock-2023-05-31" and r["temperature"] == 0 and "thinking" not in r
    t = bb.build_record("x", system="", messages=[], max_tokens=6000, thinking_budget=4000)["modelInput"]
    assert t["thinking"] == {"type": "enabled", "budget_tokens": 4000} and "temperature" not in t
    with pytest.raises(ValueError):
        bb.build_record("x", system="", messages=[], max_tokens=100, thinking_budget=100)


def test_refuses_below_minimum_without_padding_or_reserving() -> None:
    s3, br = FakeS3(), FakeBedrock()
    with pytest.raises(ledger.FrontierRefused, match="minimum"):
        bb.submit_batch(_recs(2), model=M, job_id="j", experiment="E1", source_ids={"chartom_qa"}, bedrock=br, s3=s3)
    assert br.created == [] and s3.objs == {} and ledger.read_entries() == []


def test_unallowlisted_source_and_missing_paid_env(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ledger.FrontierRefused):
        bb.submit_batch(_recs(3), model=M, job_id="j", experiment="E1", source_ids={"ri"}, bedrock=FakeBedrock(), s3=FakeS3())
    monkeypatch.delenv(ledger.PAID_ENV)
    with pytest.raises(ledger.FrontierRefused, match=ledger.PAID_ENV):
        bb.submit_batch(_recs(3), model=M, job_id="j", experiment="E1", source_ids={"chartom_qa"}, bedrock=FakeBedrock(), s3=FakeS3())


def test_submit_collect_settles_and_cleans() -> None:
    s3, br = FakeS3(), FakeBedrock()
    job = bb.submit_batch(_recs(3), model=M, job_id="j1", experiment="E1", source_ids={"chartom_qa"}, bedrock=br, s3=s3)
    assert ledger.summary()["reserved"] > 0 and br.created[0]["modelId"] == M
    out = "".join(json.dumps({"recordId": f"r{i}", "modelOutput": {"content": [{"type": "text", "text": "A"}],
                                                                  "usage": {"input_tokens": 100, "output_tokens": 2}}}) + "\n"
                  for i in range(3))
    s3.objs["arch_factorial/j1/out/input.jsonl.out"] = out.encode()
    assert bb.poll(br, job["job_arn"])["status"] == "Completed"
    rows = bb.collect_batch(job, s3=s3, out_path=ledger.LEDGER_PATH.parent / "o.jsonl")
    assert [r["text"] for r in rows] == ["A"] * 3 and s3.objs == {}
    s = ledger.summary()
    assert s["reserved"] == 0 and s["settled"] == pytest.approx((300 * 1.5 + 6 * 7.5) / 1e6 * 1.18 + 0.05, abs=1e-5)


def test_failed_create_releases_and_deletes_input() -> None:
    s3 = FakeS3()
    with pytest.raises(RuntimeError):
        bb.submit_batch(_recs(3), model=M, job_id="j2", experiment="E1", source_ids={"chartom_qa"}, bedrock=FakeBedrock(True), s3=s3)
    assert s3.objs == {} and ledger.summary()["reserved"] == 0


def test_cache_decision_and_cached_converse() -> None:
    assert not bb.cache_beats_batch(2000, 2, 3.0, 1.5) and bb.cache_beats_batch(2000, 3, 3.0, 1.5)
    assert not bb.cache_beats_batch(500, 10, 3.0, 1.5)

    class C:
        def converse(self, **kw):  # type: ignore[no-untyped-def]
            assert {"cachePoint": {"type": "default"}} in kw["messages"][0]["content"]
            return {"output": {"message": {"content": [{"text": "ok"}]}},
                    "usage": {"inputTokens": 50, "outputTokens": 5, "cacheReadInputTokens": 2000, "cacheWriteInputTokens": 0}}

    r = bb.converse_cached(model=M, source_id="chartom_qa", job_id="c1", experiment="LC", prefix="p" * 8000, question="q",
                           max_tokens=16, client=C())
    assert r["cache_read"] == 2000 and ledger.summary()["settled"] > 0


def test_unverified_minimum_blocks_submission(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    vb = tmp_path / "vb2.json"
    vb.write_text(json.dumps({"min_records_per_job": {"value": None, "status": "UNVERIFIED"}}))
    monkeypatch.setattr(bb, "VERIFIED_BEDROCK_PATH", vb)
    with pytest.raises(ledger.FrontierRefused, match="UNVERIFIED"):
        bb.submit_batch(_recs(500), model=M, job_id="j", experiment="E1", source_ids={"chartom_qa"}, bedrock=FakeBedrock(), s3=FakeS3())
