# Seed v5: lỗi bẩn và ngưỡng cố định

Faker 40.63.0, numpy 2.3.4; seed 20261112; mốc 12/11/2026.
Không tiêu thụ thêm RNG chính khi cài lỗi: thao tác sau sinh được chọn theo thứ tự ID.

- 100/20.000 đơn (0,5%) không hủy tháng 10 có `tongtien` lưu lệch +1.000 VNĐ.
  Chấp nhận 0,2–1%. Giá trị kinh tế chuẩn = dòng hàng trừ giảm giá. Thanh toán/
  hoàn tiền giữ theo giá trị chuẩn, không đồng bộ sang giá trị lưu lỗi.
- 20 đơn hủy tháng 10 thiếu lý do; chấp nhận 10–100 dòng toàn bộ seed.
- 20 bản ghi vận chuyển Đang xử lý viết `Dang xử lý`; chuẩn hóa trước so trạng thái.
- Đánh giá cực trị thiếu bình luận tháng 10 >=10; số điện thoại trùng >=10;
  email NULL >=10. Chi tiết số đo ở `docs/data_survey.md` và `db/data_survey.json`.
- 30 khách đăng ký năm 2026 có tên bắt đầu Nguyễn, chuẩn NFC, để Q072 không suy biến.

Insight kiểm chứng độc lập: Miền Trung giảm ít nhất 20%; Phụ kiện tăng ít nhất
20%; tỷ lệ hoàn sản phẩm 42 cao hơn phần còn lại ít nhất 4 điểm phần trăm;
NEWUSER có >=30 đơn không hủy, tỷ lệ thực giảm/lý thuyết <=0,75;
nhà vận chuyển thấp nhất có >=100 mẫu, thấp hơn mọi hãng còn lại ít nhất
20 điểm phần trăm (mỗi hãng cũng >=100 mẫu). Ground truth luôn đo lại từ DB.

Validate sau seed: `python db/validate_data.py`. Không chạy validation lúc initdb.
