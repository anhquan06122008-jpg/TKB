# TKB_UPGRADE_REPORT.md — Báo Cáo Nâng Cấp Toàn Diện Website Quản Lý Thời Khóa Biểu (QLHT / EduMate 2.0)

**Ngày hoàn thành:** 22/11/2026  
**Repository:** `https://github.com/anhquan06122008-jpg/TKB.git` (nhánh `main`)  
**Phương pháp phân tích:** Mô phỏng phản biện đa góc nhìn chuyên môn (kiến trúc, auth, cloud, database, realtime, lịch lặp, UI/UX, bảo mật, QA) — không tuyên bố chạy 100 tiến trình AI độc lập ngoài khả năng môi trường.

---

## 1. Kiến Trúc Hệ Thống Cũ

- **Frontend:** `index.html` + `TKB (QLHT).html` (Vanilla HTML5/CSS/JS), cấu hình mặc định trỏ API về `http://localhost:8080` hoặc IP LAN (`192.168.x.x:8080`), khiến Safari iPhone trên GitHub Pages (HTTPS) bị chặn Mixed Content và không thể đăng nhập khi tắt laptop.
- **Backend:** `server.py` (Python stdlib cục bộ) chỉ lưu toàn bộ thời khóa biểu vào 1 cột `data_json` đơn khối trong bảng `schedules` (SQLite `database.db`), ghi đè toàn bộ (`Last-Write-Wins`) mỗi lần push.
- **Hạn chế cũ:** Không đồng bộ real-time khi không tải lại trang; chưa có hàng đợi offline bền vững kèm `opId`; chưa có kéo-thả di chuyển buổi học; chưa có chế độ xem Tháng; chưa có bộ lọc chọn môn khi sao chép tuần; vẫn còn khu vực/nút nhập lịch FAP (Bookmarklet, clipboard) đã yêu cầu bỏ.

---

## 2. Kiến Trúc Hệ Thống Sau Nâng Cấp

Hệ thống hoạt động theo mô hình **Hybrid Cloud 24/7 (học hỏi trực tiếp kiến trúc QEnglish Cloud)**, ưu tiên chạy trực tuyến không cần laptop:

1. **Chế độ Cloud 24/7 mặc định trên mọi máy (`SupabaseDirectClient`):**
   - Trình duyệt tự động lấy cấu hình công khai (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, không chứa secret) qua `GET /api/config` (Vercel Serverless `api/config.js` hoặc fallback public Cloud Config trên GitHub Pages / `file://`).
   - Kết nối trực tiếp qua **HTTPS** tới **Supabase Auth** (`/auth/v1/*`) và **PostgREST** (`/rest/v1/tkb_*` bảo vệ bằng PostgreSQL Row Level Security `auth.uid() = user_id`).
   - Kết nối trực tiếp qua **WSS** tới **Supabase Realtime Phoenix WebSocket** (`/realtime/v1/websocket`) để nhận cập nhật lịch học và lệnh thu hồi phiên tức thì giữa Laptop, PC, iPhone, Android, iPad mà **không cần bật laptop**.
2. **Chế độ Python Server cục bộ / tự host (tương thích ngược 100%):**
   - `server.py` + `cloud_store.py` (13 bảng SQLite WAL hoặc Supabase PostgREST phía server) + SSE `GET /api/events` + `GET /api/config` + tự nạp `.env`.
3. **Chế độ Offline / Lưu tại máy:**
   - Cho phép xem & chỉnh sửa lịch khi mất mạng, tự đồng bộ khi có Internet, và có nút 1-click **☁️ Đăng nhập Cloud & Đồng bộ ĐT** (`#upgradeToCloudSidebarBtn`) cho người dùng đang ở chế độ `Tại máy` tự động đưa toàn bộ dữ liệu cục bộ lên Cloud.

---

## 3. Các File Đã Sửa & Tạo Mới

