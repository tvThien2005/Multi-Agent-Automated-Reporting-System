"""Measure seed facts from PostgreSQL, independently of in-memory generation."""

import json
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor

from src.eval.fingerprint import database_fingerprint

ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = {
    "region_change_max_pct": -20,
    "category_change_min_pct": 20,
    "product_refund_gap_min": 0.04,
    "promotion_actual_ratio_max": 0.75,
    "carrier_gap_min_pct_points": 20,
    "min_carrier_samples": 100,
    "min_promotion_samples": 30,
}


def measure(connection):
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:

        def row(query):
            cursor.execute(query)
            return dict(cursor.fetchone())

        survey = row("""SELECT
          (SELECT COUNT(*) FROM don_hang) AS orders,
          (SELECT COUNT(*) FROM don_hang WHERE trangthai='Đã hủy' AND NULLIF(TRIM(lydohuy),'') IS NULL) AS canceled_missing_reason,
          (SELECT COUNT(*) FROM van_chuyen WHERE trangthai='Dang xử lý') AS unaccented_processing,
          (SELECT COUNT(*) FROM danh_gia WHERE diem IN (1,5) AND binhluan IS NULL AND ngaydanhgia >= DATE '2026-10-01' AND ngaydanhgia < DATE '2026-11-01') AS october_extreme_missing_comment,
          (SELECT COUNT(*) FROM (SELECT sodienthoai FROM khach_hang WHERE sodienthoai IS NOT NULL GROUP BY sodienthoai HAVING COUNT(*)>1) x) AS duplicated_phones,
          (SELECT COUNT(*) FROM khach_hang WHERE email IS NULL) AS missing_email,
          (SELECT COUNT(*) FROM khach_hang WHERE hoten ILIKE 'nguyễn%' AND ngaydangky >= DATE '2026-01-01' AND ngaydangky < DATE '2027-01-01') AS nguyen_2026,
          (SELECT COUNT(*) FROM khach_hang WHERE hoten IS NOT NULL AND hoten IS NOT NFC NORMALIZED) AS non_nfc_names,
          (SELECT percentile_cont(0.33) WITHIN GROUP (ORDER BY tongtien) FROM don_hang WHERE trangthai <> 'Đã hủy' AND ngaydat >= DATE '2026-10-01' AND ngaydat < DATE '2026-11-01') AS p33,
          (SELECT percentile_cont(0.67) WITHIN GROUP (ORDER BY tongtien) FROM don_hang WHERE trangthai <> 'Đã hủy' AND ngaydat >= DATE '2026-10-01' AND ngaydat < DATE '2026-11-01') AS p67""")
        mismatch = row("""SELECT COUNT(*) AS n FROM don_hang d
          LEFT JOIN (SELECT donhangid,SUM(thanhtien) AS total FROM chi_tiet_don_hang GROUP BY donhangid) i ON i.donhangid=d.id
          LEFT JOIN (SELECT donhangid,SUM(sotiengiam) AS total FROM don_hang_khuyen_mai GROUP BY donhangid) p ON p.donhangid=d.id
          WHERE ABS(d.tongtien - (COALESCE(i.total,0)-COALESCE(p.total,0)))>1""")
        survey["mismatched_totals"] = mismatch["n"]
        region = row("""WITH r AS (SELECT
          SUM(tongtien) FILTER (WHERE ngaydat > DATE '2026-11-12'-90) AS gan_nhat_90_ngay,
          SUM(tongtien) FILTER (WHERE ngaydat <= DATE '2026-11-12'-90) AS "90_ngay_truoc_do"
          FROM don_hang d JOIN khu_vuc k ON k.id=d.khuvucid
          WHERE trangthai <> 'Đã hủy' AND k.tenkhuvuc='Miền Trung' AND ngaydat > DATE '2026-11-12'-180)
          SELECT *, ROUND(100.0*(gan_nhat_90_ngay-"90_ngay_truoc_do")/NULLIF("90_ngay_truoc_do",0),1) AS phan_tram_thay_doi FROM r""")
        category = row("""WITH r AS (SELECT
          SUM(c.thanhtien) FILTER (WHERE d.ngaydat > DATE '2026-11-12'-60) AS gan_nhat_60_ngay,
          SUM(c.thanhtien) FILTER (WHERE d.ngaydat <= DATE '2026-11-12'-60) AS "60_ngay_truoc_do"
          FROM don_hang d JOIN chi_tiet_don_hang c ON c.donhangid=d.id
          JOIN san_pham s ON s.id=c.sanphamid JOIN danh_muc m ON m.id=s.danhmucid
          WHERE d.trangthai <> 'Đã hủy' AND m.tendanhmuc='Phụ kiện' AND d.ngaydat > DATE '2026-11-12'-120)
          SELECT *, ROUND(100.0*(gan_nhat_60_ngay-"60_ngay_truoc_do")/NULLIF("60_ngay_truoc_do",0),1) AS phan_tram_thay_doi FROM r""")
        product = row("""WITH delivered AS (SELECT d.id, EXISTS(SELECT 1 FROM chi_tiet_don_hang c WHERE c.donhangid=d.id AND c.sanphamid=42) AS has42
          FROM don_hang d WHERE trangthai='Đã giao hàng')
          SELECT 42 AS san_pham_id, COUNT(*) FILTER(WHERE has42) AS so_don_da_giao_co_sp_42,
          ROUND(AVG((EXISTS(SELECT 1 FROM thanh_toan t WHERE t.donhangid=d.id AND t.sanphamid=42 AND t.loaigiaodich='Hoàn tiền' AND t.trangthai='Hoàn tiền'))::int) FILTER(WHERE has42),3) AS ty_le_hoan_sp_42,
          ROUND(AVG((EXISTS(SELECT 1 FROM thanh_toan t WHERE t.donhangid=d.id AND t.loaigiaodich='Hoàn tiền' AND t.trangthai='Hoàn tiền'))::int) FILTER(WHERE NOT has42),3) AS ty_le_hoan_cac_don_con_lai,
          (SELECT ROUND(AVG(diem),2) FROM danh_gia WHERE sanphamid=42) AS diem_danh_gia_tb_sp_42,
          (SELECT ROUND(AVG(diem),2) FROM danh_gia WHERE sanphamid<>42) AS diem_danh_gia_tb_cac_sp_khac FROM delivered d""")
        promotion = row("""SELECT km.makhuyenmai, COUNT(*) AS samples, SUM(dk.sotiengiam) AS actual,
          SUM(ROUND(i.total*km.phantramgiam/100,0)) AS theoretical,
          ROUND(SUM(dk.sotiengiam)/NULLIF(SUM(ROUND(i.total*km.phantramgiam/100,0)),0),4) AS actual_ratio
          FROM khuyen_mai km JOIN don_hang_khuyen_mai dk ON dk.khuyenmaiid=km.id
          JOIN don_hang d ON d.id=dk.donhangid JOIN (SELECT donhangid,SUM(thanhtien) AS total FROM chi_tiet_don_hang GROUP BY donhangid) i ON i.donhangid=d.id
          WHERE km.makhuyenmai='NEWUSER' AND d.trangthai <> 'Đã hủy' GROUP BY km.makhuyenmai""")
        cursor.execute("""SELECT v.nhavanchuyen,COUNT(*) AS samples,
          ROUND(100.0*COUNT(*) FILTER(WHERE ngaygiaothucte<=ngaygiaodukien)/COUNT(*),2) AS on_time_pct
          FROM van_chuyen v JOIN don_hang d ON d.id=v.donhangid
          WHERE d.trangthai='Đã giao hàng' AND v.ngaygiaothucte IS NOT NULL AND v.ngaygiaodukien IS NOT NULL
          GROUP BY v.nhavanchuyen ORDER BY on_time_pct, v.nhavanchuyen""")
        carriers = [dict(r) for r in cursor.fetchall()]
        dirty = row("""SELECT
          COUNT(*) FILTER(WHERE hoten IS NULL) AS "khach_hang_thieu_hoTen",
          COUNT(*) FILTER(WHERE email IS NULL) AS khach_hang_thieu_email,
          COUNT(*) FILTER(WHERE sodienthoai IS NULL) AS "khach_hang_thieu_soDienThoai",
          30 AS khach_hang_trung_thong_tin,
          (SELECT COUNT(*) FROM don_hang WHERE trangthai IN ('Đang xử lý','Đang giao hàng') AND DATE '2026-11-12'-ngaydat>4) AS don_ton_dong_cu_hon_4_ngay,
          (SELECT COUNT(*) FROM don_hang WHERE trangthai='Đã hủy') AS don_da_huy FROM khach_hang""")
    truth = {
        "seed": 20261112,
        "anchor_date": "2026-11-12",
        "measurement_source": "postgresql",
        "insights": {
            "mien_trung_doanh_thu_giam": region,
            "phu_kien_tang_dot_bien": category,
            "san_pham_42_hoan_tien_cao": product,
            "promotion_under_discount": promotion,
            "carrier_on_time_gap": carriers,
        },
        "dirty_data": dirty,
        "thresholds": THRESHOLDS,
    }
    return truth, survey


