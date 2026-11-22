# PROJECT_AUDIT.md — Kiểm Toán Toàn Diện Website EduMate / QLHT (Giai Đoạn 0)

**Ngày kiểm toán:** 15/11/2026  
**Phạm vi:** Toàn bộ mã nguồn tại `c:\Users\anhqu\Downloads\TKB` (Frontend, Backend, Database thật `database.db`, PWA, và bộ kiểm thử `tests/`).  
**Nguyên tắc:** Mọi đánh giá dựa trên việc kiểm tra trực tiếp mã nguồn, schema cơ sở dữ liệu thực tế và kết quả thực thi thực tế — không chỉ nhìn giao diện.

---

## 1. Cấu trúc thư mục & Công nghệ hiện tại

- **Frontend:**
  - `index.html` (~259 KB, 6.246 dòng) & `TKB (QLHT).html` (bản đồng bộ byte-for-byte cho chạy mở trực tiếp offline).
  - Pure HTML5 semantics (`<dialog>`, `<form>`, CSS Grid/Flexbox), CSS Custom Properties, Vanilla ES6+ JavaScript.
  - PWA cơ bản: `manifest.json`, `sw.js` (Network-First + cache fallback cho 4 static assets), `icon.svg`.
  - Phụ thuộc ngoài: Tesseract.js (OCR nhận diện ảnh lịch học), `api.qrserver.com` (sinh mã QR cho `#sync=`).
- **Backend & Cloud hiện có:**
  - `server.py` (428 dòng, Pure Python Standard Library `http.server` + `ThreadingMixIn`).
  - `render.yaml`: Cấu hình deploy web service Python lên Render (`plan: free`, `startCommand: python server.py`, health check `/api/health`).
  - `Chay_Server.bat`: Script khởi chạy server cục bộ trên Windows cổng `8080`.
- **Database hiện tại (`database.db` — Dữ liệu thực tế đang tồn tại):**
  - Hệ quản trị: SQLite3.
  - 3 bảng hiện hữu:
    - `users` (`id`, `username`, `email`, `password_hash`, `salt`, `display_name`, `created_at`): hiện có **1 tài khoản thật** (`anhquan` — `Anh Quân`, id `6c2ea526d3e80244`).
    - `sessions` (`token`, `user_id`, `created_at`, `expires_at`): hiện có **5 phiên đăng nhập**.
    - `schedules` (`user_id`, `data_json`, `version`, `updated_at`): hiện có **1 bản ghi thật** (`version = 55`, schema `v = 3`), chứa `5` môn học (`subjects`), `29` quy tắc lịch học (`rules`), `1` bài tập (`tasks`), `0` lịch thi (`exams`), `0` sự kiện cá nhân, và `settings` (`theme: 'dark'`, `university: 'Đại học FPT'`, `semester: 'Fall 2026, H2'`, `viewMode: 'grid'`).
  - **Lưu ý dữ liệu thật:** Các bản ghi trong `subjects` và `rules` ở `database.db` hiện chưa có trường `courseId` (sử dụng `id` / `sid`), chưa có `version` từng bản ghi, chưa có `updated_at` / `deleted_at`. Mọi migration bắt buộc phải bảo toàn 100% các bản ghi này.

---

## 2. Bảng đánh giá chức năng (Giai đoạn 0)

