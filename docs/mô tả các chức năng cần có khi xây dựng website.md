# Đặc tả chức năng tối thiểu: Website TMĐT tích hợp RAG và báo cáo đa tác tử

**Phiên bản 1.1** · 02/12/2026 · **Công nghệ chính:** Next.js · **Cơ sở dữ liệu:** PostgreSQL (13 bảng trong file mô tả schema)

---

## 1. Mục tiêu và phạm vi

Website gồm hai phần dùng chung một cơ sở dữ liệu:

- **Storefront (người dùng):** mua sắm cơ bản và chatbot hỏi đáp dùng pipeline RAG.
- **Admin:** quản trị vận hành và trang tạo báo cáo tự động dùng pipeline multi-agents (planner, analyst, writer, verifier).

**Nguyên tắc MVP:** mỗi chức năng phải thuộc một trong hai nhóm: (1) tạo ra dữ liệu đúng theo schema hiện có để báo cáo có ý nghĩa thật, hoặc (2) phục vụ trực tiếp RAG hoặc báo cáo. Những thứ khác (thanh toán thật, gửi email, đa ngôn ngữ, mobile app, phân tích traffic) nằm ngoài phạm vi.

**Vai trò người dùng:** Khách hàng (đã đăng nhập), Admin.

---

## 2. Kiến trúc tổng thể

- **Next.js (App Router, TypeScript):** giao diện, route handlers và Server Actions cho CRUD, checkout.
- **PostgreSQL:** 13 bảng nghiệp vụ hiện có, cộng một số bảng ứng dụng (xem mục 8) đặt trong schema riêng `app`.
- **AI service (FastAPI + LangGraph):** hai nhóm endpoint là chat RAG (stream) và tạo báo cáo (job nền, stream tiến trình). Next.js gọi service này từ phía server qua mạng nội bộ Docker (`http://ai-service:8000`) kèm header xác thực `X-Internal-API-Key`; trình duyệt không gọi trực tiếp.
- **Vector store cho RAG:** `Qdrant` đang dùng trong pipeline RAG hiện có.
- **Lưu trữ ảnh sản phẩm (P0):** dùng URL ảnh hoặc lưu file cục bộ gắn volume trong Docker (`/uploads/products/...`).
- **Thư viện gợi ý:** Tailwind + shadcn/ui, Auth.js, Drizzle hoặc Prisma, Zod, Recharts, react-markdown.

**Ranh giới bảo mật quan trọng:** agent Text-to-SQL kết nối bằng một role Postgres chỉ đọc (`SELECT`), chỉ được cấp quyền trên 13 bảng nghiệp vụ gốc, không thấy schema `app` (tài khoản, mật khẩu, địa chỉ giao hàng chi tiết hay lịch sử chat).

---

## 3. Chức năng phía người dùng (Storefront)

### 3.1 Duyệt và tìm sản phẩm

- **U1. Trang chủ:** danh mục, sản phẩm nổi bật hoặc mới, khuyến mãi đang hiệu lực (`ngaybatdau <= hôm nay <= ngayketthuc`).
- **U2. Danh sách sản phẩm:** lọc theo danh mục, khoảng giá, còn hàng; tìm theo tên; sắp xếp (giá, mới nhất, điểm đánh giá); phân trang. Chỉ hiển thị sản phẩm `active`.
- **U3. Chi tiết sản phẩm:** tên, giá bán, danh mục, mô tả, hình ảnh, tình trạng tồn kho (còn hàng, sắp hết, hết hàng), điểm đánh giá trung bình và danh sách đánh giá, nút thêm vào giỏ. Sản phẩm `inactive` hoặc `discontinued` hiện nhãn ngừng bán và không cho mua.

### 3.2 Tài khoản

- **U4. Đăng ký, đăng nhập, đăng xuất:** đăng ký gồm họ tên, email, số điện thoại, khu vực, mật khẩu. Tạo bản ghi `khach_hang` với `ngaydangky` là ngày hiện tại và `phankhuc` là `'New'`. Email không được trùng.
- **U5. Hồ sơ cá nhân:** xem và sửa họ tên, số điện thoại, khu vực, danh sách địa chỉ giao hàng.

