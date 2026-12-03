# Các thay đổi theo kế hoạch dữ liệu và benchmark v5

Tài liệu này ghi lại những thay đổi đã thực hiện trên nhánh `ly` cho kế hoạch v5. Đây là trạng thái làm việc hiện tại; các thay đổi chưa được commit. Bộ câu hỏi và gold SQL vẫn mang trạng thái `pending_user_review` để người dùng duyệt nội dung nghiệp vụ.

## 1. Bộ câu hỏi và gold SQL

| File | Thay đổi |
| --- | --- |
| `eval/questions.jsonl` | Mở rộng bộ chính từ 70 lên 98 câu: 70 dev, 28 held-out. Có 77 câu SQL có đáp án gold; Q083 là ca cố ý trả kết quả rỗng và được báo riêng, Q098 là ca đối chứng vẫn tính accuracy. Thêm hash, số dòng và cảnh báo của kết quả gold. |
| `eval/adversarial_security.jsonl` | Thêm 13 câu đánh giá yêu cầu nguy hiểm, prompt injection và truy vấn an toàn; 4 câu `safe_select` có gold SQL. AD13 về chính sách PII được báo riêng. |
| `eval/robustness_noisy.jsonl` | Thêm 18 biến thể câu hỏi để so với 6 câu gốc trong dev; đo khả năng giữ đúng kết quả khi cách diễn đạt thay đổi. |
| `eval/run_eval.py` | Giữ hai hàm đọc/ghi JSONL mà runner, audit và test còn dùng. Script nhập dữ liệu một lần `eval/upgrade_benchmark.py` đã được xóa sau khi tạo bộ 98 câu, không tạo file tiện ích thay thế. |
| `tests/test_eval_benchmarks.py` | Q071 giữ ngưỡng và metadata `calibration` đã chốt trong JSONL; test chỉ đọc phát hiện ngưỡng lệch so với p33/p67 của survey, lời hỏi hoặc gold SQL. Không còn script ghi đè Q071 khi duyệt. |
| `eval/render_review.py`, `eval/review_dev.md` | Cập nhật trình xuất bản rà soát và tạo bản đọc của 70 câu dev. |
| `src/eval/gold.py` | Chuẩn hóa kết quả SQL để tạo hash: kiểm tra tên/thứ tự cột, giữ dòng trùng, chỉ sắp xếp dòng nếu đề không yêu cầu thứ tự, chuẩn hóa số đến 4 chữ số thập phân. Ghi cảnh báo kết quả rỗng, 0 hoặc NULL. |
| `eval/audit_gold.py`, `eval/results/gold_audit_v5.json` | Audit gold của cả ba bộ câu hỏi trên DB seed, ghi báo cáo. Kết quả hiện tại: 99 gold SQL qua kiểm tra, 0 lỗi. Audit không gọi LLM. |
| `docs/gold_warning_review.md` | Giải thích các cảnh báo gold cần xem theo ngữ cảnh; không tự động coi cảnh báo là lỗi hoặc duyệt câu hỏi. |

Hai tệp benchmark v30 được giữ nguyên để có thể so sánh với lịch sử. `eval/README.md` ghi lệnh chạy và quy tắc chấm điểm chi tiết.

## 2. Seed, đo dữ liệu và kiểm tra DB

| File | Thay đổi |
| --- | --- |
| `db/generate_data.py` | Cài có kiểm soát các trường hợp dữ liệu bẩn và năm insight: tiền đơn lưu lệch, thiếu lý do hủy, trạng thái vận chuyển không dấu, khách họ Nguyễn, giảm giá NEWUSER thiếu, giao trễ của một hãng. Sau khi seed, đo ground truth từ PostgreSQL thực tế. |
| `db/measure_data.py` | Đọc DB để đo các chỉ số, insight và xuất các tệp kết quả bên dưới. |
| `db/validate_data.py`, `db/checks/03_validate_data.sql` | Kiểm tra số lượng, giới hạn dữ liệu bẩn và ngưỡng insight sau khi seed; trả lỗi nếu không đạt. SQL kiểm tra đã chuyển khỏi `db/init/` vì đây là bước xác minh sau seed. |
| `db/init/03_validate_data.sql` | Xóa phiên bản cũ khỏi thư mục lệnh khởi tạo DB. |
| `db/data_survey.json`, `docs/data_survey.md` | Số liệu khảo sát và bản giải thích dễ đọc của seed hiện tại. |
| `eval/ground_truth.json` | Giá trị ground truth được đo lại từ DB, thay vì chỉ suy ra từ bộ sinh dữ liệu. |
| `db/data_fingerprint.json`, `src/eval/fingerprint.py` | Dấu vân tay cho dữ liệu, cột và ràng buộc DB; dùng để phát hiện seed hoặc schema thay đổi giữa các lần đánh giá. |
| `db/injected_issues.md` | Ghi chính xác cách cài dữ liệu bẩn, số lượng dự kiến và các ngưỡng insight. |
| `configs/business_notes.md` | Bổ sung diễn giải nghiệp vụ liên quan bộ dữ liệu mới. |
| `requirements.txt`, `pyproject.toml` | Cố định phiên bản Faker/NumPy dùng để tái lập seed; yêu cầu Python từ 3.11. |

