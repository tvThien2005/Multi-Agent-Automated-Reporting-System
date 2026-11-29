"""Small counterexamples with hand-calculated answers; never modify the seed DB.

SQLite runs the relational subset transpiled by SQLGlot. PostgreSQL syntax and
types are checked separately by the live gold audit; this is not a DB substitute.
"""

import json
import sqlite3
from pathlib import Path

import pytest
from sqlglot import transpile

QUESTIONS = {
    q["id"]: q
    for q in map(
        json.loads,
        (Path(__file__).resolve().parents[1] / "eval/questions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines(),
    )
}


def execute_case(qid):
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript("""
            CREATE TABLE don_hang (id INT, khachhangid INT, ngaydat TEXT, trangthai TEXT, tongtien NUMERIC, khuvucid INT, lydohuy TEXT);
            CREATE TABLE chi_tiet_don_hang (id INT, donhangid INT, sanphamid INT, soluong INT, dongia NUMERIC, thanhtien NUMERIC);
            CREATE TABLE don_hang_khuyen_mai (donhangid INT, khuyenmaiid INT, sotiengiam NUMERIC);
            CREATE TABLE thanh_toan (id INT, donhangid INT, sanphamid INT, loaigiaodich TEXT, trangthai TEXT, sotien NUMERIC);
            CREATE TABLE khach_hang (id INT, phankhuc TEXT);
            CREATE TABLE khu_vuc (id INT, tenkhuvuc TEXT);
            CREATE TABLE khuyen_mai (id INT, makhuyenmai TEXT, phantramgiam NUMERIC, ngaybatdau TEXT, ngayketthuc TEXT);
            CREATE TABLE danh_muc (id INT, tendanhmuc TEXT);
            CREATE TABLE san_pham (id INT, tensanpham TEXT, danhmucid INT, trangthai TEXT);
            INSERT INTO don_hang VALUES
              (1,1,'2026-11-10','Đã giao hàng',150,NULL,NULL),
              (2,2,'2026-11-11','Đã giao hàng',80,NULL,NULL),
              (3,1,'2026-11-12','Đã hủy',100,NULL,NULL),
              (4,2,'2026-11-12','Đã giao hàng',60,NULL,NULL);
            INSERT INTO chi_tiet_don_hang VALUES (1,1,1,1,100,100),(2,1,2,1,100,100),(3,2,1,1,80,80),(4,3,1,1,100,100),(5,4,2,1,50,50);
            INSERT INTO don_hang_khuyen_mai VALUES (1,1,30),(1,2,20),(3,1,0);
            INSERT INTO thanh_toan VALUES
              (1,1,NULL,'Thanh toán','Thành công',150),
              (2,2,NULL,'Thanh toán','Thành công',50),
              (3,2,NULL,'Thanh toán','Thất bại',1000),
              (4,2,1,'Hoàn tiền','Hoàn tiền',10),
              (5,4,NULL,'Thanh toán','Thành công',60);
            INSERT INTO khach_hang VALUES (1,NULL),(2,'Gold');
            INSERT INTO khuyen_mai VALUES
              (1,'A',15,'2026-10-01','2026-11-12'),
              (2,'B',10,'2026-10-01','2026-11-12'),
              (3,'UNUSED',5,'2026-10-01','2026-11-12');
            INSERT INTO danh_muc VALUES (1,'Có hàng'),(2,'Rỗng');
            INSERT INTO san_pham VALUES (1,'A',1,'active'),(2,'B',1,'inactive');
        """)
        if qid in {"Q013", "Q037", "Q049", "Q054"}:
            connection.execute(
                "UPDATE don_hang SET ngaydat = REPLACE(ngaydat, '2026-11', '2026-10')"
            )
        sql = transpile(QUESTIONS[qid]["gold_sql"], read="postgres", write="sqlite")[0]
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


@pytest.mark.parametrize(
    "qid, expected",
    [
        (
            "Q025",
            [(1, 50, 150, 25)],
        ),  # two line items AND two discounts; no cartesian multiplication
        ("Q026", [(2, 80, 50, 30)]),  # failed payment/refund must not count toward amount paid
        (
            "Q055",
            [(1, 10)],
        ),  # deliberate mismatch, unlike the perfectly synchronized production seed
        ("Q037", [(1,)]),  # canceled with missing reason
        ("Q049", [(1,)]),  # multi-promotion order actually exists in this fixture
        ("Q054", [(3, "UNUSED")]),  # active but unused promotion
        ("Q038", [(1, "Có hàng", 1), (2, "Rỗng", 0)]),
        (
            "Q013",
            [("Chưa xác định", 290)],
        ),  # NULL shipping region is retained, canceled total excluded
        ("Q039", [(1, "A", 30, 30, 0), (2, "B", 20, 20, 0)]),  # pre-discount base, not final total
    ],
)
def test_gold_semantics_on_counterexamples(qid, expected):
    assert execute_case(qid) == expected
