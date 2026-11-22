# EDUMATE 2.0 / QLHT — Báo Cáo Nâng Cấp Cloud & Đồng Bộ Thời Gian Thực

**Thư mục dự án:** `c:\Users\anhqu\Downloads\TKB`  
**Kiến trúc:** Nâng cấp trực tiếp trên dự án hiện có — giữ nguyên giao diện cốt lõi, khung giờ cố định **8 tiết (`07:00–21:00`)**, hệ thống 36+ màu sắc, liên kết môn học (`courseId`), cơ chế phân biệt trùng mã môn (`VOV114`) và toàn bộ dữ liệu thực tế trong `database.db`.

---

## 1. Tổng Quan Kiến Trúc Trước & Sau Nâng Cấp

| Hạng mục | Trước nâng cấp (v3) | Sau nâng cấp (EduMate 2.0 / v4) |
|---|---|---|
| Mô hình dữ liệu | 1 cột `data_json` đơn khối trong bảng `schedules` | 13 bảng chuẩn hóa trong [supabase_schema.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_schema.sql) và [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py) |
| Backend Cloud | Chỉ SQLite cục bộ | `CloudStore` hỗ trợ 2 driver: SQLite WAL (`sqlite-wal-local`) & Supabase PostgREST HTTPS (`supabase-postgres-rest`) — 0 thư viện pip ngoài |
| Đồng bộ đa thiết bị | Push thủ công/debounce 1.2s, chỉ pull khi reload hoặc bấm Sync | Push delta qua `POST /api/v2/sync/mutate` + luồng đẩy thời gian thực **SSE (`GET /api/events`)** |
| Xử lý xung đột | Ghi đè mù toàn bộ snapshot (`Last-Write-Wins`) | Optimistic locking `version` + `field_versions_json` (gồm sub-key `moved.<date>.<field>`), tự gộp khác trường, HTTP `409` + `#conflictModal` khi sửa trùng trường |
| Offline Mode | Chỉ lưu `localStorage`, không có hàng đợi bền vững | Hàng đợi bền vững theo user (`qlht-sync-queue-<uid>`) kèm `opId` chống trùng lặp (`sync_ops`), tự động replay khi có mạng |
| Xác thực & Phiên | Đăng ký/đăng nhập/đổi mật khẩu cơ bản | Bổ sung Recovery Key khôi phục mật khẩu (`QLHT-XXXX-XXXX-XXXX`), danh sách thiết bị & thu hồi phiên từ xa (`session_revoked`) |
| Lịch & Thao tác nâng cao | Lưới tuần, Danh sách, Hôm nay; chưa có Undo/Copy tuần/Chế độ Tháng | Thêm **Chế độ Tháng (`month`)**, Di chuyển buổi học giữa các ngày/tuần, Đổi môn trong `#editClassModal`, Kiểm tra trùng tiết + trùng giờ thi, **Sao chép lịch thông minh**, **Undo 20 bước** |
| Giao diện, Lịch sử & Sao lưu | Theme Dark/Light cục bộ; nhập JSON ghi đè trực tiếp | **Dark / Light / Auto** đồng bộ theo tài khoản; **Lịch sử chỉnh sửa (`audit_logs`)**; **Cloud Backups** & khôi phục JSON an toàn có xem trước + tự backup |

---

## 2. Chi Tiết Các Thành Phần Đã Triển Khai

### 2.1. Backend Cloud, Real-time SSE & Xung Đột ([server.py](file:///c:/Users/anhqu/Downloads/TKB/server.py), [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py))
- **Dual Storage Adapter (`CloudStore`):**
  - Mặc định chạy `sqlite-wal-local` với `PRAGMA journal_mode = WAL` và `PRAGMA foreign_keys = ON`.
  - Khi máy chủ được cấu hình biến môi trường `SUPABASE_URL` và `SUPABASE_SERVICE_ROLE_KEY`, backend tự động chuyển sang `supabase-postgres-rest` gọi Supabase PostgREST qua HTTPS chuẩn (`urllib.request`). Khóa bí mật không bao giờ xuất hiện trong mã Frontend hoặc API công khai.
