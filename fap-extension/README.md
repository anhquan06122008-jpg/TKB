# QLHT — FAP Auto-Sync Connector (v1.1.0 · Manifest V3)

Tiện ích trình duyệt nhẹ, **chỉ đọc (Read-Only)** giúp **tự động bắt lịch học & lịch thi ngay khi bạn mở FAP FPT** và đồng bộ thẳng vào **QLHT TKB** — không cần copy-paste, không lưu mật khẩu hay cookie, không vượt Cloudflare/CAPTCHA.

## Hỗ trợ trình duyệt
- **Cốc Cốc**: `coccoc://extensions/`
- **Google Chrome**: `chrome://extensions/`
- **Microsoft Edge**: `edge://extensions/`

## Cài đặt 1 lần duy nhất (20 giây)
1. Mở trang quản lý tiện ích (`coccoc://extensions/`, `chrome://extensions/` hoặc `edge://extensions/`).
2. Bật công tắc **Developer mode (Chế độ cho nhà phát triển)** ở góc trên phải.
3. Bấm **Load unpacked (Tải tiện ích đã giải nén)** và chọn thư mục `fap-extension` này.

## 2 chế độ hoạt động tự động
1. **Auto-Watcher (Tự bắt lịch khi mở trang FAP)**:
   - Mỗi khi bạn mở `https://fap.fpt.edu.vn/Report/ScheduleOfWeek.aspx` hoặc `ScheduleExams.aspx`, tiện ích tự đọc bảng lịch đã hiển thị trên màn hình và đẩy thẳng sang tab TKB (hoặc lưu sẵn để tự nạp ngay khi bạn mở TKB).
   - Không bao giờ bị Cloudflare chặn vì đọc trực tiếp trang bạn vừa mở.
2. **Quét đa tuần nền (4 tuần + Lịch thi)**:
   - Bấm **Đồng bộ ngay** trong mục **Đồng bộ FAP** của TKB (hoặc popup tiện ích) để tự động lấy 4 tuần liên tiếp + lịch thi và đồng bộ Cloud sang điện thoại.

## Cam kết bảo mật
- Chỉ yêu cầu quyền tối thiểu trên `fap.fpt.edu.vn` và địa chỉ TKB của bạn.
- Không đọc/lưu mật khẩu, không gửi dữ liệu học tập ra máy chủ bên thứ ba.
- Không ghi đè môn học, màu sắc hay chỉnh sửa cá nhân bạn đã tạo trong TKB.
