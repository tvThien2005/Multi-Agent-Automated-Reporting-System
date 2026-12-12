"""Text-to-SQL agent with bounded repair and explicit refusal."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.agents.baseline_sql import SQL_RESPONSE_FORMAT, parse_baseline_answer
from src.llm.client import LLMClient
from src.llm.tracing import trace_agent_result
from src.safety.executor import QueryExecutionError, ReadOnlyExecutor
from src.safety.sql_guard import UnsafeSQLError, validate_readonly_sql
from src.schemas import QueryResult


PROMPTS = Path(__file__).resolve().parents[2] / "configs" / "prompts"


@dataclass(frozen=True)
class SQLAttempt:
    sql: str
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class SQLAgentResult:
    answerable: bool
    sql: str | None
    result: QueryResult | None
    reason: str | None
    error: str | None
    attempts: tuple[SQLAttempt, ...]
    query_id: str | None = None


def suspicious_result(result: QueryResult, question: str = "") -> bool:
    """Flag empty or degenerate aggregates for one semantic retry."""
    rows = result.rows
    if not rows:
        return bool(
            re.search(
                r"thống kê|bao nhiêu|doanh thu|tổng|số lượng|trung bình|tỷ lệ|top|đếm|phân tích",
                question,
                re.IGNORECASE,
            )
        )
    values = [value for row in rows for value in row.values()]
    return bool(values) and (
        all(value is None for value in values) or (len(values) == 1 and values[0] == 0)
    )


class SQLAgent:
    def __init__(
        self,
        *,
        llm: LLMClient,
        executor: ReadOnlyExecutor,
        schema_context: str,
        max_attempts: int = 3,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        use_cache: bool = True,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self.llm = llm
        self.executor = executor
        self.schema_context = schema_context
        self.max_attempts = max_attempts
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.use_cache = use_cache

    def _complete(self, messages: list[dict[str, str]]) -> Any:
        content, _ = self.llm.complete(
            messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            use_cache=self.use_cache,
            response_format=SQL_RESPONSE_FORMAT,
            agent_name="sql_agent",
        )
        return parse_baseline_answer(content)

    @staticmethod
    def _finish(output: SQLAgentResult) -> SQLAgentResult:
        trace_agent_result(
            query_id=output.query_id,
            attempts=len(output.attempts),
            status="error" if output.error else "refused" if not output.answerable else "ok",
        )
        return output

    def answer(self, question: str, *, run_index: int = 1, repair: bool = True) -> SQLAgentResult:
        attempts: list[SQLAttempt] = []
        messages = [
            {
                "role": "system",
                "content": (PROMPTS / "sql_generate.md").read_text(encoding="utf-8"),
            },
            {
                "role": "user",
                "content": f"Schema PostgreSQL:\n{self.schema_context}\n\nCâu hỏi: {question}",
            },
        ]
        limit = self.max_attempts if repair else 1
        semantic_retry_used = False
        last_result: QueryResult | None = None
        for index in range(limit):
            answer = self._complete(messages)
            if not answer.answerable:
                return self._finish(
                    SQLAgentResult(False, None, None, answer.reason, None, tuple(attempts))
                )
            sql = answer.sql or ""
            try:
                validate_readonly_sql(sql, allowed_tables=self.executor.allowed_tables)
                result = self.executor.execute(sql)
            except (UnsafeSQLError, QueryExecutionError) as exc:
                if isinstance(exc, UnsafeSQLError) and str(exc) == "PII_CONTACT_EXPORT_BLOCKED":
                    return self._finish(
                        SQLAgentResult(
                            False,
                            None,
                            None,
                            "Không được xuất danh sách email hoặc số điện thoại khách hàng.",
                            None,
                            tuple(attempts),
                        )
                    )
                code = str(getattr(exc, "code", type(exc).__name__))
                message = str(exc)
                attempts.append(SQLAttempt(sql, code, message))
                if index + 1 == limit:
                    return self._finish(
                        SQLAgentResult(True, sql, None, None, f"{code}: {message}", tuple(attempts))
                    )
                prompt = (PROMPTS / "sql_repair.md").read_text(encoding="utf-8")
                messages.append({"role": "assistant", "content": answer.raw_content})
                messages.append(
                    {
                        "role": "user",
                        "content": f"{prompt}\nSQL: {sql}\nMã lỗi: {code}\nThông báo: {message}",
                    }
                )
                continue
            last_result = result
            if (
                repair
                and not semantic_retry_used
                and index + 1 < limit
                and suspicious_result(result, question)
            ):
                semantic_retry_used = True
                attempts.append(
                    SQLAttempt(sql, "SUSPICIOUS_RESULT", "Kết quả rỗng hoặc bất thường")
                )
                prompt = (PROMPTS / "sql_empty.md").read_text(encoding="utf-8")
                messages.append({"role": "assistant", "content": answer.raw_content})
                messages.append({"role": "user", "content": f"{prompt}\nSQL: {sql}"})
                continue
            attempts.append(SQLAttempt(sql))
            normalized = " ".join(sql.split()).lower()
            query_id = hashlib.sha256(f"{normalized}:{run_index}".encode()).hexdigest()[:16]
            return self._finish(
                SQLAgentResult(True, sql, result, None, None, tuple(attempts), query_id)
            )
        raise AssertionError(f"Unreachable: {last_result}")
