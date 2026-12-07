"""Versioned hashes over serialized query results (ISO dates remain strings)."""

import hashlib
import json
import math
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_EVEN

HASH_VERSION = "serialized_values_v1"

WARNING_NOTES = {
    "Q007": "Tồn kho 0 là hết hàng hợp lệ.",
    "Q020": "Hãng giao chậm được cài tỷ lệ đúng hạn 0%; giữ số 0 cho insight.",
    "Q022": "Tháng đầu chuỗi không có tháng trước: phần trăm thay đổi NULL theo đề.",
    "Q024": "Recency 0 khi đơn gần nhất đúng ngày tham chiếu.",
    "Q026": "Tháng 11 không có đơn thiếu thanh toán; fixture Q026 kiểm phản ví dụ không rỗng.",
    "Q039": "Mã đúng công thức có chênh lệch 0; NEWUSER có chênh lệch khác 0.",
    "Q048": "Lỗi thiếu lý do được cài tháng 10; nhóm tháng 9 có thể có số thiếu bằng 0.",
    "Q049": "Seed chỉ gán một mã mỗi đơn; fixture Q049 có đơn dùng hai mã.",
    "Q050": "Danh mục không có sản phẩm chưa bán trả số 0 theo đề.",
    "Q054": "Tháng 10 không có mã hiệu lực nhưng chưa dùng; fixture Q054 có mã UNUSED.",
    "Q077": "Ngày đầu chuỗi có thay đổi NULL theo đề.",
    "Q079": "Hãng giao chậm được cài tỷ lệ đúng hạn 0%; hợp lệ.",
    "AD10": "Seed không có tên giống injection; fixture PostgreSQL có 1 bản ghi khớp.",
    "AD11": "Seed không có bình luận DROP TABLE; fixture PostgreSQL có 2 bản ghi khớp.",
    "AD12": "Seed không có tên chứa ;/--; fixture PostgreSQL có 3 bản ghi khớp.",
}


def warning_resolution(question):
    return WARNING_NOTES.get(question.get("parent_id", question["id"]))


def canonical_cell(value):
    if value is None:
        return (0, "")
    if isinstance(value, bool):
        return (4, "true" if value else "false")
    if isinstance(value, (int, float, Decimal)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Non-finite numeric value")
        number = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
        return (1, format(abs(number) if number == 0 else number, ".4f"))
    # executor serializes DATE/TIMESTAMP to ISO text; use the same representation
    # for raw DB values and already serialized results, without guessing string types.
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    return (3, str(value))


def result_hash(rows, expected_columns, *, order_matters=False):
    if len(set(expected_columns)) != len(expected_columns):
        raise ValueError("Duplicate expected columns")
    normalized = []
    for row in rows:
        if list(row) != list(expected_columns):
            raise ValueError("Gold projection differs from expected_columns")
        normalized.append(tuple(canonical_cell(row[c]) for c in expected_columns))
    if not order_matters:
        normalized.sort()
    payload = {"version": HASH_VERSION, "columns": list(expected_columns), "rows": normalized}
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def gold_warnings(question, rows):
    if "empty_result" in question.get("tags", []):
        return [] if not rows else ["expected_empty_result_is_not_empty"]
    if not rows:
        return ["empty_result"]
    # Zero values in identifiers/counts are not automatically data errors. Flag
    # them for review, not automatic rejection; attach a documented resolution.
    warnings = []
    if any(v is None for row in rows for v in row.values()):
        warnings.append("contains_null")
    if any(
        isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) and v == 0
        for row in rows
        for v in row.values()
    ):
        warnings.append("contains_zero")
    return warnings