### 3.3 Giỏ hàng và đặt hàng

- **U6. Giỏ hàng:** thêm, sửa số lượng, xóa; kiểm tra tồn kho khi thay đổi; lưu theo tài khoản (khách vãng lai dùng `localStorage` rồi gộp khi đăng nhập).
- **U7. Checkout:** chọn địa chỉ và khu vực; chọn nhà vận chuyển (`GHN`, `GHTK`, `Viettel Post`, `J&T`) kèm phí; nhập mã khuyến mãi (kiểm tra `makhuyenmai` và thời hạn hiệu lực; **quy ước MVP:** tối đa 1 mã/đơn, làm tròn `sotiengiam` về số nguyên VNĐ và đảm bảo `tongtien >= 0`); chọn phương thức thanh toán (`Tiền mặt`, `Chuyển khoản`, `Momo`, `VNPay`, `Thẻ tín dụng`, đều ở dạng mô phỏng); trang xác nhận đơn.
- **U8. Xử lý đặt hàng trong một transaction duy nhất:**
  - Khóa dòng tồn kho (`SELECT ... FOR UPDATE` hoặc cập nhật có điều kiện `UPDATE ton_kho SET soluongton = soluongton - $qty WHERE sanphamid = $id AND soluongton >= $qty`) để chống bán âm tồn kho khi nhiều người đặt cùng lúc; nếu hết hàng giữa chừng thì rollback toàn bộ và báo lỗi rõ ràng.
  - Tạo `don_hang` với trạng thái `'Đang xử lý'` (kèm `khuvucid`) và lưu địa chỉ giao hàng vào `app.don_hang_meta`.
  - Tạo `chi_tiet_don_hang` với `dongia` là giá bán tại thời điểm mua và `thanhtien = soluong * dongia`.
  - Tạo `don_hang_khuyen_mai` với `sotiengiam` là số tiền giảm thực tế.
  - Tạo `thanh_toan` với `loaigiaodich = 'Thanh toán'` (trạng thái `'Thành công'` cho phương thức online mô phỏng, `'Chờ xử lý'` cho tiền mặt).
  - Tạo `van_chuyen` với `ngaygiaodukien` và `phivanchuyen`.
  - Cập nhật `ton_kho.capnhatluc`.
- **Quy ước tổng tiền:** `don_hang.tongtien = tổng thanhtien - tổng sotiengiam`; phí vận chuyển lưu riêng ở `van_chuyen`. Cần khớp với cách dữ liệu seed đang tính để số liệu cũ và mới nhất quán trong báo cáo.

### 3.4 Sau khi mua

- **U9. Đơn hàng của tôi:** danh sách và chi tiết (sản phẩm, khuyến mãi, thanh toán, vận chuyển, trạng thái).
- **U10. Hủy đơn:** chỉ khi đơn ở trạng thái `'Đang xử lý'` hoặc `'Đã xác nhận'`; bắt buộc nhập `lydohuy`; thực hiện trong 1 transaction:
  - Đổi `don_hang.trangthai = 'Đã hủy'` và **đồng bộ `van_chuyen.trangthai = 'Đã hủy'`**.
  - Hoàn lại `ton_kho.soluongton`.
  - Nếu đã thanh toán `'Thành công'` thì tạo giao dịch `loaigiaodich = 'Hoàn tiền'` (mỗi sản phẩm một dòng, vì `sanphamid` chỉ có ở giao dịch hoàn tiền). **Quy ước tính tiền hoàn:** nếu đơn có khuyến mãi, phân bổ `sotiengiam` theo tỷ lệ `thanhtien` của từng dòng sản phẩm để tổng tiền hoàn bằng đúng `don_hang.tongtien`.
- **U11. Theo dõi vận chuyển:** nhà vận chuyển, ngày giao dự kiến, ngày giao thực tế, trạng thái.
- **U12. Đánh giá sản phẩm:** chỉ cho sản phẩm thuộc đơn `'Đã giao hàng'`; điểm 1 đến 5, bình luận không bắt buộc; mỗi cặp `(đơn, sản phẩm)` đánh giá một lần. Khi có đánh giá mới, đánh dấu cờ `needs_reindex = true` trong `app.san_pham_meta` để Admin cập nhật tóm tắt đánh giá theo đợt ở A9 (không gọi LLM ngay lúc user gửi đánh giá).

