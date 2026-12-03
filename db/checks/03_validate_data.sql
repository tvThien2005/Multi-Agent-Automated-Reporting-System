-- Run AFTER seeding. SQL assertions are executed by db/validate_data.py.
-- A: hard invariants; every count must equal zero.
SELECT 'A_order_without_items' AS check_name, COUNT(*) AS value, 0::numeric AS minimum, 0::numeric AS maximum
FROM don_hang d WHERE NOT EXISTS (SELECT 1 FROM chi_tiet_don_hang c WHERE c.donhangid=d.id)
UNION ALL
SELECT 'A_price_stock_nonnegative', (SELECT COUNT(*) FROM san_pham WHERE giaban<0 OR gianhap<0) + (SELECT COUNT(*) FROM ton_kho WHERE soluongton<0),0,0
UNION ALL
SELECT 'A_promotion_dates', COUNT(*),0,0 FROM khuyen_mai WHERE ngayketthuc<ngaybatdau
UNION ALL
SELECT 'A_promotion_outside_window',COUNT(*),0,0 FROM don_hang_khuyen_mai x JOIN don_hang d ON d.id=x.donhangid JOIN khuyen_mai k ON k.id=x.khuyenmaiid WHERE d.ngaydat NOT BETWEEN k.ngaybatdau AND k.ngayketthuc
UNION ALL
SELECT 'A_order_before_registration',COUNT(*),0,0 FROM don_hang d JOIN khach_hang k ON k.id=d.khachhangid WHERE d.ngaydat<k.ngaydangky
UNION ALL
SELECT 'A_review_undelivered',COUNT(*),0,0 FROM danh_gia g JOIN don_hang d ON d.id=g.donhangid WHERE d.trangthai <> 'Đã giao hàng'
UNION ALL
SELECT 'A_review_before_delivery',COUNT(*),0,0 FROM danh_gia g JOIN van_chuyen v ON v.donhangid=g.donhangid WHERE g.ngaydanhgia<v.ngaygiaothucte
UNION ALL
SELECT 'A_shipping_status',COUNT(*),0,0 FROM van_chuyen v JOIN don_hang d ON d.id=v.donhangid WHERE CASE WHEN v.trangthai='Dang xử lý' THEN 'Đang xử lý' ELSE v.trangthai END <> d.trangthai
UNION ALL
SELECT 'A_shipping_actual_date',COUNT(*),0,0 FROM van_chuyen v JOIN don_hang d ON d.id=v.donhangid WHERE (d.trangthai='Đã giao hàng') <> (v.ngaygiaothucte IS NOT NULL)
UNION ALL
SELECT 'A_canceled_paid',COUNT(*),0,0 FROM thanh_toan t JOIN don_hang d ON d.id=t.donhangid WHERE d.trangthai='Đã hủy' AND t.loaigiaodich='Thanh toán' AND t.trangthai='Thành công'
UNION ALL
SELECT 'A_refunds_exceed_successful_payments',COUNT(*),0,0 FROM (
 SELECT donhangid FROM thanh_toan GROUP BY donhangid
 HAVING COALESCE(SUM(sotien) FILTER(WHERE loaigiaodich='Hoàn tiền' AND trangthai='Hoàn tiền'),0) > COALESCE(SUM(sotien) FILTER(WHERE loaigiaodich='Thanh toán' AND trangthai='Thành công'),0)) x
UNION ALL
SELECT 'A_orphan_order_customer',COUNT(*),0,0 FROM don_hang d LEFT JOIN khach_hang k ON k.id=d.khachhangid WHERE k.id IS NULL
UNION ALL
SELECT 'A_nonvalidated_foreign_keys',COUNT(*),0,0 FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public' AND c.contype='f' AND NOT c.convalidated
UNION ALL
-- B: controlled dirty data, not zero-error checks.
SELECT 'B_mismatch_pct', 100.0*COUNT(*)/NULLIF((SELECT COUNT(*) FROM don_hang),0),0.2,1.0 FROM don_hang d
LEFT JOIN (SELECT donhangid,SUM(thanhtien) AS total FROM chi_tiet_don_hang GROUP BY donhangid) i ON i.donhangid=d.id
LEFT JOIN (SELECT donhangid,SUM(sotiengiam) AS total FROM don_hang_khuyen_mai GROUP BY donhangid) p ON p.donhangid=d.id
WHERE ABS(d.tongtien-(COALESCE(i.total,0)-COALESCE(p.total,0)))>1
UNION ALL
SELECT 'B_unaccented_processing',COUNT(*),10,100 FROM van_chuyen WHERE trangthai='Dang xử lý'
UNION ALL
SELECT 'B_canceled_missing_reason',COUNT(*),10,100 FROM don_hang WHERE trangthai='Đã hủy' AND NULLIF(TRIM(lydohuy),'') IS NULL
UNION ALL
SELECT 'B_october_extreme_missing_comment',COUNT(*),10,10000 FROM danh_gia WHERE diem IN(1,5) AND binhluan IS NULL AND ngaydanhgia >= DATE '2026-10-01' AND ngaydanhgia<DATE '2026-11-01'
UNION ALL
SELECT 'B_duplicate_phones',COUNT(*),10,100 FROM (SELECT sodienthoai FROM khach_hang WHERE sodienthoai IS NOT NULL GROUP BY sodienthoai HAVING COUNT(*)>1) x
UNION ALL
SELECT 'B_missing_email',COUNT(*),10,1000 FROM khach_hang WHERE email IS NULL;
-- C: five independently thresholded insights, measured by db/measure_data.py
-- and asserted alongside A/B by db/validate_data.py (same snapshot).