- **Kênh Real-time Server-Sent Events (`SSEPubSubHub` — `GET /api/events`):**
  - Kết nối lâu dài theo `user_id` kèm heartbeat mỗi 12 giây, phát sự kiện `sync_delta`, `sync_refresh` và `session_revoked`.
  - Gắn `originDeviceId` và `mutationId` (theo dõi qua `seenMutationIds` ở frontend) để ngăn thông báo lặp vòng và tránh vòng lặp pull-lại-push giữa các thiết bị.
  - Khi một thiết bị bị thu hồi phiên (`POST /api/auth/sessions/revoke`), server phát `session_revoked`; thiết bị đích kiểm tra `GET /api/auth/me`, nhận `401` và thoát về màn hình đăng nhập ngay lập tức.
- **Đồng bộ lạc quan & Hợp nhất 3 chiều (`apply_ops_batch`):**
  - Theo dõi `version` cho từng thực thể (`course`, `rule`, `task`, `exam`, `settings`) và `fieldVersions` (`_fv`) cho từng trường, bao gồm cả sub-field lồng nhau `moved.<date>.<field>` của quy tắc lịch lặp.
  - Nếu thiết bị A sửa phòng học (`room`) và thiết bị B (đang offline ở phiên bản cũ) sửa tiết học (`slot`) — kể cả trên cùng một ngày trong `rule.moved` — server tự hợp nhất 3 chiều (`status: "merged"`) và phát delta cho mọi thiết bị khác.
  - Nếu cả 2 sửa trùng một trường (`sfv > base_version` với giá trị khác nhau) hoặc sửa bản ghi đã xóa (`edit_vs_delete` / `delete_vs_edit`), server trả HTTP `409` kèm danh sách xung đột chi tiết để người dùng chọn tại `#conflictModal` (`Lấy bản Cloud`, `Giữ bản Máy này`, hoặc `Áp dụng lựa chọn từng trường`).

### 2.2. Frontend Đa Thiết Bị, Offline Queue & TKB 2.0 ([index.html](file:///c:/Users/anhqu/Downloads/TKB/index.html), [TKB (QLHT).html](file:///c:/Users/anhqu/Downloads/TKB/TKB%20(QLHT).html), [sw.js](file:///c:/Users/anhqu/Downloads/TKB/sw.js))
- **5 trạng thái đồng bộ minh bạch (`setSyncBadgeState`):** Hiển thị đồng nhất ở `#topSyncPill` và `#syncStatusBadge`: `synced` (Đã đồng bộ), `syncing` (Đang đồng bộ), `offline_pending` (Ngoại tuyến / Chờ N thao tác), `conflict` (Có X xung đột cần chọn), `error` (Lỗi đồng bộ), cùng trạng thái `local` cho chế độ Khách ngoại tuyến.
- **Lớp chuyển tiếp & cô lập tài khoản (`CloudSyncEngine`):**
  - `diffStatesToOps(beforeState, afterState)` tạo `ops` chi tiết kèm `opId` duy nhất và `baseFields.moved` khi cần merge từng buổi học.
  - `logoutUser()` và `handleUnauthorizedSession()` ngắt SSE, xóa cache cục bộ của phiên đã đăng xuất để không rò rỉ dữ liệu giữa tài khoản A và B trên cùng trình duyệt.
