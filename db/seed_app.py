"""Idempotent seed script for the `app` schema tables.

Populates:
- `app.tai_khoan`: 1 demo admin account and 2 demo customer accounts linked to
  existing `public.khach_hang` rows with delivered order history.
- `app.dia_chi`: default and secondary shipping addresses for the demo customers.
- `app.don_hang_meta`: shipping address snapshots for orders belonging to the
  demo customers.
- `app.san_pham_meta`: product descriptions and `needs_reindex = TRUE` metadata
  for all products in `public.san_pham`.
- `app.tai_lieu_rag`: initial policy and FAQ documents for the RAG pipeline.

Must be run AFTER `db/init/04_app_schema.sql` and `db/generate_data.py`.
Does NOT modify any table in `public` or alter `db/generate_data.py` randomness.
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass

import psycopg2
from argon2 import PasswordHasher
from dotenv import load_dotenv
from psycopg2.extras import execute_values


LOGGER = logging.getLogger(__name__)
PASSWORD_HASHER = PasswordHasher()

DEFAULT_ADMIN_EMAIL = "admin@novamarket.vn"
DEMO_CUSTOMER_EMAILS = (
    "customer1@novamarket.vn",
    "customer2@novamarket.vn",
)

REGION_SAMPLE_STREETS: dict[str, tuple[str, str]] = {
    "TP. Hồ Chí Minh": (
        "120 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
        "45 Lê Văn Việt, Phường Tăng Nhơn Phú A, TP. Thủ Đức, TP. Hồ Chí Minh",
    ),
    "Hà Nội": (
        "88 Phố Huế, Phường Ngô Thì Nhậm, Quận Hai Bà Trưng, Hà Nội",
        "16 Xuân Thủy, Phường Dịch Vọng Hậu, Quận Cầu Giấy, Hà Nội",
    ),
    "Miền Bắc": (
        "25 Lạch Tray, Quận Ngô Quyền, Hải Phòng",
        "102 Trần Hưng Đạo, TP. Hạ Long, Quảng Ninh",
    ),
    "Miền Trung": (
        "74 Bạch Đằng, Quận Hải Châu, Đà Nẵng",
        "19 Lê Lợi, Phường Phú Hội, TP. Huế",
    ),
    "Miền Nam": (
        "30 Đường 30/4, Quận Ninh Kiều, Cần Thơ",
        "55 Phạm Văn Thuận, TP. Biên Hòa, Đồng Nai",
    ),
}

DEFAULT_RAG_DOCUMENTS: tuple[dict[str, str], ...] = (
    {
        "tieude": "Chính sách đổi trả và hoàn tiền NovaMarket",
        "loai": "policy",
        "noidung": (
            "Khách hàng được yêu cầu đổi trả trong vòng 7 ngày kể từ ngày nhận hàng "
            "(trạng thái đơn 'Đã giao hàng') nếu sản phẩm lỗi kỹ thuật, hư hỏng khi vận chuyển "
            "hoặc không đúng mô tả. Sản phẩm cần còn nguyên tem, hộp và phụ kiện đi kèm. "
            "Hoàn tiền được thực hiện theo phương thức thanh toán ban đầu trong 3–5 ngày làm việc; "
            "đơn có áp dụng mã khuyến mãi sẽ phân bổ số tiền giảm theo tỷ lệ giá trị từng sản phẩm."
        ),
    },
    {
        "tieude": "Chính sách vận chuyển và thời gian giao hàng",
        "loai": "policy",
        "noidung": (
            "NovaMarket hợp tác cùng GHN, GHTK, Viettel Post và J&T để giao hàng toàn quốc. "
            "Thời gian giao dự kiến tại Hà Nội và TP. Hồ Chí Minh là 1–3 ngày làm việc; "
            "các khu vực Miền Bắc, Miền Trung và Miền Nam từ 3–5 ngày làm việc. "
            "Phí vận chuyển được tính theo khu vực nhận hàng và hiển thị rõ tại bước thanh toán."
        ),
    },
    {
        "tieude": "Chính sách hủy đơn hàng và phương thức thanh toán",
        "loai": "policy",
        "noidung": (
            "Hệ thống hỗ trợ thanh toán Tiền mặt (COD), Chuyển khoản, Momo, VNPay và Thẻ tín dụng. "
            "Khách hàng có thể tự hủy đơn khi đơn hàng đang ở trạng thái 'Đang xử lý' hoặc 'Đã xác nhận' "
            "và bắt buộc cung cấp lý do hủy. Đơn đã giao cho đơn vị vận chuyển ('Đang giao hàng') "
            "không hỗ trợ hủy trực tiếp trên hệ thống."
        ),
    },
    {
        "tieude": "Câu hỏi thường gặp về mã khuyến mãi và hạng thành viên",
        "loai": "faq",
        "noidung": (
            "Mỗi đơn hàng được áp dụng tối đa 1 mã khuyến mãi còn hiệu lực tại thời điểm đặt hàng "
            "(tính từ ngayBatDau đến ngayKetThuc). Số tiền giảm được làm tròn về số nguyên VNĐ. "
            "Hạng thành viên (Silver, Gold, Platinum, VIP) được hệ thống tự động cập nhật dựa trên "
            "tổng chi tiêu các đơn hàng ở trạng thái 'Đã giao hàng'."
        ),
    },
)


@dataclass(frozen=True)
class SeedResult:
    admin_created: bool
    admin_email: str
    admin_generated_password: str | None
    customers_created: int
    customer_emails: list[str]
    customer_generated_password: str | None
    addresses_created: int
    order_meta_created: int
    product_meta_created: int
    rag_docs_created: int


def get_db_config() -> dict[str, object]:
    """Read PostgreSQL admin connection settings from environment variables."""
    return {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "dbname": os.getenv("POSTGRES_DB", "E-commerce"),
        "user": os.getenv("POSTGRES_ADMIN_USER", "vietreport_admin"),
        "password": os.environ["POSTGRES_ADMIN_PASSWORD"]
        if "POSTGRES_ADMIN_PASSWORD" in os.environ
        else "vietreport_admin_password",
    }


def resolve_seed_password(env_var: str) -> tuple[str, bool]:
    """Return `(password, was_generated)` without hardcoding credentials."""
    configured = os.getenv(env_var, "").strip()
    if configured:
        return configured, False
    return secrets.token_urlsafe(12), True


def build_product_description(name: str, category: str, price: int | float) -> str:
    """Create a concise Vietnamese product description for Storefront and RAG."""
    formatted_price = f"{int(round(float(price))):,}".replace(",", ".")
    return (
        f"{name} thuộc ngành hàng {category}, phân phối chính hãng tại NovaMarket. "
        f"Giá niêm yết tham khảo {formatted_price} ₫, hỗ trợ giao hàng toàn quốc và "
        f"đổi trả trong 7 ngày theo chính sách cửa hàng."
    )


def build_customer_addresses(region_name: str | None) -> tuple[str, str]:
    """Return a primary and secondary Vietnamese sample address for a region."""
    return REGION_SAMPLE_STREETS.get(
        region_name or "",
        (
            "100 Đường Trung Tâm, Phường 1, Quận 1, TP. Hồ Chí Minh",
            "200 Đường Nguyễn Văn Linh, Quận Hải Châu, Đà Nẵng",
        ),
    )


def seed_admin_account(
    cursor,
    *,
    email: str,
    password_hash: str,
) -> bool:
    """Insert the demo admin account if it does not already exist."""
    cursor.execute(
        """
        INSERT INTO app.tai_khoan (khachhangid, email, matkhaubam, hoten, vaitro, is_active)
        VALUES (NULL, %s, %s, %s, 'admin', TRUE)
        ON CONFLICT (email) DO NOTHING
        RETURNING id
        """,
        (email, password_hash, "Quản trị viên NovaMarket"),
    )
    return cursor.fetchone() is not None


def select_demo_customers(cursor, *, limit: int = 2) -> list[tuple[int, str, str, int, str]]:
    """Pick deterministic existing customers who have delivered order history."""
    cursor.execute(
        """
        SELECT kh.id, kh.hoten, kh.sodienthoai, kh.khuvucid, kv.tenkhuvuc
        FROM public.khach_hang kh
        JOIN public.khu_vuc kv ON kv.id = kh.khuvucid
        JOIN public.don_hang dh ON dh.khachhangid = kh.id
        WHERE kh.hoten IS NOT NULL
          AND kh.sodienthoai IS NOT NULL
          AND kh.khuvucid IS NOT NULL
          AND dh.trangthai = 'Đã giao hàng'
        GROUP BY kh.id, kh.hoten, kh.sodienthoai, kh.khuvucid, kv.tenkhuvuc
        HAVING COUNT(dh.id) >= 3
        ORDER BY COUNT(dh.id) DESC, kh.id ASC
        LIMIT %s
        """,
        (limit,),
    )
    return list(cursor.fetchall())


def seed_demo_customers(
    cursor,
    *,
    password_hash: str,
) -> tuple[list[tuple[int, str, str, str, int, str]], int]:
    """Create demo customer accounts linked to real seeded `public.khach_hang` rows."""
    candidates = select_demo_customers(cursor, limit=len(DEMO_CUSTOMER_EMAILS))
    linked_customers: list[tuple[int, str, str, str, int, str]] = []
    created_count = 0

    for email, (kh_id, hoten, sdt, khuvuc_id, ten_khuvuc) in zip(
        DEMO_CUSTOMER_EMAILS,
        candidates,
        strict=False,
    ):
        cursor.execute(
            """
            INSERT INTO app.tai_khoan (khachhangid, email, matkhaubam, hoten, vaitro, is_active)
            SELECT %s, %s, %s, %s, 'customer', TRUE
            WHERE NOT EXISTS (
                SELECT 1
                FROM app.tai_khoan
                WHERE email = %s OR khachhangid = %s
            )
            RETURNING id
            """,
            (kh_id, email, password_hash, hoten, email, kh_id),
        )
        if cursor.fetchone() is not None:
            created_count += 1
        linked_customers.append((kh_id, email, hoten, sdt, khuvuc_id, ten_khuvuc))

    return linked_customers, created_count


def seed_customer_addresses_and_order_meta(
    cursor,
    customers: list[tuple[int, str, str, str, int, str]],
) -> tuple[int, int]:
    """Seed shipping addresses and order address snapshots for demo customers."""
    addresses_created = 0
    order_meta_created = 0

    for kh_id, _email, hoten, sdt, khuvuc_id, ten_khuvuc in customers:
        primary_addr, secondary_addr = build_customer_addresses(ten_khuvuc)

        cursor.execute(
            "SELECT COUNT(*) FROM app.dia_chi WHERE khachhangid = %s",
            (kh_id,),
        )
        if cursor.fetchone()[0] == 0:
            cursor.execute(
                """
                INSERT INTO app.dia_chi
                    (khachhangid, nguoinhan, sodienthoai, diachi, khuvucid, mac_dinh)
                VALUES
                    (%s, %s, %s, %s, %s, TRUE),
                    (%s, %s, %s, %s, %s, FALSE)
                """,
                (
                    kh_id,
                    hoten,
                    sdt,
                    primary_addr,
                    khuvuc_id,
                    kh_id,
                    hoten,
                    sdt,
                    secondary_addr,
                    khuvuc_id,
                ),
            )
            addresses_created += 2

        cursor.execute(
            """
            INSERT INTO app.don_hang_meta (donhangid, diachigiaohang)
            SELECT dh.id, %s
            FROM public.don_hang dh
            WHERE dh.khachhangid = %s
            ON CONFLICT (donhangid) DO NOTHING
            RETURNING donhangid
            """,
            (f"{hoten} ({sdt}) - {primary_addr}", kh_id),
        )
        order_meta_created += len(cursor.fetchall())

    return addresses_created, order_meta_created


def seed_product_meta(cursor) -> int:
    """Initialize `app.san_pham_meta` for every product missing metadata."""
    cursor.execute(
        """
        SELECT sp.id, sp.tensanpham, dm.tendanhmuc, sp.giaban
        FROM public.san_pham sp
        JOIN public.danh_muc dm ON dm.id = sp.danhmucid
        LEFT JOIN app.san_pham_meta meta ON meta.sanphamid = sp.id
        WHERE meta.sanphamid IS NULL
        ORDER BY sp.id ASC
        """
    )
    missing_products = cursor.fetchall()
    if not missing_products:
        return 0

    rows = [
        (
            pid,
            build_product_description(name, category, price),
            None,
            True,
        )
        for pid, name, category, price in missing_products
    ]
    execute_values(
        cursor,
        """
        INSERT INTO app.san_pham_meta (sanphamid, mota, hinhanh, needs_reindex)
        VALUES %s
        ON CONFLICT (sanphamid) DO NOTHING
        """,
        rows,
        page_size=200,
    )
    return len(rows)


def seed_rag_documents(cursor) -> int:
    """Insert default policy and FAQ documents if not already present."""
    created_count = 0
    for doc in DEFAULT_RAG_DOCUMENTS:
        cursor.execute(
            """
            INSERT INTO app.tai_lieu_rag (tieude, loai, noidung, trangthaiindex, is_active)
            SELECT %s, %s, %s, 'pending', TRUE
            WHERE NOT EXISTS (
                SELECT 1
                FROM app.tai_lieu_rag
                WHERE tieude = %s AND loai = %s
            )
            RETURNING id
            """,
            (doc["tieude"], doc["loai"], doc["noidung"], doc["tieude"], doc["loai"]),
        )
        if cursor.fetchone() is not None:
            created_count += 1
    return created_count


def run_seed(connection) -> SeedResult:
    """Execute all `app` schema seeders inside a single transaction."""
    admin_email = os.getenv("SEED_ADMIN_EMAIL", DEFAULT_ADMIN_EMAIL).strip() or DEFAULT_ADMIN_EMAIL
    admin_password, admin_pwd_generated = resolve_seed_password("SEED_ADMIN_PASSWORD")
    customer_password, customer_pwd_generated = resolve_seed_password("SEED_CUSTOMER_PASSWORD")

    admin_hash = PASSWORD_HASHER.hash(admin_password)
    customer_hash = PASSWORD_HASHER.hash(customer_password)

    with connection:
        with connection.cursor() as cursor:
            admin_created = seed_admin_account(
                cursor,
                email=admin_email,
                password_hash=admin_hash,
            )
            customers, customers_created = seed_demo_customers(
                cursor,
                password_hash=customer_hash,
            )
            addresses_created, order_meta_created = seed_customer_addresses_and_order_meta(
                cursor,
                customers,
            )
            product_meta_created = seed_product_meta(cursor)
            rag_docs_created = seed_rag_documents(cursor)

    return SeedResult(
        admin_created=admin_created,
        admin_email=admin_email,
        admin_generated_password=(
            admin_password if (admin_created and admin_pwd_generated) else None
        ),
        customers_created=customers_created,
        customer_emails=[item[1] for item in customers],
        customer_generated_password=(
            customer_password if (customers_created > 0 and customer_pwd_generated) else None
        ),
        addresses_created=addresses_created,
        order_meta_created=order_meta_created,
        product_meta_created=product_meta_created,
        rag_docs_created=rag_docs_created,
    )


def main() -> None:
    """CLI entrypoint for seeding `app` schema tables."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    load_dotenv()

    connection = psycopg2.connect(**get_db_config())
    try:
        result = run_seed(connection)
    finally:
        connection.close()

    LOGGER.info(
        "Seeded app schema: admin_created=%s (%s), customers_created=%d (%s), "
        "addresses_created=%d, order_meta_created=%d, product_meta_created=%d, rag_docs_created=%d",
        result.admin_created,
        result.admin_email,
        result.customers_created,
        ", ".join(result.customer_emails) or "none",
        result.addresses_created,
        result.order_meta_created,
        result.product_meta_created,
        result.rag_docs_created,
    )
    if result.admin_generated_password:
        LOGGER.info(
            "Generated temporary admin password for %s: %s",
            result.admin_email,
            result.admin_generated_password,
        )
    if result.customer_generated_password:
        LOGGER.info(
            "Generated temporary customer password for %s: %s",
            ", ".join(result.customer_emails),
            result.customer_generated_password,
        )


if __name__ == "__main__":
    main()