def insight_assertions(truth):
    i = truth["insights"]
    p = i["san_pham_42_hoan_tien_cao"]
    carriers = i["carrier_on_time_gap"]
    promo = i["promotion_under_discount"]
    return {
        "region": i["mien_trung_doanh_thu_giam"]["phan_tram_thay_doi"]
        <= THRESHOLDS["region_change_max_pct"],
        "category": i["phu_kien_tang_dot_bien"]["phan_tram_thay_doi"]
        >= THRESHOLDS["category_change_min_pct"],
        "product": p["ty_le_hoan_sp_42"] - p["ty_le_hoan_cac_don_con_lai"]
        >= THRESHOLDS["product_refund_gap_min"],
        "promotion": promo["samples"] >= THRESHOLDS["min_promotion_samples"]
        and promo["actual_ratio"] <= THRESHOLDS["promotion_actual_ratio_max"],
        "carrier": len(carriers) >= 2
        and all(c["samples"] >= THRESHOLDS["min_carrier_samples"] for c in carriers)
        and min(c["on_time_pct"] for c in carriers[1:]) - carriers[0]["on_time_pct"]
        >= THRESHOLDS["carrier_gap_min_pct_points"],
    }


def export_measurements(connection_kwargs):
    with psycopg2.connect(**connection_kwargs) as connection:
        connection.set_session(readonly=True, isolation_level="REPEATABLE READ")
        truth, survey = measure(connection)
        fingerprint = database_fingerprint(connection)

    def dump(path, value):
        path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2, default=lambda v: float(v)),
            encoding="utf-8",
        )

    dump(ROOT / "eval/ground_truth.json", truth)
    dump(ROOT / "db/data_fingerprint.json", fingerprint)
    dump(ROOT / "db/data_survey.json", survey)
    lines = [
        "# Khảo sát seed v5",
        "",
        "Đo trực tiếp PostgreSQL; mốc dữ liệu 12/11/2026.",
        "",
        "| Chỉ số | Giá trị |",
        "| --- | ---: |",
    ]
    lines += [f"| {k} | {v} |" for k, v in survey.items()]
    lines += [
        "",
        "Kiểm tra insight: " + str(insight_assertions(truth)),
        "",
        "Fingerprint: `" + fingerprint["sha256"] + "`.",
    ]
    (ROOT / "docs/data_survey.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not all(insight_assertions(truth).values()):
        raise ValueError("Seed insight thresholds failed; see eval/ground_truth.json")
