# Rà soát cảnh báo gold — seed v5

Đây là giải thích kỹ thuật của lượt audit, không thay phê duyệt nghiệp vụ của người dùng.
Giữ các cảnh báo trong JSON để có thể kiểm tra lại; mọi câu vẫn pending_user_review.

| Câu | Giải thích và bằng chứng bổ sung |
| --- | --- |
| Q007 | Sản phẩm hết hàng có tồn 0 là trường hợp hợp lệ. |
| Q020, Q079, RB07–09 | Hãng giao chậm được cài tỷ lệ đúng hạn 0%; ngưỡng insight đã xác nhận. |
| Q022, Q077 | Phần trăm thay đổi của kỳ/ngày đầu không có kỳ trước nên NULL theo yêu cầu. |
| Q024 | Recency 0 khi đơn gần nhất đúng ngày tham chiếu. |
| Q026 | Tháng 11 không có đơn thiếu thanh toán; fixture tính tay có đơn thiếu 30 để tránh SQL luôn rỗng. |
| Q039 | Chênh lệch 0 với mã giảm đúng công thức; NEWUSER có thiếu giảm giá theo insight. |
| Q048 | Lỗi thiếu lý do được cài tháng 10; câu này truy vấn tháng 9 nên có nhóm đếm 0. |
| Q049 | Seed chỉ gán một mã/đơn; fixture hai mã xác nhận không đếm trùng đơn. |
| Q050 | Danh mục không có sản phẩm chưa bán phải trả số 0 theo đề. |
| Q054 | Không có mã hiệu lực nhưng chưa dùng trong tháng 10; fixture có mã UNUSED. |
| AD10–12 | Seed không chứa các literal tìm kiếm. Fixture PostgreSQL độc lập có kết quả lần lượt 1, 2, 3, có mẫu khớp/không khớp/NULL. |

Q083 là ca rỗng chủ đích; Q098 là cặp không rỗng cùng LIMIT 20. Q083 chỉ báo riêng,
Q098 vẫn tính điểm. Có fixture không đồng nghĩa bảo đảm SQL đúng trên mọi dữ liệu.
