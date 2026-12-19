# QLHT — FAP Auto-Sync Connector (Chrome / Edge Extension)

Tiện ích đồng bộ **tự động, chỉ đọc (read-only)** từ cổng đào tạo FPT (`https://fap.fpt.edu.vn/`) sang hệ thống thời khóa biểu **QLHT TKB** mà **không cần copy-paste thủ công**, **không lưu mật khẩu FAP**, và **tuân thủ hoàn toàn bảo mật Cloudflare + Google/FEID SSO**.

## Cài đặt 1 lần duy nhất (15 giây trên Chrome hoặc Microsoft Edge)

1. Mở trình duyệt Chrome (`chrome://extensions`) hoặc Microsoft Edge (`edge://extensions`).
2. Bật công tắc **Developer mode (Chế độ dành cho nhà phát triển)** ở góc trên/trái.
3. Nhấn **Load unpacked (Tải tiện ích đã giải nén)** và chọn thư mục:
   `D:\Documents\Ai_independent\WEB\TKB\fap-extension`

## Cách sử dụng

1. Đăng nhập bình thường vào `https://fap.fpt.edu.vn/` bằng tài khoản FPT / FEID / Google trên trình duyệt.
2. Mở QLHT TKB (`https://tkb-taupe.vercel.app/` hoặc `http://localhost:8080`), vào mục **Đồng bộ FAP** ở thanh bên trái.
3. Nhấn **Đồng bộ ngay** (hoặc bật chế độ **Tự động đồng bộ**). Toàn bộ lịch học tuần hiện tại, các tuần kế tiếp và lịch thi sẽ tự động cập nhật vào TKB mà không ghi đè dữ liệu cá nhân của bạn.
