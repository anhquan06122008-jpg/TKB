# TEST_REPORT.md — Báo Cáo Kiểm Thử Toàn Diện EduMate 2.0 / QLHT

**Ngày thực thi:** 15/11/2026  
**Môi trường:** Windows · Python (`C:\msys64\ucrt64\bin\python.exe`) · Microsoft Edge Headless (`msedge.exe` qua CDP WebSocket thuần stdlib).

---

## 1. Tổng Kết Kiểm Thử

| Bộ kiểm thử | Lệnh chạy | Kết quả | Chi tiết |
|---|---|---|---|
| Python Unit & API Integration Suite (`tests/`) | `python -m unittest discover tests -v` | **35 / 35 PASS (`OK` trong 2.925s)** | 0 lỗi, 0 bỏ qua |
| Live Two-Device Edge Headless E2E (CDP) | `e2e_edge_cdp.py` (Laptop 1280x800 + iPhone 390x844) | **7 / 7 nhóm E2E PASS (`exit code 0`)** | 0 JS uncaught exceptions, 0 horizontal overflow |
| Di trú dữ liệu thực tế `database.db` (v3 -> v4) | `migrations/migrate_v3_to_v4.py --db database.db` & `--verify-only` | **`verified: true`, `matched: true`** | Bảo toàn `5 courses`, `29 rules`, `1 task`, `0 missingCourseIds` |

---

## 2. Chi Tiết Bộ Kiểm Thử Python (`unittest discover tests -v` — 35 tests)

