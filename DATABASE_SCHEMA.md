# DATABASE_SCHEMA.md — Thiết Kế Cơ Sở Dữ Liệu Cloud Chuẩn Hóa (v4)

**Tệp liên quan:** [supabase_schema.sql](file:///c:/Users/anhqu/Downloads/TKB/supabase_schema.sql), [cloud_store.py](file:///c:/Users/anhqu/Downloads/TKB/cloud_store.py), [migrations/migrate_v3_to_v4.py](file:///c:/Users/anhqu/Downloads/TKB/migrations/migrate_v3_to_v4.py)

---

## 1. Chiến Lược Lưu Trữ Thống Nhất

`CloudStore` vận hành cùng một cấu trúc 13 bảng trên cả hai môi trường:
- **Local / Self-hosted (`sqlite-wal-local`):** SQLite 3 bật `PRAGMA journal_mode = WAL` và `PRAGMA foreign_keys = ON`.
- **Cloud PostgreSQL (`supabase-postgres-rest`):** Supabase PostgreSQL với `TIMESTAMPTZ`, `BOOLEAN`, các ràng buộc khóa ngoại `ON DELETE CASCADE` và **Row Level Security (RLS)** bật trên toàn bộ 13 bảng (`public.*`).

---

## 2. Danh Sách 13 Bảng Chuẩn Hóa

| # | Tên bảng | Khóa chính | Mục đích & Trường đồng bộ chính |
|---|---|---|---|
| 1 | `users` | `id` | Tài khoản người dùng (`username`, `email`, `password_hash`, `salt`, `display_name`, `recovery_code_hash`, `recovery_code_salt`, `created_at`, `updated_at`) |
| 2 | `sessions` | `token` | Phiên đăng nhập đa thiết bị (`user_id`, `device_id`, `device_name`, `user_agent`, `created_at`, `last_seen_at`, `expires_at`) |
| 3 | `password_resets` | `id` | Token đặt lại mật khẩu có thời hạn (`user_id`, `token_hash`, `expires_at`, `used_at`, `created_at`) |
| 4 | `courses` | `(user_id, id)` | Môn học nguồn duy nhất (`course_id`, `name`, `code`, `color`, `lecturer`, `from_date`, `to_date`, `version`, `field_versions_json`, `last_device_id`, `deleted_at`) |
| 5 | `schedule_rules` | `(user_id, id)` | Quy tắc lịch lặp & ngoại lệ từng buổi (`course_id`, `wd` 1–7, `slot` 1–8, `room`, `lecturer`, `notes`, `from_date`, `to_date`, `skip_json`, `moved_json`, `src`, `detached_color`, `detached_course_json`, `version`, `field_versions_json`, `deleted_at`) |
| 6 | `tasks` | `(user_id, id)` | Bài tập & Deadline (`title`, `course_id`, `deadline`, `priority`, `completed`, `reminder_offsets_json`, `notes`, `version`, `field_versions_json`, `deleted_at`) |
| 7 | `exams` | `(user_id, id)` | Lịch thi & Cột mốc (`subject_name`, `course_id`, `exam_date`, `exam_time`, `duration_min`, `room`, `seat`, `notes`, `reminder_offsets_json`, `version`, `field_versions_json`, `deleted_at`) |
| 8 | `user_settings` | `user_id` | Cấu hình cá nhân (`settings_json` gồm `theme` `dark/light/auto`, `university`, `semester`, cấu hình nhắc lịch, `version`, `field_versions_json`) |
| 9 | `audit_logs` | `id` | Nhật ký thay đổi theo tài khoản (`user_id`, `device_id`, `device_name`, `entity_type`, `entity_id`, `action`, `summary`, `before_json`, `after_json`, `created_at`) |
| 10 | `user_backups` | `id` | Bản sao lưu có phiên bản (`user_id`, `label`, `trigger_type`, `data_json`, `counts_json`, `created_at`) |
| 11 | `sync_ops` | `(user_id, op_id)` | Nhật ký idempotency chống thực thi trùng thao tác offline (`entity_type`, `entity_id`, `result_json`, `created_at`) |
| 12 | `push_subscriptions` | `id` | Đăng ký Web Push theo thiết bị (`user_id`, `device_id`, `endpoint`, `p256dh`, `auth_secret`, `user_agent`) |
| 13 | `schedules` | `user_id` | Bảng snapshot cũ (v3) giữ lại ở chế độ tương thích & rollback (`data_json`, `version`, `updated_at`, `migrated_v4_at`) |

---

## 3. Mô Hình Khóa Lạc Quan & Hợp Nhất Cấp Trường (`version` + `field_versions_json`)

- Mỗi bản ghi `courses`, `schedule_rules`, `tasks`, `exams`, `user_settings` có cột nguyên `version` (khởi đầu `1`) và JSON map `field_versions_json` lưu số phiên bản cập nhật gần nhất của từng trường.
- Riêng trường `moved` của `schedule_rules` (bản đồ ghi đè theo ngày `{ "YYYY-MM-DD": { slot, room, ... } }`) theo dõi thêm phiên bản ở mức nhánh con dạng `moved.<date>.<subfield>` (ví dụ `moved.2026-11-11.room`, `moved.2026-11-11.slot`) thông qua hàm `CloudStore._merge_moved_map`.
- **Quy tắc xử lý `POST /api/v2/sync/mutate`:**
  1. Kiểm tra `sync_ops(user_id, op_id)`: nếu `opId` đã từng áp dụng thành công, trả nguyên kết quả đã lưu (`idempotent: true`) mà không tăng `version`.
  2. Nếu `baseVersion == serverVersion`: áp dụng trực tiếp, tăng `serverVersion + 1`, cập nhật `_fv` cho các trường thay đổi.
  3. Nếu `baseVersion < serverVersion`: duyệt từng trường (hoặc từng khóa con trong `moved` khi có `baseFields.moved`) để kiểm tra `sfv > baseVersion` và giá trị khác nhau:
     - **Khác trường:** Tự động gộp 3 chiều, trả `status: "merged"`, ghi audit `action: "merge"`.
     - **Trùng trường hoặc `edit_vs_delete` / `delete_vs_edit`:** Trả HTTP `409` kèm danh sách xung đột để người dùng giải quyết ở `#conflictModal`.

---

## 4. Quy Trình Migration Không Phá Hủy v3 -> v4

Công cụ: [migrations/migrate_v3_to_v4.py](file:///c:/Users/anhqu/Downloads/TKB/migrations/migrate_v3_to_v4.py) và `CloudStore.migrate_legacy_v3_to_v4()`.

1. **Sao lưu trước khi đụng dữ liệu:** Tạo bản copy nhị phân `database.db.v3_backup_<YYYYMMDD_HHMMSS>.bak` khi phát hiện bản ghi `schedules` chưa gắn `migrated_v4_at`.
2. **Bảo toàn khóa liên kết:** Chuẩn hóa `courseId` cho toàn bộ môn học và gắn `courseId` tương ứng cho mọi `schedule_rules`, `tasks`, `exams` từ `sid`; bảo toàn quy tắc có cùng mã môn như `VOV114` hoặc quy tắc tách `detachedCourse`.
3. **Không xóa dữ liệu cũ:** Sử dụng upsert idempotent trên bảng v4 và giữ nguyên dòng v3 trong bảng `schedules` kèm dấu thời gian `migrated_v4_at`.
4. **Đối chiếu 1:1 sau migration (`verify_migration`):** So sánh đếm tổng `courses`, `rules`, `tasks`, `exams` giữa JSON gốc v3 và các bảng v4 thực tế; kiểm tra `missingCourseIds == 0`.
   - **Kết quả chạy trên `database.db` thật:** Tài khoản `6c2ea526d3e80244` đạt `expected = actual = {courses: 5, rules: 29, tasks: 1, exams: 0}`, `missingCourseIds: 0`, `"verified": true`.