| STT | Chức năng | Trạng thái | Chi tiết kiểm tra thực tế | Hướng xử lý |
|---|---|---|---|---|
| 1 | Kiến trúc thư mục & Web Server | **Chưa đạt** | `server.py` chạy được REST cơ bản nhưng toàn bộ DB nằm trong 1 cục `data_json` đơn khối | Giữ nguyên kiến trúc Python + REST đơn backend, mở rộng module lưu trữ chuẩn hóa + hỗ trợ Cloud Postgres/Supabase |
| 2 | Lưu trữ Cloud Database | **Chưa đạt** | Mới dùng SQLite cục bộ `database.db` (sẽ mất dữ liệu nếu Render Free restart container), chưa tách bảng chuẩn hóa | Thiết kế bảng chuẩn hóa (`courses`, `schedule_rules`, `tasks`, `exams`, `user_settings`, `audit_logs`, `user_backups`) chạy SQLite WAL cục bộ và Supabase PostgreSQL (qua REST HTTPS với RLS) trên Cloud |
| 3 | Đăng ký / Đăng nhập / Đổi mật khẩu | **Đạt (cơ bản)** | PBKDF2-HMAC-SHA256 100.000 vòng + salt 16 bytes + Bearer token 30 ngày hoạt động chuẩn | Giữ nguyên và bổ sung: Quên/khôi phục mật khẩu qua Recovery Key an toàn, quản lý phiên đa thiết bị & thu hồi phiên từ xa |
| 4 | Phân quyền & Cô lập theo `user_id` | **Đạt** | `get_authenticated_user()` xác thực Bearer token server-side, mọi truy vấn lọc `WHERE user_id = ?` | Giữ nguyên nguyên tắc xác thực phía server, áp dụng cho toàn bộ API v2, Audit Log, Backups, SSE & tạo file RLS `supabase_schema.sql` |
| 5 | Đồng bộ đa thiết bị Real-time | **Thiếu** | Chỉ có `POST /api/sync/push` sau debounce 1.2s và `GET /api/sync/pull` khi tải trang/bấm nút thủ công | Triển khai kênh đẩy **Server-Sent Events (`GET /api/events`)** 2 chiều theo `user_id` & `deviceId`, tự đồng bộ tức thì không cần F5 |
| 6 | Xử lý xung đột đồng bộ | **Thiếu** | `/api/sync/push` dùng `ON CONFLICT DO UPDATE SET data_json = excluded.data_json` — ghi đè mù toàn bộ snapshot (`Last-Write-Wins` toàn cục) | Triển khai khóa lạc quan (`version`) theo từng thực thể, theo dõi version từng trường (`field_versions_json`), tự gộp các thay đổi khác trường và bật modal giải quyết xung đột khi sửa trùng trường |
| 7 | Offline Mode & Hàng đợi thao tác | **Chưa đạt** | Đã có `localStorage` & `sw.js` để mở web khi mất mạng, nhưng khi mất mạng thao tác không vào hàng đợi nên khi có mạng lại không tự đẩy bù nếu không sửa tiếp | Xây dựng hàng đợi thao tác bền vững (`qlht-sync-queue-<userId>`) có `opId` chống trùng lặp (idempotency), chỉ xóa khỏi queue khi server xác nhận HTTP 200, tự động flush khi có mạng trở lại |
| 8 | Trạng thái đồng bộ minh bạch | **Chưa đạt** | Badge mới hiển thị 3–4 trạng thái sơ sài, chưa đếm số thay đổi chờ đồng bộ khi ngoại tuyến | Chuẩn hóa 5 trạng thái chính xác (`Đang đồng bộ`, `Đã đồng bộ`, `Đồng bộ thất bại`, `Ngoại tuyến · N chờ`, `Chờ đồng bộ`) |
| 9 | Khung giờ 8 tiết chuẩn & TKB cơ bản | **Đạt** | Khung 8 tiết `07:00–21:00`, 7 ngày/tuần, cuộn mượt, điều hướng tuần tương đối hoạt động ổn định | Giữ nguyên tuyệt đối khung giờ và UI chính |
| 10 | Quản lý môn học & Hệ thống 36+ màu | **Đạt** | Có `courseId`, phân biệt trùng mã `VOV114`, bảng 36 màu + HEX + tương phản chữ, xóa môn 3 lựa chọn an toàn | Giữ nguyên, bổ sung sync từng môn/quy tắc có `version` và ghi vào lịch sử hoàn tác (Undo) |
| 11 | Sửa / Di chuyển / Sao chép / Undo / Trùng lịch | **Chưa đạt** | Sửa 3 phạm vi có sẵn nhưng chưa cho di chuyển ngày/tuần trực tiếp, chưa kiểm tra trùng lịch khi sửa/di chuyển, chưa kiểm tra trùng lịch thi, chưa có Sao chép tuần & Undo | Nâng cấp `editClassModal` (di chuyển ngày/tuần, đổi môn, kiểm tra trùng tiết + trùng lịch thi), thêm Sao chép buổi/ngày/tuần có xem trước & xử lý trùng, và Undo stack (20 bước) |
| 12 | Chế độ xem Ngày / Tuần / Tháng | **Chưa đạt** | Có Lưới tuần (`grid`), Danh sách (`agenda`), Hôm nay (`day`); **thiếu chế độ Tháng (`month`)** | Bổ sung chế độ xem **Tháng (`month`)** dùng chung dữ liệu `occAt` và tự cập nhật khi đồng bộ |
| 13 | Bài tập & Lịch thi | **Đạt (cơ bản)** | Thêm/xóa/tick hoàn thành & đếm ngược hoạt động tốt | Gắn `id`, `version`, `updated_at`, `deleted_at` và nhắc hạn chót đa mốc |
| 14 | Hệ thống thông báo | **Thiếu** | Mới có tiếng chuông `playNotificationChime()` cho Pomodoro; chưa có nhắc trước giờ học, nhắc thi/deadline, thông báo thay đổi từ thiết bị khác | Xây dựng `NotificationEngine` (5/10/15/30/60/tùy chỉnh phút, nhắc đa mốc thi/deadline, thông báo thay đổi chống lặp vòng, Notification Center, Web Notification + SW + phương án Web Push API server) |
| 15 | Light / Dark / Auto Mode | **Chưa đạt** | Mới có `dark` và `light`; chưa có tùy chọn `auto` theo hệ điều hành được đồng bộ | Bổ sung chế độ `auto` (`prefers-color-scheme`) đồng bộ qua `settings` |
| 16 | Lịch sử chỉnh sửa & Sao lưu / Khôi phục | **Thiếu** | Mới có xuất/nhập JSON cục bộ (nhập JSON ghi đè ngay chưa có bản xem trước & backup hoàn tác); chưa có bảng `audit_logs` & `user_backups` trên server | Triển khai `audit_logs` theo tài khoản, danh sách backup trên Cloud, xem trước trước khi khôi phục + tự backup trước khi khôi phục |

