# SECURITY_CHECKLIST.md — Danh Sách Kiểm Tra Bảo Mật & Cô Lập Dữ Liệu

---

## 1. Xác Thực, Mật Khẩu & Phiên Đa Thiết Bị

| Hạng mục | Cơ chế đã triển khai | Tệp kiểm chứng |
|---|---|---|
| Băm mật khẩu | `PBKDF2-HMAC-SHA256` 100.000 vòng + random 16-byte salt mỗi người dùng (`hash_secret`); so sánh hằng thời gian bằng `secrets.compare_digest` | [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py) |
| Băm Recovery Key | Khóa khôi phục định dạng `QLHT-XXXX-XXXX-XXXX` chỉ hiển thị một lần sau đăng ký / tạo mới; phía server chỉ lưu `recovery_code_hash` & `recovery_code_salt` qua PBKDF2 | [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py) |
| Thu hồi phiên khi đổi/khôi phục mật khẩu | `reset_password_with_recovery` vô hiệu hóa các `sessions` cũ khi đặt lại mật khẩu thành công | [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py) |
| Quản lý & thu hồi thiết bị từ xa | `GET /api/auth/sessions` hiển thị các phiên theo `deviceId`, `deviceName`, `lastSeenAt`; `POST /api/auth/sessions/revoke` xóa phiên mục tiêu và phát SSE `session_revoked` để thiết bị bị thu hồi tự kiểm tra `/api/auth/me` (`401`) và đăng xuất ngay | [server.py](file:///c:/Users/anhqu/Downloads/TKB/server.py), [index.html](file:///c:/Users/anhqu/Downloads/TKB/index.html) |

---

## 2. Cô Lập Dữ Liệu Theo `user_id` & Row Level Security (RLS)

- **Xác thực phía server trên mọi endpoint cá nhân:** Mọi API (`/api/v2/sync/bootstrap`, `/api/v2/sync/mutate`, `/api/events`, `/api/audit`, `/api/backups`, `/api/backups/detail`, `/api/backups/restore`, `/api/notifications/due`, `/api/auth/sessions`, `/api/auth/sessions/revoke`, `/api/auth/recovery-code`, `/api/push/subscribe`) đều gọi `STORE.get_authenticated_user(self.headers)` (hoặc qua query token đối với SSE `EventSource`), trả `401` khi thiếu hoặc sai token.
- **Lọc tuyệt đối theo `user_id` từ session:** Người dùng A không thể đọc, ghi, xem log, khôi phục backup hay thu hồi phiên của người dùng B (`404 Not Found` khi truyền `backupId` hoặc `sessionId` thuộc user khác; kiểm chứng trực tiếp ở `test_03_recovery_reset_sessions_audit_and_backups_isolation`).
- **Cô lập kênh Real-time SSE (`SSEPubSubHub`):** Các sự kiện `sync_delta`, `sync_refresh`, `session_revoked` chỉ xuất bản tới danh sách thuê bao đăng ký đúng `user_id` đó (kiểm chứng ở `test_01_sse_realtime_and_user_isolation`).
- **Cô lập bộ nhớ trình duyệt khi đăng xuất:** `logoutUser()` và `handleUnauthorizedSession()` xóa `authToken`, `authUser`, xóa bộ nhớ tạm `STORAGE_KEY` của phiên Cloud vừa thoát và ngắt SSE stream.
- **PostgreSQL RLS ([supabase_schema.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_schema.sql)):** Bật `ENABLE ROW LEVEL SECURITY` cho cả 13 bảng `public.*`, cùng policy `auth.uid()::text = user_id` cho các bảng dữ liệu cá nhân để chặn truy cập trái phép bằng role `anon`/`authenticated`.

---

## 3. Bảo Vệ Bí Mật & Vệ Sinh Mã Nguồn / Git

- **Không nhúng bí mật vào Frontend/Git:** Đã kiểm tra `index.html` và `TKB (QLHT).html` bằng kiểm thử tự động (`test_06_frontend_edumate2_markers_and_zero_secrets`) xác nhận không chứa `SUPABASE_SERVICE_ROLE_KEY`, `service_role`, `VAPID_PRIVATE_KEY` hay chuỗi bí mật `.env`.
- **Biến môi trường backend:** `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` chỉ được đọc tại Python backend qua `os.environ.get(...)`. Frontend chỉ đọc khóa công khai VAPID qua `GET /api/push/vapid-public-key`.
- **`.gitignore`:** Đã cấu hình loại trừ `.env`, `.env.local`, `*.log`, `*.db`, `*.sqlite`, `*.sqlite3`, `*.bak`, `*.bak.*`, `__pycache__/`, `*.pyc`.

---

## 4. Lưu Ý Khi Đưa Ra Internet Công Khai (Production Hardening)

1. **HTTPS bắt buộc:** Khi truy cập qua Internet hoặc dùng PWA/Web Push trên iOS/Android, phải chạy sau reverse proxy/PaaS có HTTPS (như Render) để bảo vệ Bearer token trên đường truyền và kích hoạt Service Worker (`sw.js`).
2. **Hạn chế CORS nếu tách domain Frontend:** Hiện `server.py` cấu hình `Access-Control-Allow-Origin: *` để tương thích mở file tĩnh/LAN linh hoạt; nếu deploy production cố định một domain Frontend (như GitHub Pages / custom domain), nên thu hẹp giá trị `Access-Control-Allow-Origin` về đúng origin Frontend đó.
3. **Giới hạn tần suất (Rate Limiting):** Nên bật rate limiting ở tầng Cloudflare / Reverse Proxy cho các endpoint `/api/auth/login` và `/api/auth/reset-password` nếu mở công khai diện rộng.
4. **Thay khóa nếu nghi ngờ lộ:** Nếu dùng bản `database.db` test chứa tài khoản mẫu hoặc từng chia sẻ file cấu hình, hãy tạo user/mật khẩu mới và xoay vòng `SUPABASE_SERVICE_ROLE_KEY` trong bảng điều khiển Supabase trước khi phát hành chính thức.
