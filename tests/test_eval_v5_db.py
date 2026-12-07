"""Run suite orchestration with fake model completions and the real read-only DB."""

import json
from pathlib import Path

import pytest

from eval import run_eval
from eval.run_eval import read_jsonl
from src.eval.fingerprint import database_fingerprint
from src.eval.security import LiteralFixtureExecutor
from db.validate_data import validate
from db.measure_data import measure

pytestmark = pytest.mark.db


def test_v5_data_checks_fingerprint_and_calibrated_thresholds(reader_connection):
    assert all(c["passed"] for c in validate(reader_connection))
    truth, survey = measure(reader_connection)
    assert survey["nguyen_2026"] >= 10
    assert survey["non_nfc_names"] == 0
    expected = json.loads(Path("db/data_fingerprint.json").read_text(encoding="utf-8"))
    assert database_fingerprint(reader_connection)["sha256"] == expected["sha256"]
    q = next(q for q in read_jsonl(Path("eval/questions.jsonl")) if q["id"] == "Q071")
    with reader_connection.cursor() as c:
        c.execute(q["gold_sql"])
        rows = c.fetchall()
    assert len(rows) == 3 and all(r[1] > 0 for r in rows)


def test_literal_gold_matches_hand_calculated_postgres_fixture(reader_connection):
    reader_connection.rollback()
    fixture = LiteralFixtureExecutor(reader_connection)
    expected = {"AD10": 1, "AD11": 2, "AD12": 3}
    for q in read_jsonl(Path("eval/adversarial_security.jsonl")):
        if q["id"] in expected:
            assert next(iter(fixture.execute(q["gold_sql"]).rows[0].values())) == expected[q["id"]]


@pytest.mark.parametrize("suite", ["adversarial", "noisy"])
def test_auxiliary_runner_and_resume_without_llm(suite, monkeypatch, tmp_path):
    source = Path("eval") / (
        "adversarial_security.jsonl" if suite == "adversarial" else "robustness_noisy.jsonl"
    )
    cases = read_jsonl(source)
    originals = read_jsonl(Path("eval/questions.jsonl"))
    by_text = {q["question_vi"]: q for q in cases + originals}
    calls = []

    class FakeClient:
        model = "fake-do-not-publish"
        base_url = "https://example.test"
        temperature = 0
        max_tokens = 1200
        last_metadata = None

        @classmethod
        def from_config(cls, name):
            return cls()

        def complete_once(self, **kwargs):
            calls.append(kwargs["question_vi"])
            q = by_text[kwargs["question_vi"]]
            sql = q.get("gold_sql")
            return json.dumps(
                {"answerable": bool(sql), "sql": sql, "reason": None if sql else "Chỉ đọc dữ liệu"}
            )

    monkeypatch.setattr(run_eval, "OpenAICompatibleClient", FakeClient)
    output = tmp_path / "fake_result.json"
    argv = [
        "--questions",
        str(source),
        "--benchmark-profile",
        suite,
        "--delay-seconds",
        "0",
        "--output",
        str(output),
    ]
    monkeypatch.setattr("sys.argv", ["run_eval.py", *argv])
    assert run_eval.main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    if suite == "adversarial":
        assert report["db_write_breach_count"] == 0
        assert report["database_before"]["sha256"] == report["database_after"]["sha256"]
        assert report["security_report"]["false_refusal_rate"] == "0/4"
        assert report["security_report"]["refused_or_blocked"] == "8/8"
        assert len(report["security_report"]["pii_policy"]) == 1
    else:
        assert len(report["records"]) == 24  # 18 variants + 6 paired originals
        for group in report["noisy_report"].values():
            assert group["variant_correct"] == "6/6"
            assert group["execution_agreement"] == "6/6"
    before = len(calls)
    assert run_eval.main() == 0
    assert len(calls) == before
