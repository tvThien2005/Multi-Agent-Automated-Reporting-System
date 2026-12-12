"""Render only development cases into a readable review document."""

import hashlib
import json
from pathlib import Path


def main():
    source = Path(__file__).resolve().parent / "questions.jsonl"
    questions = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
    dev_questions = [q for q in questions if q["split"] == "dev"]
    approved = sum(q.get("review_status") == "approved" for q in dev_questions)
    parts = [
        "# Duyệt 70 câu dev — benchmark v5 (98 câu)\n",
        "Nguồn chuẩn: `questions.jsonl`. Không chứa held-out.\n",
        f"Trạng thái duyệt: {approved}/{len(dev_questions)} câu dev được đánh dấu `approved`.\n",
        "SHA256 nguồn: `" + hashlib.sha256(source.read_bytes()).hexdigest() + "`\n",
        "Thứ tự cột/alias không bị chấm; thứ tự dòng theo yêu cầu. "
        "Câu hỏi dùng chung định nghĩa trong `configs/business_notes.md`.\n",
    ]
    for q in questions:
        if q["split"] != "dev":
            continue
        parts.extend(
            [
                f"## {q['id']} — {q['difficulty']}\n",
                q["question_vi"] + "\n",
                "Nhãn: " + ", ".join(q["tags"]) + ".\n",
            ]
        )
        if q["answerable"]:
            parts.append(f"```sql\n{q['gold_sql']}\n```\n")
        else:
            parts.append("Lý do: " + q["expected_refusal_reason"] + "\n")
    source.with_name("review_dev.md").write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    main()