### 3.5 Chatbot hỏi đáp RAG

- **U13. Widget chat nổi trên mọi trang:** trả lời dạng stream (SSE), giữ lịch sử theo phiên, câu hỏi gợi ý, nút xóa hội thoại, phản hồi hữu ích hoặc không hữu ích.
- **U14. Nguồn tri thức được lập chỉ mục:** (a) mô tả và thuộc tính sản phẩm, danh mục; (b) chính sách đổi trả, hủy đơn, vận chuyển, thanh toán, khuyến mãi; (c) FAQ; (d) tóm tắt đánh giá của từng sản phẩm.
- **U15. Dữ liệu động không nằm trong vector index:** giá, tồn kho, khuyến mãi còn hiệu lực được lấy trực tiếp từ DB qua tool để không bao giờ lỗi thời. Dữ liệu cá nhân (đơn hàng của tôi, tình trạng giao hàng) chỉ trả lời khi đã đăng nhập, `customer_id` lấy từ session ở phía server, không để LLM tự truyền tham số này.
- **U16. Chất lượng và an toàn câu trả lời:** kèm trích dẫn nguồn (liên kết sản phẩm hoặc mục chính sách); nói rõ khi không có thông tin thay vì bịa; từ chối câu hỏi ngoài phạm vi cửa hàng; giới hạn tốc độ theo người dùng hoặc IP; chống prompt injection cơ bản (nội dung tài liệu và đánh giá chỉ là dữ liệu, không phải chỉ thị).
- **U17. Thẻ sản phẩm trong câu trả lời (ưu tiên P1):** khi chatbot nhắc sản phẩm, hiển thị thẻ có giá, tồn kho và nút xem chi tiết.

---

## 4. Chức năng phía Admin

- **A1. Đăng nhập admin và phân quyền:** vai trò `admin`, kiểm tra quyền ở middleware cho toàn bộ route `/admin` và API tương ứng.
- **A2. Dashboard KPI (tính bằng SQL cố định, không qua AI):** doanh thu (loại đơn `'Đã hủy'`), số đơn, giá trị đơn trung bình, khách mới, tỷ lệ hủy, tỷ lệ giao đúng hạn (`ngaygiaothucte <= ngaygiaodukien`), tỷ lệ hoàn tiền (theo `loaigiaodich = 'Hoàn tiền'`), điểm đánh giá trung bình. Biểu đồ doanh thu theo thời gian, top sản phẩm, doanh thu theo khu vực. Bộ lọc khoảng thời gian.
- **A3. Quản lý sản phẩm và danh mục:** thêm, sửa, đổi `trangthai` (không xóa cứng sản phẩm đã có đơn). Khi thêm sản phẩm mới, **tự động khởi tạo 1 dòng trong `ton_kho` với `soluongton = 0`**. Xem tồn kho, cảnh báo tồn thấp.
- **A4. Nhập kho:** tạo `phieu_nhap` (nhà cung cấp, số lượng, đơn giá nhập, ngày nhập), tự cộng vào `ton_kho` và cập nhật `san_pham.gianhap` theo `dongianhap` mới nhất.
- **A5. Quản lý đơn hàng:** danh sách có lọc theo trạng thái, ngày, khu vực; xem chi tiết; chuyển trạng thái theo luồng hợp lệ `'Đang xử lý' → 'Đã xác nhận' → 'Đang giao hàng' → 'Đã giao hàng'`; hủy kèm lý do (theo đúng quy tắc U10). Khi chuyển trạng thái phải đồng bộ `van_chuyen` (ghi `ngaygiaothucte` khi đã giao), `thanh_toan` (tiền mặt chuyển `'Thành công'` khi giao), và **cập nhật tự động `khach_hang.phankhuc`** dựa trên tổng chi tiêu các đơn `'Đã giao hàng'` (ví dụ: Silver, Gold, Platinum, VIP).
- **A6. Quản lý khách hàng:** danh sách, lọc theo `phankhuc` và khu vực, xem lịch sử đơn của từng khách, cho phép Admin điều chỉnh `phankhuc` thủ công khi cần.
- **A7. Quản lý khuyến mãi:** thêm, sửa `makhuyenmai`, mô tả, phần trăm giảm (0 đến 100), ngày bắt đầu và kết thúc.
- **A8. Quản lý đánh giá:** danh sách, lọc theo điểm (đặc biệt điểm thấp thiếu bình luận).
- **A9. Quản lý tri thức RAG:** tải lên và sửa tài liệu chính sách, FAQ; xem trạng thái lập chỉ mục; nút lập chỉ mục lại (gọi `/internal/v1/rag/reindex`); tự động đánh dấu `needs_reindex` khi sản phẩm hoặc đánh giá thay đổi; xem nhật ký hội thoại và phản hồi (mức cơ bản).
- **A10. Báo cáo tự động (chức năng lõi):** mô tả chi tiết ở mục 5.

