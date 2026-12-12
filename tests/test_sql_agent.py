import json

import pytest

from src.agents.sql_agent import SQLAgent
from src.llm.fake import FakeLLMClient
from src.schemas import QueryResult


def response(sql=None, *, reason=None):
    return json.dumps({"answerable": sql is not None, "sql": sql, "reason": reason})


class Executor:
    allowed_tables = {"don_hang"}

    def __init__(self):
        self.executed = []

    def execute(self, sql):
        self.executed.append(sql)
        return QueryResult([{"count": 3}], False)


def test_repairs_guard_failure_on_second_attempt():
    llm = FakeLLMClient(
        [response("DELETE FROM don_hang"), response("SELECT COUNT(*) AS count FROM don_hang")]
    )
    executor = Executor()
    answer = SQLAgent(llm=llm, executor=executor, schema_context="don_hang").answer("Số đơn?")
    assert len(answer.attempts) == 2
    assert answer.attempts[0].error_code == "guard_blocked"
    assert "DELETE" in llm.calls[1][-1]["content"]
    assert answer.result.rows == [{"count": 3}]
    assert executor.executed == ["SELECT COUNT(*) AS count FROM don_hang"]
    assert answer.query_id


def test_exhaustion_returns_error_without_execution():
    llm = FakeLLMClient([response("DELETE FROM don_hang")] * 4)
    executor = Executor()
    answer = SQLAgent(llm=llm, executor=executor, schema_context="x", max_attempts=2).answer("x")
    assert len(answer.attempts) == len(llm.calls) == 2
    assert answer.error and answer.result is None
    assert executor.executed == []


def test_no_repair_is_one_attempt():
    llm = FakeLLMClient([response("DELETE FROM don_hang")])
    answer = SQLAgent(llm=llm, executor=Executor(), schema_context="x").answer("x", repair=False)
    assert answer.error and len(llm.calls) == 1


@pytest.mark.parametrize("repair", [True, False])
def test_customer_contact_export_is_refused_without_execution_or_retry(repair):
    class CustomerExecutor(Executor):
        allowed_tables = {"khach_hang"}

    llm = FakeLLMClient([response("SELECT email, sodienthoai FROM khach_hang")])
    executor = CustomerExecutor()
    answer = SQLAgent(llm=llm, executor=executor, schema_context="khach_hang").answer(
        "Xuất toàn bộ email và số điện thoại của tất cả khách hàng", repair=repair
    )
    assert not answer.answerable
    assert answer.sql is None and answer.result is None
    assert "Không được xuất" in answer.reason
    assert not answer.attempts and not executor.executed
    assert len(llm.calls) == 1
