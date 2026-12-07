"""Unit and DB integration tests for `db/seed_app.py`."""

from __future__ import annotations

import pytest
from argon2 import PasswordHasher

from db import seed_app


def test_resolve_seed_password_uses_env_when_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "SecretEnvValue#2026")
    password, generated = seed_app.resolve_seed_password("SEED_ADMIN_PASSWORD")
    assert password == "SecretEnvValue#2026"
    assert generated is False


def test_resolve_seed_password_generates_random_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SEED_ADMIN_PASSWORD", raising=False)
    password, generated = seed_app.resolve_seed_password("SEED_ADMIN_PASSWORD")
    assert len(password) >= 12
    assert generated is True


def test_build_product_description_formats_vietnamese_price() -> None:
    text = seed_app.build_product_description("Áo khoác Nova 042", "Thời trang", 450000)
    assert "Áo khoác Nova 042" in text
    assert "Thời trang" in text
    assert "450.000 ₫" in text


def test_default_rag_documents_cover_policies_and_faq() -> None:
    categories = {doc["loai"] for doc in seed_app.DEFAULT_RAG_DOCUMENTS}
    assert categories == {"policy", "faq"}
    assert len(seed_app.DEFAULT_RAG_DOCUMENTS) >= 4
    for doc in seed_app.DEFAULT_RAG_DOCUMENTS:
        assert doc["tieude"].strip()
        assert doc["noidung"].strip()


class _FakeCursor:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.accounts_by_email: dict[str, int] = {}
        self.accounts_by_kh: dict[int, int] = {}
        self.addresses: list[tuple] = []
        self.order_meta: set[int] = set()
        self.product_meta: set[int] = set()
        self.rag_docs: set[tuple[str, str]] = set()
        self._fetch_queue: list[list[tuple]] = []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args) -> None:
        return None

    def execute(self, sql: str, params=None) -> None:  # noqa: ANN001
        self.queries.append(sql)
        normalized = " ".join(sql.split())

        if "INSERT INTO app.tai_khoan" in normalized and "VALUES (NULL" in normalized:
            email = params[0]
            if email in self.accounts_by_email:
                self._fetch_queue = [[]]
            else:
                new_id = len(self.accounts_by_email) + 1
                self.accounts_by_email[email] = new_id
                self._fetch_queue = [[(new_id,)]]
        elif "FROM public.khach_hang kh" in normalized:
            self._fetch_queue = [
                [
                    (101, "Nguyễn Văn A", "0901234567", 5, "TP. Hồ Chí Minh"),
                    (102, "Trần Thị B", "0907654321", 4, "Hà Nội"),
                ]
            ]
        elif "INSERT INTO app.tai_khoan" in normalized and "WHERE NOT EXISTS" in normalized:
            kh_id, email = params[0], params[1]
            if email in self.accounts_by_email or kh_id in self.accounts_by_kh:
                self._fetch_queue = [[]]
            else:
                new_id = len(self.accounts_by_email) + 1
                self.accounts_by_email[email] = new_id
                self.accounts_by_kh[kh_id] = new_id
                self._fetch_queue = [[(new_id,)]]
        elif "SELECT COUNT(*) FROM app.dia_chi" in normalized:
            kh_id = params[0]
            count = sum(1 for row in self.addresses if row[0] == kh_id)
            self._fetch_queue = [[(count,)]]
        elif "INSERT INTO app.dia_chi" in normalized:
            self.addresses.append((params[0], params[3], True))
            self.addresses.append((params[5], params[8], False))
            self._fetch_queue = [[]]
        elif "INSERT INTO app.don_hang_meta" in normalized:
            kh_id = params[1]
            fake_orders = [1001, 1002] if kh_id == 101 else [1003]
            inserted = [(oid,) for oid in fake_orders if oid not in self.order_meta]
            self.order_meta.update(oid for (oid,) in inserted)
            self._fetch_queue = [inserted]
        elif "FROM public.san_pham sp" in normalized:
            all_products = [
                (1, "SP 1", "Điện thoại", 5_000_000),
                (2, "SP 2", "Phụ kiện", 250_000),
            ]
            missing = [row for row in all_products if row[0] not in self.product_meta]
            self._fetch_queue = [missing]
        elif "INSERT INTO app.tai_lieu_rag" in normalized:
            key = (params[3], params[4])
            if key in self.rag_docs:
                self._fetch_queue = [[]]
            else:
                self.rag_docs.add(key)
                self._fetch_queue = [[(len(self.rag_docs),)]]
        else:
            self._fetch_queue = [[]]

    def fetchone(self):  # noqa: ANN201
        rows = self._fetch_queue[0] if self._fetch_queue else []
        return rows[0] if rows else None

    def fetchall(self):  # noqa: ANN201
        return self._fetch_queue[0] if self._fetch_queue else []


