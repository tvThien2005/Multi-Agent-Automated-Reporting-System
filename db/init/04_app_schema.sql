-- =============================================================================
-- APPLICATION SCHEMA (`app`) — Bổ sung cho Website TMĐT & RAG & Báo cáo
-- Tách biệt hoàn toàn khỏi 13 bảng nghiệp vụ gốc trong schema `public`.
-- Role `vietreport_reader` (dùng cho SQL Agent) KHÔNG có quyền trên schema này.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS app;

-- =============================================================================
-- 1. TÀI KHOẢN & ĐỊA CHỈ NGƯỜI DÙNG
-- =============================================================================

CREATE TABLE IF NOT EXISTS app.tai_khoan (
    id SERIAL PRIMARY KEY,
    khachhangid INT UNIQUE REFERENCES public.khach_hang(id) ON DELETE SET NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    matkhaubam TEXT NOT NULL,
    hoten VARCHAR(200),
    vaitro VARCHAR(20) NOT NULL CHECK (vaitro IN ('customer', 'admin')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE app.tai_khoan IS 'Tài khoản đăng nhập website (khách hàng và admin), tách PII khỏi bảng public.khach_hang.';

CREATE TABLE IF NOT EXISTS app.dia_chi (
    id SERIAL PRIMARY KEY,
    khachhangid INT NOT NULL REFERENCES public.khach_hang(id) ON DELETE CASCADE,
    nguoinhan VARCHAR(200) NOT NULL,
    sodienthoai VARCHAR(20) NOT NULL,
    diachi TEXT NOT NULL,
    khuvucid INT REFERENCES public.khu_vuc(id),
    mac_dinh BOOLEAN NOT NULL DEFAULT FALSE,
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE app.dia_chi IS 'Sổ địa chỉ giao hàng của khách hàng; hỗ trợ chọn nhanh địa chỉ mặc định khi checkout.';

-- =============================================================================
-- 2. METADATA ĐƠN HÀNG & SẢN PHẨM
-- =============================================================================

CREATE TABLE IF NOT EXISTS app.don_hang_meta (
    donhangid INT PRIMARY KEY REFERENCES public.don_hang(id) ON DELETE CASCADE,
    diachigiaohang TEXT NOT NULL,
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE app.don_hang_meta IS 'Lưu snapshot địa chỉ giao hàng tại thời điểm đặt đơn, tách PII khỏi public.don_hang.';

CREATE TABLE IF NOT EXISTS app.san_pham_meta (
    sanphamid INT PRIMARY KEY REFERENCES public.san_pham(id) ON DELETE CASCADE,
    mota TEXT,
    hinhanh TEXT,
    needs_reindex BOOLEAN NOT NULL DEFAULT FALSE,
    capnhatluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE app.san_pham_meta IS 'Mô tả, ảnh hiển thị sản phẩm và cờ đánh dấu cần lập chỉ mục lại cho RAG.';

-- =============================================================================
-- 3. GIỎ HÀNG THEO TÀI KHOẢN
-- =============================================================================

CREATE TABLE IF NOT EXISTS app.gio_hang (
    id SERIAL PRIMARY KEY,
    khachhangid INT NOT NULL UNIQUE REFERENCES public.khach_hang(id) ON DELETE CASCADE,
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    capnhatluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app.gio_hang_chi_tiet (
    id BIGSERIAL PRIMARY KEY,
    giohangid INT NOT NULL REFERENCES app.gio_hang(id) ON DELETE CASCADE,
    sanphamid INT NOT NULL REFERENCES public.san_pham(id) ON DELETE CASCADE,
    soluong INT NOT NULL CHECK (soluong > 0),
    capnhatluc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_gio_hang_chi_tiet UNIQUE (giohangid, sanphamid)
);

-- =============================================================================
-- 4. TRI THỨC & HỘI THOẠI CHATBOT RAG
-- =============================================================================

CREATE TABLE IF NOT EXISTS app.tai_lieu_rag (
    id SERIAL PRIMARY KEY,
    tieude VARCHAR(255) NOT NULL,
    loai VARCHAR(30) NOT NULL CHECK (loai IN ('policy', 'faq')),
    noidung TEXT NOT NULL,
    trangthaiindex VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (trangthaiindex IN ('pending', 'indexed', 'failed')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    capnhatluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE app.tai_lieu_rag IS 'Tài liệu chính sách và FAQ phục vụ lập chỉ mục cho chatbot RAG.';

CREATE TABLE IF NOT EXISTS app.hoi_thoai_chat (
    id VARCHAR(64) PRIMARY KEY,
    khachhangid INT REFERENCES public.khach_hang(id) ON DELETE SET NULL,
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    capnhatluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app.tin_nhan_chat (
    id BIGSERIAL PRIMARY KEY,
    hoithoaiid VARCHAR(64) NOT NULL REFERENCES app.hoi_thoai_chat(id) ON DELETE CASCADE,
    vaitro VARCHAR(20) NOT NULL CHECK (vaitro IN ('user', 'assistant')),
    noidung TEXT NOT NULL,
    trichdan JSONB NOT NULL DEFAULT '[]'::jsonb,
    phanhoi VARCHAR(20) CHECK (phanhoi IN ('helpful', 'not_helpful')),
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- =============================================================================
-- 5. BÁO CÁO TỰ ĐỘNG MULTI-AGENTS
-- =============================================================================

CREATE TABLE IF NOT EXISTS app.bao_cao (
    id VARCHAR(64) PRIMARY KEY,
    job_id VARCHAR(64) NOT NULL UNIQUE,
    adminid INT REFERENCES app.tai_khoan(id) ON DELETE SET NULL,
    yeucau TEXT NOT NULL,
    template_id VARCHAR(64),
    date_range JSONB,
    trangthai VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (trangthai IN ('queued', 'running', 'done', 'failed', 'refused', 'cancelled')),
    steps_log JSONB NOT NULL DEFAULT '[]'::jsonb,
    noidung JSONB,
    refusal JSONB,
    nhatky_sql JSONB NOT NULL DEFAULT '[]'::jsonb,
    xacminh JSONB,
    feedback JSONB,
    data_coverage JSONB,
    taoluc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    hoanthanhluc TIMESTAMPTZ
);

COMMENT ON TABLE app.bao_cao IS 'Lưu trạng thái job SSE, log bước chạy, kết quả JSONB, lý do từ chối và phản hồi báo cáo.';

-- =============================================================================
-- 6. INDEXES
-- =============================================================================

CREATE INDEX IF NOT EXISTS idx_app_tai_khoan_vaitro ON app.tai_khoan(vaitro);
CREATE INDEX IF NOT EXISTS idx_app_dia_chi_khachhangid ON app.dia_chi(khachhangid);
CREATE INDEX IF NOT EXISTS idx_app_san_pham_meta_needs_reindex
    ON app.san_pham_meta(needs_reindex) WHERE needs_reindex = TRUE;
CREATE INDEX IF NOT EXISTS idx_app_gio_hang_chi_tiet_sanphamid ON app.gio_hang_chi_tiet(sanphamid);
CREATE INDEX IF NOT EXISTS idx_app_tai_lieu_rag_loai_trangthai
    ON app.tai_lieu_rag(loai, trangthaiindex);
CREATE INDEX IF NOT EXISTS idx_app_hoi_thoai_chat_khachhangid ON app.hoi_thoai_chat(khachhangid);
CREATE INDEX IF NOT EXISTS idx_app_tin_nhan_chat_hoithoaiid ON app.tin_nhan_chat(hoithoaiid, taoluc);
CREATE INDEX IF NOT EXISTS idx_app_bao_cao_adminid ON app.bao_cao(adminid);
CREATE INDEX IF NOT EXISTS idx_app_bao_cao_trangthai_taoluc
    ON app.bao_cao(trangthai, taoluc DESC);

-- =============================================================================
-- 7. BẢO MẬT PHÂN QUYỀN (CHẶN ROLE READ-ONLY CỦA SQL AGENT)
-- =============================================================================

REVOKE ALL ON SCHEMA app FROM PUBLIC, vietreport_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA app FROM PUBLIC, vietreport_reader;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM PUBLIC, vietreport_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA app REVOKE ALL ON TABLES FROM PUBLIC, vietreport_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA app REVOKE ALL ON SEQUENCES FROM PUBLIC, vietreport_reader;