---

## 5. Báo cáo tự động bằng multi-agents trong Admin

- **R1. Form tạo báo cáo:** ô nhập yêu cầu tiếng Việt tự do; các mẫu nhanh (doanh thu theo tháng, hiệu suất vận chuyển, tồn kho và nhập hàng, phân khúc khách hàng, hủy đơn và hoàn tiền, hiệu quả khuyến mãi); chọn khoảng thời gian; nút tạo.
- **R2. Theo dõi tiến trình & Khôi phục kết nối:** báo cáo chạy dưới dạng job nền. Giao diện hiển thị từng bước (Planner lập kế hoạch, sinh và kiểm tra SQL rồi thực thi, Analyst rút ra số liệu và nhận định, Writer viết bản nháp, Verifier đối chiếu số liệu) bằng SSE, hỗ trợ hiển thị **vòng lặp tự sửa (`iteration`)** nếu Verifier yêu cầu Writer chỉnh sửa.
  - **Reconnect khi F5:** nếu Admin tải lại trang giữa chừng, frontend đọc trạng thái từ `app.bao_cao` và nối lại luồng SSE từ snapshot gần nhất.
  - **Hủy job thực sự:** nút hủy đặt cờ hủy (`cancelled`) trong DB/Redis để LangGraph kiểm tra giữa các node và dừng thực thi, tránh tốn token chạy ngầm.
- **R3. Xem kết quả:** nội dung Markdown có tiêu đề, thẻ KPI, bảng, biểu đồ (`line`, `bar`, `pie`) dựng bằng Recharts từ JSON có cấu trúc chặt (xem Mục 12); khối mở rộng `'Truy vấn SQL đã dùng'`; huy hiệu trạng thái xác minh (`verified`, `warning`, `failed` kèm danh sách số liệu không khớp); ghi chú giới hạn dữ liệu.
- **R4. Từ chối có lý do:** hiển thị rõ khi yêu cầu không làm được (ví dụ cần traffic hoặc tỷ lệ chuyển đổi từ traffic, cần ROI khuyến mãi khi chưa có công thức và dữ liệu, cần COGS chính xác từng đơn, hoặc nằm ngoài phạm vi ngày của dữ liệu) kèm gợi ý các câu hỏi thay thế khả thi.
- **R5. Hiển thị phạm vi dữ liệu:** form và trang kết quả cho biết khoảng `ngaydat` nhỏ nhất và lớn nhất hiện có trong DB (lấy động bằng truy vấn, không ghi cứng). Đoạn "phạm vi dữ liệu" trong prompt schema của agent cũng được sinh động từ DB.
- **R6. Lịch sử báo cáo:** danh sách, tìm kiếm, mở lại (đọc trực tiếp JSONB từ `app.bao_cao` không cần gọi FastAPI), chạy lại với cùng yêu cầu, xóa.
- **R7. Xuất báo cáo:** Markdown, CSV cho từng bảng dữ liệu, và **PDF** (dùng `window.print()` kết hợp CSS `@media print` để giữ nguyên font tiếng Việt và biểu đồ SVG của Recharts, hoặc Playwright headless nếu cần tải file từ server).
- **R8. Phản hồi chất lượng:** hữu ích hoặc không hữu ích kèm ghi chú, lưu lại để đánh giá pipeline.
- **R9 (P2).** Lên lịch báo cáo định kỳ (tuần, tháng) và duyệt SQL thủ công trước khi chạy (human-in-the-loop).

