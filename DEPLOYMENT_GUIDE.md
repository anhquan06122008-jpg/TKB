# DEPLOYMENT_GUIDE.md — Hướng Dẫn Vận Hành Cục Bộ & Triển Khai Cloud

---

## 1. Chạy Cục Bộ Trên Windows / Mạng LAN (Không Cần Internet)

Yêu cầu: Python 3.x (không cần `pip install` bất kỳ gói ngoài nào).

### Cách 1: Nhấp đúp [Chay_Server.bat](file:///c:/Users/anhqu/Downloads/TKB/Chay_Server.bat)
Script tự tìm Python theo thứ tự (`C:\msys64\ucrt64\bin\python.exe`, `mingw64`, `py -3`, `python` trong `PATH`, `LocalAppData`, `ProgramFiles`), khởi chạy `server.py 8080` và mở trình duyệt tại `http://localhost:8080`.

### Cách 2: Chạy bằng dòng lệnh PowerShell
```powershell
C:\msys64\ucrt64\bin\python.exe c:\Users\anhqu\Downloads\TKB\server.py 8080
```
- Máy tính truy cập: `http://localhost:8080`
- Điện thoại cùng Wi-Fi truy cập địa chỉ LAN do server in ra lúc khởi động (ví dụ `http://<LAN-IP>:8080`).

### Biến môi trường cục bộ tùy chọn
- `PORT`: Cổng HTTP lắng nghe (mặc định `8080`).
- `QLHT_DB_PATH`: Đường dẫn tệp SQLite tùy chỉnh (mặc định `database.db` cùng thư mục `server.py`).

---

## 2. Triển Khai Cloud 24/7 (Render + Supabase PostgreSQL)

Để điện thoại có thể truy cập và đồng bộ bất kỳ lúc nào ngay cả khi **tắt laptop**, cần host [server.py](file:///c:/Users/anhqu/Downloads/TKB/server.py) trên dịch vụ Cloud và nối với PostgreSQL bền vững.

### Bước 1: Tạo Database trên Supabase
1. Tạo một project mới trên Supabase.
2. Mở **SQL Editor** và chạy toàn bộ nội dung tệp [supabase_schema.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_schema.sql) để tạo đủ 13 bảng và bật Row Level Security (RLS).
3. Vào **Project Settings -> API**, lấy:
   - `Project URL` (dùng cho `SUPABASE_URL`)
   - `service_role` key (dùng cho `SUPABASE_SERVICE_ROLE_KEY`) — **chỉ lưu trên server, không bao giờ đưa vào Frontend hoặc commit lên Git**.

### Bước 2: Triển khai Backend trên Render
Tệp [render.yaml](file:///c:/Users/anhqu/Downloads/TKB/render.yaml) đã cấu hình sẵn Web Service Python:
- `startCommand`: `python server.py`
- `healthCheckPath`: `/api/health`
- `PYTHON_VERSION`: `3.11.9`

Trong trang **Environment** của Render Web Service, khai báo tối thiểu:
- `SUPABASE_URL` = `https://<project-ref>.supabase.co`
- `SUPABASE_SERVICE_ROLE_KEY` = `<service-role-secret-cua-ban>`

Sau khi deploy xong, kiểm tra `GET https://<ten-app>.onrender.com/api/health`:
- Trường `"backendMode"` phải trả `"supabase-postgres-rest"` thay vì `"sqlite-wal-local"`.

### Bước 3: Bật Web Push Nền (Tùy Chọn Khi Đóng Tab)
1. Sinh cặp khóa VAPID và đặt 3 biến môi trường trên server:
   - `VAPID_PUBLIC_KEY` (khóa công khai trả qua `GET /api/push/vapid-public-key`)
   - `VAPID_PRIVATE_KEY` (khóa bí mật chỉ dùng trên server)
   - `VAPID_SUBJECT` (ví dụ `mailto:admin@example.com`)
2. Cài thêm gói `pywebpush` trên môi trường server nếu muốn kích hoạt đẩy thông báo qua `/api/notifications/due` tới trình duyệt đã đăng ký `/api/push/subscribe`.
3. Lưu ý HTTPS: Trình duyệt di động (đặc biệt Safari iOS khi thêm PWA ra Màn hình chính) yêu cầu chứng chỉ HTTPS hợp lệ (do Render tự cấp) mới cho phép Service Worker và Web Push.

---

## 3. Di Trú Dữ Liệu & Khôi Phục Khi Sự Cố

- **Chạy migration v3 -> v4 thủ công & kiểm tra đối chiếu 1:1:**
  ```powershell
  python migrations\migrate_v3_to_v4.py --db database.db
  python migrations\migrate_v3_to_v4.py --db database.db --verify-only
  ```
- **Rollback SQLite từ backup tự động:** Trước khi migrate dữ liệu v3, hệ thống tự sao lưu sang tệp `database.db.v3_backup_<timestamp>.bak`. Khi cần hoàn nguyên offline, dừng server và đổi tên bản `.bak` thành `database.db`.
- **Khôi phục qua Cloud Backups trên giao diện:** Mở `Cài đặt & Tùy biến -> Sao lưu & Khôi phục Cloud` (hoặc tạo snapshot bằng `POST /api/backups`, khôi phục bằng `POST /api/backups/restore`). Server luôn tự tạo bản backup an toàn (`pre-restore`) trước khi ghi đè.
