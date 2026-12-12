from src.agents.sql_agent import SQLAgent
from src.llm.fake import FakeLLMClient
from src.schemas import QueryResult
from tests.test_sql_agent import Executor, response


def test_refusal_does_not_execute_sql():
    executor = Executor()
    answer = SQLAgent(
        llm=FakeLLMClient([response(reason="Không có cột lợi nhuận")]),
        executor=executor,
        schema_context="x",
    ).answer("Lợi nhuận?")
    assert not answer.answerable and answer.reason == "Không có cột lợi nhuận"
    assert not executor.executed and not answer.attempts


def test_empty_result_gets_one_semantic_retry():
    class EmptyExecutor(Executor):
        def execute(self, sql):
            self.executed.append(sql)
            return QueryResult([], False)

    llm = FakeLLMClient([response("SELECT * FROM don_hang WHERE 1=0")] * 3)
    answer = SQLAgent(llm=llm, executor=EmptyExecutor(), schema_context="x").answer("Thống kê")
    assert len(llm.calls) == 2
    assert "giá trị enum" in llm.calls[1][-1]["content"]
    assert answer.result.rows == []


def test_zero_and_null_are_suspicious():
    from src.agents.sql_agent import suspicious_result

    assert suspicious_result(QueryResult([{"total": 0}], False))
    assert suspicious_result(QueryResult([{"total": None}], False))
    assert not suspicious_result(QueryResult([{"total": 2}], False))
    assert not suspicious_result(QueryResult([], False), "Liệt kê đơn hàng ABC")