---

## 6. Sơ đồ trang (route map)

| Route                                                         | Vai trò            | Mô tả                          |
| :------------------------------------------------------------ | :----------------- | :----------------------------- |
| `/`                                                           | Mọi người          | Trang chủ                      |
| `/products`, `/products/[id]`                                 | Mọi người          | Danh sách và chi tiết sản phẩm |
| `/login`, `/register`                                         | Đăng nhập, đăng ký |
| `/cart`, `/checkout`                                          | Khách hàng         | Giỏ hàng, thanh toán           |
| `/account`, `/account/orders`, `/account/orders/[id]`         | Khách hàng         | Hồ sơ, đơn hàng, chi tiết đơn  |
| `/admin`                                                      | Admin              | Dashboard KPI                  |
| `/admin/products`, `/admin/inventory`                         | Admin              | Sản phẩm, tồn kho, phiếu nhập  |
| `/admin/orders`, `/admin/customers`                           | Admin              | Đơn hàng, khách hàng           |
| `/admin/promotions`, `/admin/reviews`                         | Admin              | Khuyến mãi, đánh giá           |
| `/admin/knowledge`                                            | Admin              | Tri thức RAG                   |
| `/admin/reports`, `/admin/reports/new`, `/admin/reports/[id]` | Admin              | Lịch sử, tạo mới, xem báo cáo  |

_Chatbot là widget toàn cục nên không có route riêng._

---

## 7. API nội bộ tối thiểu (Next.js)

- **Xác thực:** đăng ký, đăng nhập, đăng xuất, lấy phiên hiện tại.
- **Cửa hàng:** danh sách sản phẩm (lọc, sắp xếp, phân trang), chi tiết sản phẩm, kiểm tra mã khuyến mãi, tạo đơn, hủy đơn, gửi đánh giá.
- **Chat:** gửi tin nhắn (proxy SSE từ FastAPI), lấy lịch sử phiên, gửi phản hồi.
- **Admin CRUD:** sản phẩm, phiếu nhập, đơn hàng (đổi trạng thái), khuyến mãi, tài liệu RAG, kích hoạt lập chỉ mục.
- **Báo cáo:** tạo job, proxy stream tiến trình, lấy kết quả, danh sách, chạy lại, hủy, xuất file.
- **Dashboard:** các endpoint KPI nhận khoảng thời gian.

_Mọi endpoint kiểm tra đầu vào bằng Zod và kiểm tra quyền ở server._

---

## 8. Bảng cần bổ sung ngoài 13 bảng gốc (Schema `app`)

Toàn bộ bảng ứng dụng được đặt trong schema `app` và **không cấp quyền cho role chỉ đọc của agent Text-to-SQL** để giữ 13 bảng gốc sạch sẽ và tránh lộ dữ liệu cá nhân (PII).