- **Tính năng TKB nâng cao:**
  - **Chế độ Tháng (`renderMonthView`, `#monthDisplayWrap`):** Hiển thị lưới tháng đầy đủ từ nguồn dữ liệu `occOn` / `examsOnDate`, bấm vào ngày để chuyển thẳng sang tuần chứa ngày đó.
  - **Sửa & Di chuyển buổi học (`#editClassModal`, `handleSaveEditClass`):** Di chuyển buổi học sang ngày/tuần bất kỳ (`#editMoveTargetDate`), đổi sang môn học khác (`#editCourseSelect`), chỉ ghi các khóa thực sự thay đổi vào `r.moved[date]` và kiểm tra trùng tiết + trùng giờ thi (`checkExamClashes`) trước khi lưu.
  - **Sao chép lịch thông minh (`#copyScheduleModal`):** Sao chép `session` / `day` / `week`, xem trước toàn bộ danh sách trùng tiết hoặc trùng lịch thi (`computeCopyPlan`), chọn chính sách Bỏ qua (`skip`) hoặc Thay thế (`replace`).
  - **Hoàn tác (Undo Stack 20 bước — `#undoBtn`):** Ghi snapshot trước khi thêm/sửa/xóa/di chuyển/sao chép, hoàn tác lại trạng thái cũ và đưa thao tác bù vào sync queue.
- **Thông báo, Giao diện, Lịch sử & Sao lưu:**
  - `NotificationEngine` (`#notifModal`, `GET /api/notifications/due`): Nhắc trước giờ học (`classLeadMinutes`), nhắc lịch thi (`examLeadMinutes`), nhắc deadline (`deadlineLeadMinutes`), thông báo đồng bộ thiết bị khác, hỗ trợ `Notification` / Service Worker và đăng ký endpoint Web Push (`/api/push/subscribe`).
  - `applyTheme`: Hỗ trợ `dark`, `light`, `auto` (theo `prefers-color-scheme`) đồng bộ qua `user_settings`.
  - `#auditHistoryModal` (`GET /api/audit`), `#backupsModal` (`GET/POST /api/backups`, `/api/backups/restore`), và `#jsonRestoreModal` (nhập JSON có xem trước số lượng môn/lịch/bài tập/thi và tự tạo Cloud backup trước khi khôi phục).

---

## 3. Khối Lượng Dữ Liệu Thật Đã Được Di Trú An Toàn

Tệp `database.db` thực tế đã được chạy migration v3 -> v4 bằng [migrations/migrate_v3_to_v4.py](file:///c:/Users/anhqu/Downloads/TKB/migrations/migrate_v3_to_v4.py):
- Tự động tạo bản sao lưu nguyên vẹn trước khi chuyển đổi: `database.db.v3_backup_20261115_164614.bak` (135.168 bytes).
- Kết quả đối chiếu 1:1 (`--verify-only`): `"verified": true`, `matched: true` cho tài khoản `6c2ea526d3e80244` (`5 courses`, `29 rules`, `1 task`, `0 exams`, `missingCourseIds: 0`).

---

## 4. Giới Hạn Thực Tế Của Môi Trường Sandbox (Báo Cáo Trung Thực)

1. **Supabase Cloud DB (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`):** Mã adapter PostgREST ([cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py)) và schema/RLS ([supabase_schema.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_schema.sql)) đã sẵn sàng, nhưng trong môi trường sandbox cục bộ hiện không cấu hình thông tin project Supabase thật nên backend mặc định chạy SQLite WAL cục bộ (`sqlite-wal-local`).
2. **Web Push khi đóng trình duyệt hoàn toàn (`VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `pywebpush`):** Đã hoàn thiện bảng `push_subscriptions`, các route `/api/push/vapid-public-key`, `/api/push/subscribe`, Service Worker listener `push` / `notificationclick` trong [sw.js](file:///c:/Users/anhqu/Downloads/TKB/sw.js) và dispatcher trong [server.py](file:///c:/Users/anhqu/Downloads/TKB/server.py). Tuy nhiên môi trường Python chuẩn cục bộ không có khóa VAPID thật và không cài gói `pywebpush`, nên thông báo trong bài kiểm thử thực tế hoạt động khi tab đang mở (in-app / Web Notifications) và trả `vapidConfigured: false` tại `/api/health`.
3. **100 AI Battle System:** Cơ chế đối chiếu đa góc nhìn được sử dụng như khung phân tích kỹ thuật trong quá trình thiết kế và kiểm tra mã nguồn, không phải 100 tiến trình AI độc lập chạy song song.