- **Chỉnh sửa:**
  - [index.html](file:///c:/Users/anhqu/Downloads/TKB/index.html) & [TKB (QLHT).html](file:///c:/Users/anhqu/Downloads/TKB/TKB%20(QLHT).html) (đồng bộ 100% byte-for-byte, cùng SHA-256)
  - [server.py](file:///c:/Users/anhqu/Downloads/TKB/server.py)
  - [sw.js](file:///c:/Users/anhqu/Downloads/TKB/sw.js) (cache `qlht-static-v3`)
  - [tests/test_html.py](file:///c:/Users/anhqu/Downloads/TKB/tests/test_html.py), [tests/test_fap_import_live.py](file:///c:/Users/anhqu/Downloads/TKB/tests/test_fap_import_live.py), [tests/test_import_modal.py](file:///c:/Users/anhqu/Downloads/TKB/tests/test_import_modal.py)
- **Tạo mới:**
  - [supabase_cloud_direct.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_cloud_direct.sql) (Schema Direct Cloud + RLS + Realtime dùng tiền tố `tkb_*`, không xung đột với QEnglish)
  - [supabase_schema.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_schema.sql) (Schema 13 bảng cho backend Python admin mode)
  - [api/config.js](file:///c:/Users/anhqu/Downloads/TKB/api/config.js), [api/health.js](file:///c:/Users/anhqu/Downloads/TKB/api/health.js), [vercel.json](file:///c:/Users/anhqu/Downloads/TKB/vercel.json), [.env.example](file:///c:/Users/anhqu/Downloads/TKB/.env.example)
  - [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py), [migrations/migrate_v3_to_v4.py](file:///c:/Users/anhqu/Downloads/TKB/migrations/migrate_v3_to_v4.py)
  - [tests/test_cloud_sync_v2.py](file:///c:/Users/anhqu/Downloads/TKB/tests/test_cloud_sync_v2.py)
  - Tài liệu: [PROJECT_AUDIT.md](file:///c:/Users/anhqu/Downloads/TKB/PROJECT_AUDIT.md), [DATABASE_SCHEMA.md](file:///c:/Users/anhqu/Downloads/TKB/DATABASE_SCHEMA.md), [DEPLOYMENT_GUIDE.md](file:///c:/Users/anhqu/Downloads/TKB/DEPLOYMENT_GUIDE.md), [SECURITY_CHECKLIST.md](file:///c:/Users/anhqu/Downloads/TKB/SECURITY_CHECKLIST.md), [TEST_REPORT.md](file:///c:/Users/anhqu/Downloads/TKB/TEST_REPORT.md), [EDUMATE_CLOUD_UPGRADE_REPORT.md](file:///c:/Users/anhqu/Downloads/TKB/EDUMATE_CLOUD_UPGRADE_REPORT.md), [TKB_UPGRADE_REPORT.md](file:///c:/Users/anhqu/Downloads/TKB/TKB_UPGRADE_REPORT.md)

---

## 4. Các Chức Năng Được Giữ Nguyên

- Phong cách giao diện Dark/Light Mode của QLHT, bảng lưới 7 ngày (Thứ 2 → Chủ nhật) × **8 tiết cố định (`07:00–21:00`)**.
- Quản lý danh sách môn học gắn `courseId` (phân biệt trùng mã như `VOV114`), bảng 36+ màu + chọn HEX + tự động cân bằng tương phản chữ + xóa môn 3 chế độ an toàn.
- Chế độ xem Lưới tuần, Danh sách (Agenda), Hôm nay (Day), Bài tập & Deadline, Lịch thi, Focus Pomodoro, Xuất/Nhập JSON, Xuất `.ics`, và liên kết QR `#sync=`.

---

## 5. Các Chức Năng Được Sửa & Dọn Dẹp

- **Loại bỏ hoàn toàn khu vực nhập lịch FAP cũ (Phần 9):** Đã gỡ nút sidebar `#btnSideImport`, nút header `#openImportModalBtn`, modal `#importModal` (Bookmarklet FAP, đọc clipboard FAP, paste web cũ, lệnh FAP console) và hơn 21 KB mã importer cũ — chỉ giữ quy trình nhập lịch thủ công gọn nhẹ (`+ Thêm lịch`).
- **Sửa lỗi không đăng nhập được trên điện thoại / GitHub Pages:** Loại bỏ phụ thuộc bắt buộc `http://localhost:8080`, tự động bật Supabase Cloud 24/7 qua HTTPS/WSS.
- **Chuẩn hóa múi giờ `Asia/Ho_Chi_Minh`:** Cập nhật `todayKey()` dùng `Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' })`, kết hợp tính ngày/tuần bằng UTC ISO (`DAY_MS`) không lệch ngày do timezone.
- **Sửa xung đột khi sửa đồng thời các trường con `rule.moved`:** Cả backend (`_merge_moved_map`) và Direct Cloud (`threeWayMergeTimetableStates`) đều tự hợp nhất khác trường (`room` vs `slot`) và mở `#conflictModal` khi sửa trùng trường.

---

## 6. Các Chức Năng Mới

1. **Đăng nhập Cloud 24/7 trực tiếp qua Supabase (`SupabaseDirectClient`):** Đăng ký, Đăng nhập Email, Gửi lại email xác minh, Quên mật khẩu qua email, đặt lại mật khẩu từ link email, tự refresh JWT.
2. **Nút 1-click `☁️ Đăng nhập Cloud & Đồng bộ ĐT`** ngay trên sidebar khi đang dùng chế độ `Tại máy (Offline)`, giúp tải toàn bộ lịch đang có trên laptop lên Cloud ngay lập tức.
3. **Kéo thả di chuyển buổi học trực tiếp trên lưới (`draggable="true"` + `#dragDropScopeModal`):** Kéo buổi học sang ngày/tiết khác, hỏi rõ phạm vi (*1 buổi / Từ buổi này trở đi / Toàn bộ chuỗi*), kiểm tra trùng tiết & trùng lịch thi, ghi thật vào DB và đồng bộ Real-time.
4. **Sao chép lịch thông minh có lọc từng môn (`#copySubjectsFilterGroup`):** Chọn chính xác những môn muốn sao chép theo ngày/tuần, xem trước danh sách trùng và chọn Bỏ qua / Thay thế.
5. **Chế độ xem Tháng (`month`)** + **Hoàn tác 20 bước (`#undoBtn`)** + **Dark / Light / Auto**.
6. **Trung tâm thông báo (`#notifModal`)**, **Lịch sử chỉnh sửa (`#auditHistoryModal`)**, **Cloud Backups & Nhập JSON xem trước (`#backupsModal`, `#jsonRestoreModal`)**, **Quản lý thiết bị & thu hồi phiên từ xa (`#accountSecurityModal`)**.

---

## 7. Cơ Chế Đăng Nhập Đa Thiết Bị

- **Cloud Mode (Supabase Auth):** Mỗi thiết bị có `deviceId` riêng (`qlht-device-id`) đăng ký vào `tkb_user_devices` kèm tên máy/trình duyệt. Đăng nhập trên iPhone/PC/Laptop chạy song song độc lập; đăng xuất dùng `POST /auth/v1/logout?scope=local` nên không làm văng máy khác. Thu hồi thiết bị từ xa đặt `is_revoked = true` và đẩy qua Realtime WebSocket.
- **Python Server Mode:** Hỗ trợ nhiều phiên song song trong bảng `sessions`, danh sách thiết bị `GET /api/auth/sessions` và thu hồi tức thì qua SSE `session_revoked`.

---

## 8. Kiến Trúc Cloud

- **Frontend Hosting:** GitHub Pages (`https://anhquan06122008-jpg.github.io/TKB/`) và sẵn sàng deploy 1-click lên **Vercel** thông qua [vercel.json](file:///c:/Users/anhqu/Downloads/TKB/vercel.json), [api/config.js](file:///c:/Users/anhqu/Downloads/TKB/api/config.js), [api/health.js](file:///c:/Users/anhqu/Downloads/TKB/api/health.js).
- **Auth, Database & Realtime:** **Supabase** (Auth + PostgreSQL + RLS + Realtime WebSocket) hoạt động 24/7 qua HTTPS/WSS độc lập hoàn toàn với máy tính cá nhân.

---

## 9. Cơ Chế Real-time Sync

- **Supabase Direct Mode:** Mở Phoenix WebSocket tới `wss://<project>.supabase.co/realtime/v1/websocket`, subscribe `postgres_changes` cho `tkb_user_snapshots` và `tkb_user_devices` (lọc `user_id=eq.<uid>`), heartbeat 25s, tự kết nối lại exponential backoff và safety poll 45s.
- **Python Server Mode:** Kênh SSE `GET /api/events` đẩy delta theo `user_id`, lọc chống lặp vòng theo `originDeviceId` và `mutationId`.
- **Hiển thị 5 trạng thái đồng bộ:** `Đã đồng bộ` / `Realtime Cloud`, `Đang đồng bộ`, `Ngoại tuyến (N chờ)`, `Xung đột`, `Lỗi đồng bộ`.

---

## 10. Database & Migration

- **Cloud Direct Schema ([supabase_cloud_direct.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_cloud_direct.sql)):** 5 bảng `tkb_user_profiles`, `tkb_user_snapshots`, `tkb_user_devices`, `tkb_user_backups`, `tkb_audit_logs` gắn `user_id uuid references auth.users(id) on delete cascade` + RLS `auth.uid() = user_id` + `supabase_realtime`.
- **SQLite v4 Migration ([migrations/migrate_v3_to_v4.py](file:///c:/Users/anhqu/Downloads/TKB/migrations/migrate_v3_to_v4.py)):** Đã chạy thật trên `database.db`, tự sao lưu `database.db.v3_backup_20261115_164614.bak` và đối chiếu 1:1 đạt `"verified": true` (`5 courses`, `29 rules`, `1 task`, `0 missingCourseIds`).

---

## 11. Logic Lịch Học Lặp

- Mỗi quy tắc lặp lưu `from`, `to`, `wd` (`1..7`), `slot` (`1..8`), `skip[]` (các ngày hủy riêng lẻ), `moved{}` (ghi đè từng ngày như đổi tiết/phòng/ghi chú).
- Hàm `occOn(r, k)` và `occurrences(r, a, b)` sinh chính xác mọi buổi học hợp lệ trong khoảng `[from, to]` (đã kiểm thử đầy đủ PEN301 từ `02/11/2026` đến `17/12/2026`: đúng 34 buổi trải khắp 7 tuần, không bỏ sót tuần nào, không tạo lịch ngoài phạm vi).

---

## 12. Logic Chuyển Tuần

- Tính toán tuần theo ngày thực tế bằng `mondayKey`, `addDays`, `isoWeek` trên trục UTC ISO (`T00:00:00Z`) kết hợp `todayKey` theo múi giờ `Asia/Ho_Chi_Minh`.
- Hỗ trợ chuyển tuần trước/tuần hiện tại/tuần sau, nhảy tới ngày bất kỳ (`#datePickerJump`), chuyển tháng (`month`), qua tháng, qua năm (`2026-12-31 → 2027-01-01`) và năm nhuận (`2028-02-28 → 2028-02-29 → 2028-03-01`).

---

## 13. Quản Lý Môn Học & Màu Sắc

- Danh sách môn độc lập theo tài khoản (`courseId`), tìm kiếm & lọc môn, tạo môn mới ngay trong form `+ Thêm lịch` hoặc chọn môn có sẵn.
- Bảng 36+ màu chuẩn + HEX picker tự do + gợi ý tránh trùng màu + tính tương phản chữ tự động; đổi màu môn cập nhật đồng bộ tức thì toàn bộ TKB; xóa môn đang có lịch luôn hiển thị 3 phương án an toàn.

---

## 14. Offline Mode

- Cache PWA qua [sw.js](file:///c:/Users/anhqu/Downloads/TKB/sw.js) (`qlht-static-v3`) và lưu cục bộ tức thì vào `localStorage`.
- Hàng đợi thao tác bền vững (`qlht-sync-queue-<uid>`) kèm `opId` chống trùng lặp; tự động đồng bộ bù khi có Internet trở lại; 3-way merge + `#conflictModal` khi có chỉnh sửa song song trùng trường.

---

## 15. Bảo Mật

- Mật khẩu băm `PBKDF2-HMAC-SHA256` 100.000 vòng (Python server) hoặc quản lý bởi Supabase Auth (Cloud Mode); không lưu mật khẩu thuần.
- Không lộ `SUPABASE_SERVICE_ROLE_KEY` hay `VAPID_PRIVATE_KEY` trong frontend hoặc `/api/config` (được kiểm tra tự động ở `test_06` & `test_07`).
- Phân quyền tuyệt đối theo `user_id` phía server và PostgreSQL RLS `auth.uid() = user_id`; `.gitignore` loại trừ `.env`, `*.db`, `*.bak`.

---

## 16. Kết Quả Từng Bài Test Thực Tế

| Bài test | Phạm vi đã chạy thực tế | Kết quả |
|---|---|---|
| Python Test Suite (`unittest discover tests -v`) | 35 test (`test_backend`, `test_cloud_sync_v2`, `test_edit_scope`, `test_engine`, `test_fap_import_live`, `test_html`, `test_ics`, `test_import_modal`, `test_pen301_scheduler`, `test_qlht_and_palette`, `test_slots`) | **35 / 35 PASS (`OK` trong `3.742s`)** |
| TEST 1, 2, 5, 7, 8, 9, 11, 12 — Edge CDP 2 thiết bị (`e2e_edge_cdp.py`) | Laptop (`1280x800`) + iPhone (`390x844`) thật trên Microsoft Edge Headless: Đăng ký, Đăng nhập 2 máy, Real-time SSE không F5, Offline queue + 3-way auto-merge, 409 Conflict Modal, Month View, Di chuyển, Undo, Copy Week, Theme, Notif, Audit, Backups, Thu hồi phiên, Responsive Desktop/Tablet/Mobile, 0 JS exception | **7 / 7 nhóm PASS (`exit code 0`)** |
| TEST 3 & 4 — Lịch lặp PEN301 (`02/11/2026–17/12/2026`), chuyển tháng/năm/năm nhuận | `test_pen301_scheduler.py` (34 buổi đúng đủ 7 tuần, qua năm) + `test_fap_import_live.py` (năm nhuận `2028-02-29`, chuyển năm `2026→2027`, gỡ sạch FAP) | **PASS 100%** |
| TEST 10 — Cloud 24/7 trên host tĩnh không cần Python server (`e2e_supabase_direct_smoke.py`) | Mở `index.html` từ HTTP tĩnh thuần trên mobile `390x844` -> tự động gọi `/api/config` Cloud -> bật banner `Supabase Cloud 24/7`, đổi form sang Email, mở form Reset Email, 0 JS exception | **PASS (`exit code 0`)** |

---

## 17. GitHub Commit Hash

- **Code & Infrastructure Commit:** `cd1aa34b30c853985bb000e7a1a4c4720a4cc767` (nhánh `main`, đẩy lên `https://github.com/anhquan06122008-jpg/TKB.git`).
- **Production Cloud Endpoint Cutover:** Cập nhật `DEFAULT_CLOUD_CONFIG_URL` sang trực tiếp `https://tkb-taupe.vercel.app/api/config` để TKB hoàn toàn độc lập với QEnglish.

---

## 18. URL Production & Trạng Thái Vercel / Supabase (Đã Xác Minh Trực Tiếp)

- **Vercel Production URL (Khuyên dùng chính thức 24/7):** `https://tkb-taupe.vercel.app`
  - `GET https://tkb-taupe.vercel.app/api/health` -> **HTTP 200**: `{"ok": true, "status": "healthy", "app": "QLHT / EduMate TKB", "runtime": "vercel-serverless", "supabase": {"configured": true, "reachable": true}}`
  - `GET https://tkb-taupe.vercel.app/api/config` -> **HTTP 200**: `{"ok": true, "app": "QLHT / EduMate TKB", "authConfigured": true, "supabaseUrl": "https://tlgjhakqijpnjnvtpzoj.supabase.co"}`
- **GitHub Pages Production URL:** `https://anhquan06122008-jpg.github.io/TKB/` (tự động kết nối tới `https://tkb-taupe.vercel.app/api/config` và hiển thị banner `☁️ Cloud 24/7 đã bật (Supabase)`).
- **Supabase Cloud (`tlgjhakqijpnjnvtpzoj`):**
  - Đã chạy thành công [supabase_cloud_direct.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_cloud_direct.sql), xác nhận tạo đủ 5 bảng `tkb_user_profiles`, `tkb_user_snapshots`, `tkb_user_devices`, `tkb_user_backups`, `tkb_audit_logs` kèm RLS và Realtime.
  - Xác nhận toàn bộ các bảng của QEnglish (`user_study_snapshots`, `qenglish_user_snapshots`, `user_profiles`, `user_devices`, `user_materials`, `user_writing_drafts`, `user_writing_submissions`) còn nguyên vẹn và `https://q-english.vercel.app/api/health` đạt `status: "healthy"`.
  - Đã lưu Redirect URLs gồm cả `https://q-english.vercel.app/**`, `https://anhquan06122008-jpg.github.io/TKB/**`, và `https://tkb-taupe.vercel.app/**`.

---

## 19. Thao Tác Duy Nhất Bạn Cần Làm Trên Laptop / iPhone Để Đẩy Lịch Hiện Tại Lên Cloud

1. Trên **Laptop** (nơi đang có lịch trong `Anh Quân (Tại máy)`): tải lại trang (`Ctrl + Shift + R`) -> bấm nút **`☁️ Đăng nhập Cloud & Đồng bộ ĐT`** ở cột trái -> đăng nhập bằng Email & Mật khẩu của bạn (dùng luôn tài khoản Email đã có trên QEnglish). Toàn bộ các môn học hiện có trên laptop sẽ tự động tải lên Cloud `tkb_user_snapshots`.
2. Trên **iPhone / mọi máy khác**: mở **`https://tkb-taupe.vercel.app`** (hoặc `https://anhquan06122008-jpg.github.io/TKB/`) -> đăng nhập cùng Email & Mật khẩu đó -> nhận đủ toàn bộ lịch học và đồng bộ Real-time kể cả khi tắt laptop.

---

## 20. Những Phần Chưa Thể Kiểm Thử Trực Tiếp Trong Sandbox

- Đăng nhập bằng mật khẩu cá nhân của tài khoản thật `anhquan06122008@gmail.com` trên điện thoại vật lý của bạn (không bao giờ yêu cầu hay nhập mật khẩu riêng của người dùng).
- Đẩy thông báo Web Push khi đóng hẳn trình duyệt (tùy chọn nâng cao cần cấu hình thêm khóa `VAPID_PUBLIC_KEY`/`VAPID_PRIVATE_KEY` và gói `pywebpush`).

---

## 21. Chi Phí Cloud Dự Kiến

- **GitHub Pages / Vercel Hobby:** **\$0 / tháng** (Miễn phí cho dự án cá nhân).
- **Supabase Free Tier:** **\$0 / tháng** (500 MB PostgreSQL, 50.000 MAU Auth, Realtime WebSocket — dư sức dùng chung cho cả QEnglish và TKB cá nhân).
- **Tổng chi phí vận hành dự kiến:** **\$0 / tháng**.
