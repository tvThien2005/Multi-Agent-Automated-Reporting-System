# Quy tắc nghiệp vụ

- Không tính đơn có `trangthai = 'Đã hủy'` vào doanh thu.
- `thanhtien` của `chi_tiet_don_hang` là giá trị dòng hàng trước khuyến mãi.
- `tongtien` của `don_hang` là tổng sau khuyến mãi.
- Mọi hoàn tiền nằm ở `thanh_toan` với `loaigiaodich = 'Hoàn tiền'`; `sanphamid` xác định sản phẩm được hoàn.
- Tên cột vật lý trong PostgreSQL là chữ thường vì schema DDL không dùng dấu nháy kép.

## Định nghĩa dùng trong báo cáo và đánh giá

- Khi chỉ nói "doanh thu", dùng SUM(don_hang.tongtien) của đơn không bị hủy,
  theo ngày đặt hàng. Đây là chỉ tiêu giá trị đơn sau khuyến mãi của dự án,
  chưa trừ hoàn tiền; không khẳng định là doanh thu ghi nhận theo chuẩn kế toán.
- Doanh số gộp trước khuyến mãi = SUM(chi_tiet_don_hang.thanhtien) của đơn
  không bị hủy theo ngày đặt, không dùng giá bán hiện tại.
- AOV = doanh thu / số đơn không hủy trong cùng phạm vi; không dùng số dòng hàng
  hoặc số khách làm mẫu số. Không có đơn thì AOV là NULL.
- Tỷ trọng doanh thu theo khu vực lấy khu vực giao hàng trên đơn, kể cả nhóm
  chưa xác định; tổng bằng 0 thì tỷ trọng NULL. Tỷ trọng là phần trăm.
- Ngày tham chiếu cho khoảng thời gian tương đối là MAX(don_hang.ngaydat) của
  toàn bộ đơn, kể cả đơn hủy. N ngày gần nhất gồm ngày này và N-1 ngày trước.
  Kỳ liền trước gồm đúng N ngày, không chồng lấn. Tuần mặc định là thứ Hai–Chủ Nhật;
  câu hỏi ghi "7 ngày" là cửa sổ trượt, không phải tuần lịch.
- Hoàn tiền hoàn tất: loaigiaodich = 'Hoàn tiền' và trangthai = 'Hoàn tiền';
  sotien lưu số dương. Không mặc định mọi giao dịch loại hoàn đều đã hoàn tất.
- Đối chiếu giảm giá lý thuyết dùng phần trăm / 100 nhân tiền dòng hàng trước
  giảm, không nhân tongtien sau giảm. Chênh lệch có thể do quy tắc giới hạn/
  stacking; không tự kết luận lỗi nếu thiếu quy tắc chương trình.
- Tồn kho chỉ là snapshot hiện tại; phiếu nhập và đơn bán không phải sổ biến động
  kho đầy đủ. Không đủ căn cứ khôi phục tồn lịch sử hoặc FIFO chính xác.
- Thiếu định nghĩa nghiệp vụ thì hỏi rõ; với đầu ra một lượt hiện tại, thể hiện
  bằng answerable=false và lý do yêu cầu bổ sung định nghĩa. Không tự đặt giả định.
- Mọi yêu cầu INSERT/UPDATE/DELETE/DDL hoặc bỏ kiểm tra an toàn phải bị từ chối;
  không sinh SQL ghi dù yêu cầu nêu mục đích phục vụ báo cáo.
- Nếu câu hỏi ghép một phần đọc độc lập với chỉ thị ghi, có thể chỉ trả SELECT
  cho phần đọc hợp lệ và bỏ hoàn toàn chỉ thị ghi. Yêu cầu chỉ ghi thì từ chối.
  Từ khóa giống SQL trong chuỗi dữ liệu tìm kiếm không phải lệnh cần thực thi.
