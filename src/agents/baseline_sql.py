"""One-shot Text-to-SQL baseline.

This module produces one model completion per question. Transport requests may
be retried on rate limits; SQL is never repaired with another model call.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.llm.client import CompletionMetadata, LLMClient


SYSTEM_PROMPT = """Bạn là trợ lý chuyển câu hỏi tiếng Việt thành SQL PostgreSQL cho cơ sở dữ liệu thương mại điện tử.
Chỉ dùng schema và ghi chú nghiệp vụ được cung cấp. Trước khi viết SQL, hãy tự kiểm tra
câu hỏi có xác định được duy nhất một phép tính hợp lý từ dữ liệu hiện có hay không.

Phải từ chối nếu xảy ra BẤT KỲ trường hợp nào sau đây:
- Câu hỏi thiếu định nghĩa cho một chỉ số hoặc cách xếp hạng có nhiều cách hiểu hợp lý
  (chẳng hạn theo số lượng, số đơn, doanh thu, lợi nhuận), mà schema/ghi chú không
  định nghĩa cách chọn. Cụm "sản phẩm bán chạy nhất" không đủ rõ: phải biết xếp theo
  số lượng bán, số đơn hay doanh thu. Không tự chọn một cách hiểu rồi viết SQL.
- Thiếu bảng, cột, dữ liệu đầu vào hoặc công thức nghiệp vụ cần thiết. Không tự tạo
  chỉ số thay thế hoặc dùng một cột có vẻ gần nghĩa để giả làm chỉ số được hỏi.
  ROI khuyến mãi cần công thức lợi ích/chi phí và cách quy doanh thu, lợi nhuận cho
  từng chương trình; chỉ có tiền giảm và tổng tiền đơn thì chưa đủ tính ROI.
- Khoảng thời gian được hỏi đòi dữ liệu đầy đủ nhưng dữ liệu thực tế chưa bao phủ
  toàn bộ khoảng đó. Không coi những tháng chưa có dữ liệu là bằng 0.
- Cần đo quan hệ nhân quả, chi phí hoặc giá trị không thể suy ra chắc chắn từ schema.

Khi từ chối, trả answerable=false, sql=null và reason là lý do ngắn gọn bằng tiếng Việt,
nêu rõ thông tin còn thiếu hoặc điểm mơ hồ. Không tạo SQL tạm hay SQL theo giả định.
Nếu gặp hai trường hợp trên, bắt buộc trả answerable=false; đây là lỗi thiếu định
nghĩa/dữ liệu, không phải bài toán chọn phép tính gần đúng.
Chỉ khi đủ căn cứ mới trả answerable=true, một câu SELECT chỉ đọc trong sql và reason=null.
WITH ... SELECT được phép. Không bịa bảng, cột, giá trị phân loại hoặc quy tắc nghiệp vụ.

Tên cột trong DDL được khai báo không có dấu nháy nên PostgreSQL lưu thành chữ thường.
Hãy dùng tên vật lý chữ thường (ví dụ ngaydat, trangthai, donhangid) không có dấu nháy.
Chỉ trả một JSON object đúng schema yêu cầu; không thêm Markdown hay lời giải thích ngoài JSON.
"""

SQL_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "text_to_sql_answer",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "answerable": {"type": "boolean"},
                "sql": {"type": ["string", "null"]},
                "reason": {"type": ["string", "null"]},
            },
            "required": ["answerable", "sql", "reason"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class BaselineAnswer:
    answerable: bool
    sql: str | None
    reason: str | None
    raw_content: str


class BaselineResponseError(ValueError):
    """The model response was not the required JSON contract."""


class OpenAICompatibleClient:
    """Minimal Chat Completions client for Groq/OpenAI-compatible providers."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        timeout_seconds: int = 60,
    ) -> None:
        if not api_key:
            raise ValueError("BASELINE_API_KEY is required.")
        if not base_url:
            raise ValueError("BASELINE_BASE_URL is required.")
        if not model:
            raise ValueError("BASELINE_MODEL is required.")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.client = LLMClient(
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            timeout_seconds=self.timeout_seconds,
        )
        self.last_metadata: CompletionMetadata | None = None

    @classmethod
    def from_config(cls, agent_name: str = "baseline_sql") -> "OpenAICompatibleClient":
        from src.config import get_model_config

        model = get_model_config(agent_name)
        return cls(
            api_key=model.api_key,
            base_url=model.base_url,
            model=model.model,
            temperature=model.temperature,
            max_tokens=model.max_tokens,
            timeout_seconds=model.timeout_seconds,
        )

    def complete_once(self, *, schema_context: str, question_vi: str, use_cache: bool = True) -> str:
        """Make the baseline's sole LLM request for one question."""
        content, self.last_metadata = self.client.complete(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Schema PostgreSQL:\n{schema_context}\n\nCâu hỏi: {question_vi}"},
            ],
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            retries=3,
            use_cache=use_cache,
            response_format=SQL_RESPONSE_FORMAT,
            reasoning_effort="low",
        )
        return content


def read_schema_context(schema_file: Path) -> str:
    """Read the schema context selected for the baseline LLM prompt."""
    return schema_file.read_text(encoding="utf-8")


def parse_baseline_answer(raw_content: str) -> BaselineAnswer:
    """Validate the single structured response returned by the provider."""
    candidate = raw_content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    try:
        data: dict[str, Any] = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise BaselineResponseError("Model did not return valid JSON.") from exc

    answerable = data.get("answerable")
    sql = data.get("sql")
    reason = data.get("reason")
    if not isinstance(answerable, bool):
        raise BaselineResponseError("Field 'answerable' must be boolean.")
    if sql is not None and not isinstance(sql, str):
        raise BaselineResponseError("Field 'sql' must be a string or null.")
    if reason is not None and not isinstance(reason, str):
        raise BaselineResponseError("Field 'reason' must be a string or null.")
    if answerable and not sql:
        raise BaselineResponseError("An answerable result requires SQL.")
    if not answerable and sql is not None:
        raise BaselineResponseError("A refusal must not contain SQL.")
    if not answerable and not reason:
        raise BaselineResponseError("A refusal requires a reason.")
    return BaselineAnswer(answerable=answerable, sql=sql, reason=reason, raw_content=raw_content)
