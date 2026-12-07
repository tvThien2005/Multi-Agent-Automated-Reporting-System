"""Tests for the `app` schema DDL and its isolation from `vietreport_reader`."""

from __future__ import annotations

import re
from pathlib import Path

import psycopg2
import pytest
from sqlglot import exp, parse


ROOT = Path(__file__).resolve().parents[1]
APP_SCHEMA_SQL = ROOT / "db" / "init" / "04_app_schema.sql"

EXPECTED_APP_TABLES = {
    "tai_khoan",
    "dia_chi",
    "don_hang_meta",
    "san_pham_meta",
    "gio_hang",
    "gio_hang_chi_tiet",
    "tai_lieu_rag",
    "hoi_thoai_chat",
    "tin_nhan_chat",
    "bao_cao",
}


def _extract_table_block(sql_text: str, table_name: str) -> str:
    pattern = re.compile(
        rf"CREATE TABLE IF NOT EXISTS app\.{table_name}\s*\((.*?)\)\s*;",
        re.DOTALL | re.IGNORECASE,
    )
    match = pattern.search(sql_text)
    assert match is not None, f"Missing CREATE TABLE app.{table_name}"
    return match.group(1)


def test_app_schema_sql_defines_all_required_tables_and_columns() -> None:
    sql_text = APP_SCHEMA_SQL.read_text(encoding="utf-8")

    assert "CREATE SCHEMA IF NOT EXISTS app;" in sql_text
    assert "REVOKE ALL ON SCHEMA app FROM PUBLIC, vietreport_reader;" in sql_text

    statements = parse(sql_text, read="postgres")
    created_tables = {
        stmt.this.this.name
        for stmt in statements
        if isinstance(stmt, exp.Create)
        and stmt.kind == "TABLE"
        and isinstance(stmt.this, exp.Schema)
        and isinstance(stmt.this.this, exp.Table)
        and stmt.this.this.db == "app"
    }
    assert created_tables == EXPECTED_APP_TABLES

    bao_cao_block = _extract_table_block(sql_text, "bao_cao")
    for column in (
        "job_id",
        "template_id",
        "date_range",
        "steps_log",
        "refusal",
        "feedback",
        "data_coverage",
    ):
        assert re.search(rf"\b{column}\b", bao_cao_block), f"Missing {column} in app.bao_cao"

    dia_chi_block = _extract_table_block(sql_text, "dia_chi")
    assert re.search(
        r"\bmac_dinh\s+BOOLEAN\s+NOT\s+NULL\s+DEFAULT\s+FALSE\b",
        dia_chi_block,
        re.IGNORECASE,
    )

    tai_khoan_block = _extract_table_block(sql_text, "tai_khoan")
    assert re.search(r"\bhoten\b", tai_khoan_block)

    tai_lieu_block = _extract_table_block(sql_text, "tai_lieu_rag")
    assert re.search(r"\bis_active\b", tai_lieu_block)


@pytest.mark.db
def test_app_tables_exist_and_reader_cannot_access_app_schema(
    admin_connection,
    reader_connection,
) -> None:
    with admin_connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'app' AND table_type = 'BASE TABLE'
            """
        )
        found = {row[0] for row in cursor.fetchall()}
    assert EXPECTED_APP_TABLES.issubset(found)

    with reader_connection.cursor() as cursor:
        for table in ("tai_khoan", "bao_cao", "dia_chi", "san_pham_meta"):
            with pytest.raises(psycopg2.Error) as exc_info:
                cursor.execute(f"SELECT 1 FROM app.{table} LIMIT 1")
            assert "permission denied" in str(exc_info.value).lower()
            reader_connection.rollback()