- **Kiểm thử Cloud Sync v2 & Bảo mật ([tests/test_cloud_sync_v2.py](file:///c:/Users/anhqu/Downloads/TKB/tests/test_cloud_sync_v2.py)):**
  - `test_01_sse_realtime_and_user_isolation`: Xác minh kết nối SSE `/api/events`, đẩy delta real-time từ `laptop_a` tới `phone_a` trong cùng tài khoản và cô lập hoàn toàn User B (không nhận bất kỳ sự kiện nào của User A).
  - `test_02_disjoint_field_merge_and_conflict_resolution`: Kiểm chứng hợp nhất khác trường (`room` vs `slot` và sub-field `moved.2026-11-11.room` vs `moved.2026-11-11.slot`), idempotency theo `opId`, trả HTTP `409` khi sửa trùng trường (`room` và `moved.2026-11-11.room`), và ghi đè có chọn lọc (`forceResolution: "overwrite"`).
  - `test_03_recovery_reset_sessions_audit_and_backups_isolation`: Từ chối Recovery Key sai (`401`), cho phép khôi phục mật khẩu bằng Recovery Key hợp lệ (`200`), thu hồi phiên cũ, chặn User B xem/khôi phục backup hoặc thu hồi phiên của User A (`404`), chặn request chưa xác thực (`401`).
  - `test_04_due_notifications_asia_hcm`: Đánh giá nhắc trước giờ học 15 phút theo múi giờ `Asia/Ho_Chi_Minh` (`06:45+07:00` cho tiết 1 `07:00`, trả rỗng khi qua giờ).
  - `test_05_non_destructive_v3_migration_parity`: Xác nhận tự tạo bản sao lưu `.v3_backup_*.bak` trên bản copy dữ liệu v3, đối chiếu 1:1 `courses`/`rules`/`tasks` và tính idempotent ở lần chạy thứ hai (`migratedUsers: 0`).
  - `test_06_frontend_edumate2_markers_and_zero_secrets`: Kiểm tra toàn bộ DOM ID & API marker mới và xác nhận frontend không chứa `SUPABASE_SERVICE_ROLE_KEY`, `VAPID_PRIVATE_KEY`, hay `service_role`.
- **Các bộ hồi quy hiện có (đều PASS sau mọi chỉnh sửa):**
  - `test_backend.py`: `test_auth_and_isolation`, `test_health_check`.
  - `test_html.py`: `test_html_parsing` (StrictHTMLParser).
  - `test_qlht_and_palette.py` (7 tests): đồng bộ byte-for-byte giữa [index.html](file:///c:/Users/anhqu/Downloads/TKB/index.html) và [TKB (QLHT).html](file:///c:/Users/anhqu/Downloads/TKB/TKB%20(QLHT).html), cuộn đủ 8 tiết, hệ thống >=30 màu + contrast, giữ đa tiết, thương hiệu `QLHT`, liên kết `courseId` & `VOV114`, luồng Offline/PWA/`#sync=`.
  - `test_engine.py`, `test_edit_scope.py`, `test_pen301_scheduler.py`, `test_fap_import_live.py`, `test_import_modal.py`, `test_ics.py`, `test_slots.py`.

---

## 3. Chi Tiết Kiểm Thử Trình Duyệt Thực Tế 2 Thiết Bị (Microsoft Edge Headless CDP)

Hai ngữ cảnh trình duyệt độc lập kết nối đồng thời vào server thật (`ThreadedTCPServer`): **Laptop (`1280x800`)** và **iPhone (`390x844`, mobile emulation)**.

- **`[PASS] E2E-A`:** Đăng ký tài khoản mới trên Laptop, xác nhận `#recoveryShowModal` hiển thị mã `QLHT-...`, Phone đăng nhập vào cùng tài khoản, Laptop thêm môn `EDG101` -> Phone nhận trực tiếp qua **SSE `/api/events`** và hiển thị ngay không cần reload trang.
- **`[PASS] E2E-B`:** Phone chuyển chế độ mất mạng (`Network.emulateNetworkConditions offline: true`), huy hiệu chuyển `offline_pending`; Laptop sửa phòng `LAB-L1` ngày `2026-11-11`; Phone (khi offline) sửa tiết -> `6` trên cùng ngày `2026-11-11`; khi Phone có mạng lại, hàng đợi tự replay và server tự động hợp nhất 3 chiều (`LAB-L1` + `Tiết 6`), đẩy SSE về Laptop.
- **`[PASS] E2E-C`:** Tạo xung đột thật khi Phone online và Laptop offline cùng sửa trường phòng học ngày `2026-11-09` (`P-CONF` vs `L-CONF`). Khi Laptop online, server trả HTTP `409`, UI chuyển trạng thái `conflict` và tự mở `#conflictModal`; chọn `Giữ bản Máy này` -> đồng bộ thành công `L-CONF` sang Phone qua SSE.
- **`[PASS] E2E-D`:** Chuyển **Chế độ Tháng (`month`)** xác nhận có `.month-chip`, di chuyển buổi học sang tuần `2026-11-23`, bấm `#undoBtn` hoàn tác về `2026-11-09`, và chạy **Sao chép lịch thông minh** tuần `2026-11-09` -> `2026-11-23`.
- **`[PASS] E2E-E`:** Chuyển giao diện `light` & `auto`, mở Notification Center (`#notifTestBtn`), kiểm tra `#auditHistoryModal` (`GET /api/audit`), tạo Snapshot trong `#backupsModal` (`POST /api/backups`).
- **`[PASS] E2E-F`:** Từ Laptop mở `#openAccountSecBtn` -> bấm thu hồi phiên của Phone (`POST /api/auth/sessions/revoke`); Phone nhận `401` qua sự kiện `session_revoked` / `/api/auth/me` và lập tức bị đưa về `#authGateScreen`.
- **`[PASS] E2E-G`:** Kiểm tra layout trên 3 độ rộng màn hình Desktop (`1280x800`), Tablet (`768x1024`), Mobile (`390x844`) đều không tràn ngang (`scrollWidth <= innerWidth + 2`) và **0 uncaught JS exception** (đã loại trừ log HTTP 401 có chủ đích ở bước thu hồi phiên E2E-F).

---

## 4. Các Phạm Vi Chưa Kiểm Chứng Trực Tiếp Trong Sandbox

- Kết nối tới project Supabase thật qua Internet (do chưa có `SUPABASE_URL` và `SUPABASE_SERVICE_ROLE_KEY` trong môi trường sandbox).
- Gửi Web Push thật tới trình duyệt đang đóng tab hoàn toàn (do chưa cấu hình `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` và chưa cài gói `pywebpush`).