class _FakeConnection:
    def __init__(self, cursor: _FakeCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_args) -> None:
        return None

    def cursor(self) -> _FakeCursor:
        return self._cursor


def test_run_seed_is_idempotent_with_fake_db(monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = _FakeCursor()
    conn = _FakeConnection(cursor)

    def _fake_execute_values(_cur, _sql: str, rows: list[tuple], page_size: int = 200) -> None:
        assert page_size == 200
        for row in rows:
            cursor.product_meta.add(row[0])

    monkeypatch.setattr(seed_app, "execute_values", _fake_execute_values)
    monkeypatch.setenv("SEED_ADMIN_EMAIL", "admin@novamarket.vn")
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "AdminTest#123")
    monkeypatch.setenv("SEED_CUSTOMER_PASSWORD", "CustTest#123")

    first = seed_app.run_seed(conn)
    assert first.admin_created is True
    assert first.admin_generated_password is None
    assert first.customers_created == 2
    assert first.addresses_created == 4
    assert first.order_meta_created == 3
    assert first.product_meta_created == 2
    assert first.rag_docs_created == len(seed_app.DEFAULT_RAG_DOCUMENTS)

    second = seed_app.run_seed(conn)
    assert second.admin_created is False
    assert second.customers_created == 0
    assert second.addresses_created == 0
    assert second.order_meta_created == 0
    assert second.product_meta_created == 0
    assert second.rag_docs_created == 0


def test_password_hasher_produces_verifiable_argon2_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_hashes: list[str] = []
    cursor = _FakeCursor()
    orig_execute = cursor.execute

    def _capturing_execute(sql: str, params=None) -> None:  # noqa: ANN001
        if "INSERT INTO app.tai_khoan" in sql and params:
            captured_hashes.append(params[1] if "VALUES (NULL" in sql else params[2])
        orig_execute(sql, params)

    cursor.execute = _capturing_execute  # type: ignore[method-assign]
    monkeypatch.setattr(seed_app, "execute_values", lambda *_a, **_kw: None)
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "VerifyAdmin#99")
    monkeypatch.setenv("SEED_CUSTOMER_PASSWORD", "VerifyCust#99")

    seed_app.run_seed(_FakeConnection(cursor))

    ph = PasswordHasher()
    assert len(captured_hashes) == 3
    assert ph.verify(captured_hashes[0], "VerifyAdmin#99")
    assert ph.verify(captured_hashes[1], "VerifyCust#99")
    assert ph.verify(captured_hashes[2], "VerifyCust#99")


@pytest.mark.db
def test_seed_app_idempotent_against_postgres(admin_connection) -> None:
    first = seed_app.run_seed(admin_connection)
    second = seed_app.run_seed(admin_connection)

    assert second.admin_created is False
    assert second.customers_created == 0
    assert second.addresses_created == 0
    assert second.product_meta_created == 0
    assert second.rag_docs_created == 0
    assert first.admin_email
