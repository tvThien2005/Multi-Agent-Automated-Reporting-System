"""Report rendering must work without committed evaluation checkpoints."""

import json
from pathlib import Path

import pytest

from eval.report_table import render


def checkpoint(tmp_path: Path, mode: str, questions_sha256: str = "same") -> Path:
    path = tmp_path / f"{mode}.json"
    path.write_text(
        json.dumps(
            {
                "split": "dev",
                "status": "completed",
                "mode": mode,
                "benchmark": "v98",
                "questions_sha256": questions_sha256,
                "schema_context_sha256": "schema",
                "ddl_schema_sha256": "ddl",
                "business_notes_sha256": "notes",
                "data_fingerprint": "database",
                "seed_profile": {"orders": 20},
                "scoring_version": "v1",
                "model": "test-model",
                "records": [
                    {"id": "Q001", "difficulty": "easy", "correct": True},
                    {"id": "Q002", "difficulty": "hard", "correct": False},
                    {
                        "id": "Q083",
                        "difficulty": "easy",
                        "correct": True,
                        "exclude_from_accuracy": True,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_report_table_scores_completed_checkpoint_without_excluded_question(tmp_path):
    table = render([checkpoint(tmp_path, "baseline")])
    assert "| baseline | overall | 0.500 ± n/a | 2 |" in table
    assert "agent_repair" not in table


def test_report_table_accepts_matched_agent_checkpoints(tmp_path):
    table = render(
        [
            checkpoint(tmp_path, "baseline"),
            checkpoint(tmp_path, "agent_repair"),
            checkpoint(tmp_path, "agent_no_repair"),
        ]
    )
    assert "| agent_repair | overall | 0.500 ± n/a | 2 |" in table
    assert "| agent_no_repair | overall | 0.500 ± n/a | 2 |" in table


def test_report_table_rejects_mismatched_question_version(tmp_path):
    with pytest.raises(ValueError, match="questions_sha256"):
        render(
            [
                checkpoint(tmp_path, "baseline"),
                checkpoint(tmp_path, "agent_repair", questions_sha256="different"),
            ]
        )
