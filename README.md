# TikTok Phòng Trọ Studio — Compliant Anti-Spam Auto-Poster

Local-first web studio (`FastAPI + SQLite WAL + APScheduler + FFmpeg + React/Vite`) cho quy trình quản lý, kiểm duyệt chống spam và tự động đẩy video review phòng trọ lên TikTok qua **TikTok Content Posting API v2 chính thức**.

## Tính năng cốt lõi

1. **Bộ lọc Anti-Spam 5 lớp chuyên biệt cho mảng phòng trọ:**
   - **Media QA & Anti-Slideshow:** Kiểm tra tỷ lệ dọc 9:16, thời lượng, audio, xóa metadata ứng dụng thứ 3 (CapCut/Douyin/TikTok), phát hiện video ảnh tĩnh (slideshow) qua sai khác chuyển động khung hình.
   - **Chống trùng lặp (SHA-256 + Perceptual Keyframe dHash):** Chặn cả file trùng y hệt lẫn video đã xuất lại/nén lại so với kho 90 ngày trên tất cả các kênh, kết hợp **Room Cooldown** (mặc định 14 ngày).
   - **FFmpeg Clean Normalization:** Tự động xuất MP4 chuẩn `H.264 / yuv420p / AAC 128k / -movflags +faststart` (`moov` atom đầu file) đúng yêu cầu TikTok API.
   - **Vietnamese Caption Linter & 6 góc Review:** Chặn số điện thoại (kể cả viết cách/lách chữ), từ khóa điều hướng ngoài (`Zalo/ZL/FB/Telegram/link`), CTA giục cọc, nhồi hashtag (>10), viết hoa quá đà và chặn lặp nội dung `>= 70%` so với 30 bài gần nhất.
   - **Frame OCR tùy chọn:** Bật `ENABLE_FRAME_OCR=true` và cài thêm `pip install -e ".[ocr]"` để quét SĐT, chữ Zalo, watermark và mã QR dính trên khung hình.
2. **TikTok Content Posting API v2 (Hybrid Dual-Mode):**
   - **Mode A — Inbox Draft (`video.upload`):** Chạy ngay trên kênh Public không cần chờ Audit; đẩy video vào Hộp thư Nháp TikTok kèm thông báo Telegram/UI để copy caption 1 chạm và ghép nhạc trend native.
   - **Mode B — Direct Post (`video.publish`):** Tích hợp giao diện tuân thủ đầy đủ TikTok UX Guidelines (`/v2/post/creator_info/query/`, chọn tay privacy không mặc định, interaction flags, Commercial Content Disclosure, Music Usage Confirmation) sẵn sàng cho TikTok Developer Audit.
3. **Lập lịch tự nhiên & Circuit Breaker:**
   - Hỗ trợ chế độ Warmup (1 bài/ngày, cách nhau >= 20h) và Ổn định (1–3 bài/ngày, giãn cách >= 3.5h), khung giờ vàng ICT + jitter ngẫu nhiên, staggering đa kênh >= 30 phút, giới hạn <= 4 draft chờ/24h.
   - Tự động ngắt kênh khi gặp lỗi `spam_risk` (48h) hoặc 2 lỗi liên tiếp (24h), tự hủy lịch nếu phòng chuyển sang trạng thái **Đã thuê**.

## Khởi chạy nhanh trên Windows

1. Sao chép cấu hình mẫu:
   ```powershell
   Copy-Item .env.example .env
   ```
   *(Điền `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` từ https://developers.tiktok.com/ và tùy chọn Telegram Bot để nhận thông báo đẩy nháp. Bạn cũng có thể tạo kênh **Sandbox cục bộ** ngay trên UI để test toàn bộ bộ lọc Anti-Spam mà chưa cần Key.)*

2. Khởi chạy 1 lệnh (tự build UI nếu chưa có và mở server tại `http://127.0.0.1:8000`):
   ```powershell
   .\start.ps1
   ```

## Kiểm thử tự động

```powershell
cd backend
$env:TESTING = "1"
.\.venv\Scripts\pytest.exe -v
```