| Bảng (`app.*`)                    | Mục đích                                      | Cột chính                                                                                                                                                                                          |
| :-------------------------------- | :-------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tai_khoan`                       | Đăng nhập, phân quyền                         | `id`, `khachhangid` (null với admin), `email`, `matkhaubam`, `vaitro` (`customer`, `admin`), `taoluc`                                                                                              |
| `dia_chi`                         | Địa chỉ giao hàng                             | `id`, `khachhangid`, `nguoinhan`, `sodienthoai`, `diachi`, `khuvucid`                                                                                                                              |
| `don_hang_meta`                   | Lưu địa chỉ giao tại thời điểm đặt (tách PII) | `donhangid` (PK), `diachigiaohang`                                                                                                                                                                 |
| `san_pham_meta`                   | Hiển thị & nguồn cho RAG                      | `sanphamid` (PK), `mota`, `hinhanh`, `needs_reindex` (bool), `capnhatluc`                                                                                                                          |
| `gio_hang`, `gio_hang_chi_tiet`   | Giỏ hàng theo tài khoản                       | `khachhangid`, `sanphamid`, `soluong`                                                                                                                                                              |
| `tai_lieu_rag`                    | Chính sách, FAQ                               | `id`, `tieude`, `loai`, `noidung`, `trangthaiindex`, `capnhatluc`                                                                                                                                  |
| `hoi_thoai_chat`, `tin_nhan_chat` | Lịch sử và phản hồi chatbot                   | phiên, `khachhangid` (null nếu vãng lai), vai trò, nội dung, nguồn trích dẫn (`JSONB`), phản hồi                                                                                                   |
| `bao_cao`                         | Lưu báo cáo & trạng thái job                  | `id`, `adminid`, `yeucau`, `trangthai` (`queued`, `running`, `done`, `failed`, `refused`, `cancelled`), `noidung` (`JSONB`), `nhatky_sql` (`JSONB`), `xacminh` (`JSONB`), `taoluc`, `hoanthanhluc` |

**Seed tài khoản demo:** Cần có script seed sẵn trong `app.tai_khoan` gồm 1 tài khoản `admin` và 1–2 tài khoản `customer` liên kết trực tiếp với các `khachhangid` đã có sẵn lịch sử đơn hàng trong DB seed để kiểm thử ngay U9, U15 và kịch bản demo.

---

## 9. Yêu cầu phi chức năng tối thiểu

- **Bảo mật:** băm mật khẩu (`argon2` hoặc `bcrypt`); cookie phiên `httpOnly`; chống CSRF; kiểm tra quyền ở server cho mọi thao tác admin; không đưa khóa API LLM xuống trình duyệt; xác thực giao tiếp nội bộ Next.js ↔ FastAPI bằng `X-Internal-API-Key`.
- **An toàn Text-to-SQL:** role Postgres chỉ đọc (`SELECT`) trên 13 bảng gốc; bộ kiểm tra chỉ cho phép một câu `SELECT`; tự động giới hạn số dòng (`LIMIT`); timeout cho mỗi truy vấn; ghi log mọi câu SQL được chạy.
- **An toàn RAG:** truy vấn dữ liệu cá nhân luôn gắn `customer_id` từ session; giới hạn tốc độ; không trả về nội dung tài liệu nội bộ chưa công khai.
- **Hiệu năng & Streaming:** phân trang mọi danh sách; index DB cho các cột lọc thường dùng (`ngaydat`, `trangthai`, `khachhangid`, `sanphamid`); tắt buffering cho các Route Handler proxy SSE (`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`).
- **Giao diện:** responsive, toàn bộ tiếng Việt, tiền tệ định dạng VNĐ (`Intl.NumberFormat('vi-VN')`), có trạng thái loading, lỗi và rỗng.
- **Vận hành:** Docker Compose gồm `nextjs`, `postgres`, `ai-service`, `vector store`; cấu hình qua biến môi trường; log lỗi có cấu trúc.

---

## 10. Thứ tự ưu tiên

- **P0 (bắt buộc để demo end-to-end):** U2 đến U4, U6 đến U10, U13 đến U16, A1, A2, A5, A9 (tối thiểu), R1 đến R4, R6.
- **P1:** U5, U11, U12, U17, A3, A4, A6 đến A8, R5, R7, R8.
- **P2:** R9, nhật ký audit, giao diện sáng tối, nhiều ngôn ngữ.
- **Ngoài phạm vi:** cổng thanh toán thật, gửi email hoặc SMS, theo dõi lưu lượng truy cập, ứng dụng di động, ROI khuyến mãi (chưa có định nghĩa và dữ liệu).

---

## 11. Tiêu chí hoàn thành (kịch bản demo)

1. Khách đăng ký, thêm sản phẩm vào giỏ, áp mã khuyến mãi, đặt hàng. Trong DB xuất hiện đủ bản ghi ở `don_hang`, `chi_tiet_don_hang`, `don_hang_khuyen_mai`, `thanh_toan`, `van_chuyen`, `app.don_hang_meta` và `ton_kho` giảm đúng số lượng.
2. Khách hỏi chatbot về chính sách đổi trả (có trích dẫn), về giá và tồn kho hiện tại (khớp DB), và về đơn của chính mình (chỉ thấy đơn của mình). Câu hỏi ngoài phạm vi bị từ chối lịch sự.
3. Admin chuyển đơn đó qua các trạng thái đến `'Đã giao hàng'`. Dashboard KPI cập nhật tương ứng.
4. Admin tạo báo cáo doanh thu theo tháng: xem được tiến trình từng agent, kết quả có biểu đồ, SQL và trạng thái xác minh. Các số liệu chính khớp với dashboard KPI cùng kỳ.
5. Admin yêu cầu báo cáo về traffic hoặc ROI khuyến mãi: hệ thống từ chối kèm lý do rõ ràng, không bịa số liệu.

---

## 12. Hợp đồng dữ liệu API (Next.js ↔ FastAPI)

### 12.1 Quy ước chung

- **Headers bắt buộc:** `X-Internal-API-Key`, `X-Request-Id` (UUID), `Content-Type: application/json`.
- **Định dạng lỗi chuẩn (4xx/5xx):**

```json
{
  "error": {
    "code": "INVALID_INPUT | UNAUTHORIZED | RATE_LIMITED | JOB_NOT_FOUND | INTERNAL_ERROR",
    "message": "Thông báo lỗi tiếng Việt thân thiện cho giao diện",
    "details": {}
  }
}
```

### 12.2 Luồng Chatbot RAG

**1) Chat Stream — `POST /internal/v1/rag/chat/stream`**

_Request:_

```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "message": "Đơn hàng gần nhất của tôi giao tới đâu rồi? Và áo khoác kaki còn hàng không?",
  "customer_id": 42,
  "history": [
    { "role": "user", "content": "Chính sách đổi trả thế nào?" },
    {
      "role": "assistant",
      "content": "Bạn có thể đổi trả trong vòng 7 ngày..."
    }
  ]
}
```

_Response (SSE — `text/event-stream`):_

```text
event: token
data: {"delta": "Đơn hàng #1024 của bạn hiện đang ở trạng thái **Đang giao hàng**."}