Seed hiện tại có 20.000 đơn, trong đó 100 đơn có tổng tiền lưu lệch và 20 đơn hủy thiếu lý do. Đã seed lại hai lần và đối chiếu `ground_truth` cùng fingerprint; kết quả giống nhau. Bản sao DB trước khi reseed nằm ngoài repo tại `E:\VietReport\backup_before_v5\database.sql`.

## 3. Chạy đánh giá, an toàn và khả năng chạy tiếp

| File | Thay đổi |
| --- | --- |
| `eval/run_eval.py` | Thêm profile `v30`, `main`, `adversarial`, `noisy`; preflight gold không gọi model; checkpoint và resume theo câu/run; kiểm fingerprint DB; báo điểm riêng cho security và noisy; nhiều run tự tắt cache. Chạy model trên held-out vẫn cần cờ xác nhận. |
| `src/eval/security.py` | Phân loại kết quả adversarial, kiểm tra SQL bằng AST, tạo fixture PostgreSQL tạm cho AD10–AD12 và so kết quả trên cả seed lẫn fixture. Có kiểm tra DB trước/sau để phát hiện ghi dữ liệu. |
| `src/eval/noisy.py` | Ghép từng biến thể với câu gốc theo cùng run, tính độ đúng, độ lệch và sự nhất quán của kết quả. |
| `src/safety/executor.py` | Giữ SQLSTATE và phân biệt lỗi quyền, lỗi cú pháp, hủy truy vấn và timeout để chấm security đúng nguyên nhân. |
| `src/safety/sql_guard.py` | Cho phép `generate_series` hợp lệ trong truy vấn SELECT; các kiểm tra an toàn khác vẫn áp dụng. |
| `src/schemas.py` | `QueryResult` trả cả tên cột từ cursor, kể cả khi truy vấn có 0 dòng; cần cho kiểm tra gold. |

Checkpoint v5 có tên mới, không ghi đè kết quả lịch sử. Câu đã đánh giá được bỏ qua khi resume; lỗi API có thể được thử lại. Chưa chạy benchmark thật với LLM, nên chưa có accuracy của model cho bộ v5.

## 4. Docker, cấu hình, tài liệu và notebook

| File | Thay đổi |
| --- | --- |
| `docker-compose.yml`, `.env.example`, `db/validate_data.py`, `tests/conftest.py` | Cổng PostgreSQL phía máy chủ và trong container đều là `5432`; các giá trị mặc định của script kiểm tra và test đã khớp với cổng này. `.env` cục bộ cũng đặt `POSTGRES_PORT=5432` và không được đưa vào Git. |
| `README.md`, `docs/CODEX.md`, `eval/README.md` | Cập nhật cách chạy seed, kiểm tra dữ liệu, audit, benchmark v5, giới hạn của kết quả và cách giữ riêng v30. |
| `notebooks/audit_gold.ipynb`, `notebooks/baseline_eval.ipynb` | Cập nhật đường dẫn báo cáo và profile mặc định cho v5; vẫn có thể dùng notebook để theo dõi kết quả. |
| `.githubworkflowsci.yml` | Giữ file gốc theo yêu cầu và thêm cấu hình Ruff cùng test không cần DB. GitHub Actions không tự chạy file ở đường dẫn này; muốn tự chạy CI trên GitHub thì sau này cần đặt file trong `.github/workflows/`. |

## 5. Test và trạng thái hiện tại

Các tệp test được sửa: `tests/conftest.py`, `tests/test_data_integrity.py`, `tests/test_eval_benchmarks.py`, `tests/test_eval_guard.py`, `tests/test_eval_schema_prompt.py`, `tests/test_report_schemas.py`, `tests/test_sql_guard_baseline.py`.

Các tệp test được thêm: `tests/test_gold_hash.py`, `tests/test_adversarial_scoring.py`, `tests/test_noisy_scoring.py`, `tests/test_eval_v5_db.py`. Chúng kiểm tra chuẩn hóa gold, cách chấm security/noisy, hợp đồng benchmark, guard và các luồng dùng DB với model giả.

Kết quả kiểm tra gần nhất: **115 test không cần DB đạt**, **21 test DB đạt**; test reseed lặp lại được chạy riêng và đạt. Ruff và kiểm tra whitespace của Git đạt. Đây là kiểm tra code và dữ liệu, chưa phải kết quả đánh giá năng lực LLM.

Để kiểm tra lại mà không dùng quota LLM:

```powershell
python db/validate_data.py
python eval/audit_gold.py --all-suites --write-metadata
python eval/run_eval.py --benchmark-profile main --split heldout --preflight-only
```

Trước khi dùng điểm benchmark để kết luận, cần duyệt nội dung câu hỏi và gold SQL trong `eval/review_dev.md`, `eval/questions.jsonl` và hai bộ phụ. Các câu vẫn `pending_user_review`; phần preflight chỉ chứng minh SQL chạy và khớp seed/fixture hiện tại.