---

## 3. Các vấn đề nghiêm trọng phát hiện khi kiểm tra sâu

1. **Nguy cơ mất dữ liệu âm thầm khi dùng 2 thiết bị:** Cơ chế `ON CONFLICT(user_id) DO UPDATE SET data_json = excluded.data_json` hiện tại ghi đè nguyên cả object TKB. Nếu máy tính mở tab cũ (hoặc vừa có mạng lại) và đẩy lên sau khi điện thoại vừa sửa, dữ liệu trên điện thoại bị ghi đè mất sạch.
2. **Độ trễ & thiếu đồng bộ tức thì:** Thiết bị còn lại hoàn toàn không biết có thay đổi cho tới khi tải lại trang hoặc bấm Sync.
3. **`handleSaveEditClass` chưa kiểm tra trùng lịch:** Khi sửa tiết học (`slot`) trong `editClassModal`, hàm không gọi `clashes()` nên có thể tạo 2 môn đè vào cùng 1 ô tiết.
4. **Hàng đợi ngoại tuyến chưa bền vững:** Chưa có `queue` riêng từng thao tác cùng khóa chống trùng lặp (`opId`), nên nếu mạng chập chờn dễ bỏ sót thao tác offline.
5. **Nhập JSON sao lưu ghi đè trực tiếp:** `importJsonBackup` chỉ hỏi `confirm()` rồi thay thế ngay `appState` mà không lưu snapshot khôi phục trước đó.
6. **Chưa có tính năng Quên mật khẩu & Thu hồi phiên:** Khi mất mật khẩu hoặc đăng nhập nhầm trên máy lạ, người dùng chưa có công cụ tự khôi phục hoặc đăng xuất từ xa các phiên khác.

---

## 4. Rủi ro khi chuyển sang Cloud Database & Phương án bảo toàn dữ liệu

| Rủi ro | Tác động | Biện pháp phòng tránh & Khắc phục |
|---|---|---|
| Mất dữ liệu hiện có của tài khoản `anhquan` (29 rules, 5 subjects, 1 task) khi đổi schema SQLite | Rất cao | Sao lưu tự động tệp `database.db` sang bản dự phòng `.v3.backup.db` trước khi chạy migration; giữ nguyên bảng `schedules` cũ làm fallback/rollback; viết migration idempotent dùng `INSERT OR IGNORE` / `ON CONFLICT DO NOTHING` và đối chiếu số lượng bản ghi 1:1 sau migration. |
| Render Free container reset mất tệp SQLite trên ổ đĩa tạm | Cao | Hỗ trợ kết nối **Supabase PostgreSQL** qua biến môi trường (`SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` chỉ lưu trên server) để dữ liệu lưu vĩnh viễn trên Cloud PostgreSQL; đồng thời hỗ trợ Sao lưu JSON & đồng bộ đa bản. |
| Xung đột đồng bộ tạo bản ghi trùng khi offline replay | Trung bình | Mỗi thao tác mang `opId` duy nhất; server lưu bảng `sync_ops(user_id, op_id)` để đảm bảo idempotency; mỗi thực thể có `id` ổn định. |
| Lặp vô hạn thông báo khi đồng bộ qua lại | Trung bình | Gắn `originDeviceId` và `mutationId` cho mọi sự kiện SSE; thiết bị phát ra thay đổi bỏ qua toast "thiết bị khác sửa" và không tự kích hoạt đẩy ngược lại server khi nhận SSE pull. |
| Lộ khóa bí mật hoặc truy cập chéo tài khoản A <-> B | Nghiêm trọng | Toàn bộ DB query & API kiểm tra `session.user_id`; khóa `SUPABASE_SERVICE_ROLE_KEY` chỉ nằm trên biến môi trường server, tuyệt đối không xuất hiện trong `index.html`; cung cấp `supabase_schema.sql` với Row Level Security (`auth.uid() = user_id`). |