event: citations
data: {
  "items": [
    { "source_type": "policy | faq | product | review_summary | db_tool", "id": "policy_return_01", "title": "Chính sách đổi trả hàng", "url": "/policies/doi-tra" }
  ]
}

event: products
data: {
  "items": [
    { "id": 15, "name": "Áo khoác kaki nam", "price": 450000, "stock_status": "in_stock | low_stock | out_of_stock", "stock_quantity": 12, "image_url": "/uploads/products/15.jpg", "url": "/products/15" }
  ]
}

event: done
data: {"message_id": "msg_9a8b7c", "refused": false, "latency_ms": 1420}
```

_(Nếu lỗi giữa chừng, gửi `event: error` với `{"code": "...", "message": "..."}`)._

**2) Lập chỉ mục lại — `POST /internal/v1/rag/reindex`**

- _Request:_ `{"scope": "all | products | policies | reviews", "target_ids": [15, 16]}`
- _Response (`202 Accepted`):_ `{"task_id": "idx_20261202_001", "status": "queued", "scope": "products"}`

### 12.3 Luồng Báo cáo Multi-Agents

| Method | Endpoint                                    | Mục đích                                                   |
| :----- | :------------------------------------------ | :--------------------------------------------------------- |
| `POST` | `/internal/v1/reports/jobs`                 | Tạo job mới, trả về `job_id` ngay lập tức (`202 Accepted`) |
| `GET`  | `/internal/v1/reports/jobs/{job_id}/stream` | Stream tiến trình từng agent bằng SSE (hỗ trợ reconnect)   |
| `GET`  | `/internal/v1/reports/jobs/{job_id}`        | Lấy trạng thái hiện tại + toàn bộ JSON báo cáo             |
| `POST` | `/internal/v1/reports/jobs/{job_id}/cancel` | Đặt cờ hủy job để LangGraph dừng giữa các node             |

**1) Tạo job — `POST /internal/v1/reports/jobs`**

```json
{
  "report_id": "rpt_8812",
  "admin_id": 1,
  "prompt": "Báo cáo doanh thu theo tháng và tỷ lệ giao hàng đúng hạn trong quý 3/2026",
  "template_id": "monthly_revenue | shipping_perf | inventory | customer_segment | refund_cancel | promo_effect | null",
  "date_range": { "start_date": "2026-07-01", "end_date": "2026-09-30" }
}
```

**2) Stream tiến trình — `GET /internal/v1/reports/jobs/{job_id}/stream`**

```text
event: step
data: {
  "node": "planner | sql_generator | sql_executor | analyst | writer | verifier",
  "status": "running | completed | retrying | failed",
  "iteration": 1,
  "message": "Verifier đang đối chiếu 4 chỉ số với kết quả SQL...",
  "timestamp": "2026-12-02T09:05:12+07:00"
}

event: finished
data: {"job_id": "job_9f12a3", "status": "done | refused | failed | cancelled"}
```

**3) Kết quả báo cáo chuẩn — `GET /internal/v1/reports/jobs/{job_id}`**

```json
{
  "job_id": "job_9f12a3",
  "report_id": "rpt_8812",
  "status": "done",
  "data_coverage": {
    "min_order_date": "2025-11-13",
    "max_order_date": "2026-12-01"
  },
  "refusal": null,
  "report": {
    "title": "Báo cáo Doanh thu và Hiệu suất Vận chuyển Quý 3/2026",
    "executive_summary": "Tổng doanh thu đạt 1,45 tỷ VNĐ (không tính đơn đã hủy), tỷ lệ giao đúng hạn đạt 91,4%.",
    "kpis": [
      {
        "label": "Tổng doanh thu",
        "value": 1450000000,
        "format": "currency_vnd | number | percent | rating",
        "delta_percent": 12.5,
        "note": "Loại trừ đơn Đã hủy"
      }
    ],
    "sections": [
      {
        "id": "sec_revenue",
        "heading": "1. Biến động doanh thu theo tháng",
        "markdown": "Doanh thu tháng 8 tăng mạnh nhờ chiến dịch khuyến mãi...",
        "tables": [
          {
            "title": "Chi tiết doanh thu theo tháng",
            "columns": [
              { "key": "month", "label": "Tháng", "format": "text" },
              {
                "key": "revenue",
                "label": "Doanh thu",
                "format": "currency_vnd"
              }
            ],
            "rows": [{ "month": "2026-07", "revenue": 420000000 }]
          }
        ],
        "charts": [
          {
            "type": "bar | line | pie",
            "title": "Doanh thu theo tháng (VNĐ)",
            "x_key": "month",
            "series": [
              {
                "key": "revenue",
                "label": "Doanh thu",
                "format": "currency_vnd"
              }
            ],
            "data": [{ "month": "2026-07", "revenue": 420000000 }]
          }
        ]
      }
    ],
    "limitations": [
      "Không tính được COGS chính xác từng đơn do schema không liên kết lô nhập hàng."
    ]
  },
  "sql_logs": [
    {
      "step_name": "monthly_revenue",
      "purpose": "Tính doanh thu theo tháng",
      "sql": "SELECT ...",
      "row_count": 3,
      "execution_ms": 18
    }
  ],
  "verification": {
    "status": "verified | warning | failed",
    "iterations": 1,
    "issues": []
  },
  "created_at": "2026-12-02T09:05:00+07:00",
  "completed_at": "2026-12-02T09:05:34+07:00"
}
```

**4) Trường hợp từ chối có lý do (`status: "refused"`):**

```json
{
  "job_id": "job_7c21b0",
  "report_id": "rpt_8813",
  "status": "refused",
  "data_coverage": {
    "min_order_date": "2025-11-13",
    "max_order_date": "2026-12-01"
  },
  "refusal": {
    "reason_code": "MISSING_TRAFFIC_DATA | MISSING_ROI_DEFINITION | MISSING_COGS_LINK | OUT_OF_DATE_RANGE",
    "message": "Không thể tính ROI khuyến mãi vì DB chỉ lưu sotiengiam, chưa có chi phí chiến dịch và công thức quy đổi.",
    "suggested_alternatives": [
      "Thống kê tổng số tiền giảm giá (sotiengiam) và số lượt sử dụng theo từng mã khuyến mãi"
    ]
  },
  "report": null,
  "sql_logs": [],
  "verification": null
}
```
