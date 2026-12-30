# TikTok Phòng Trọ Studio — Compliant Anti-Spam Auto-Poster

Local-first web studio (`FastAPI + SQLite WAL + APScheduler + FFmpeg + React/Vite`) cho quy trình quản lý kho phòng, kiểm duyệt chống spam 5 lớp, chuẩn hóa video sạch và xuất bản video review phòng trọ lên TikTok với **3 chế độ chính thức** — nổi bật là **Cách 2: PC Web Studio Handoff (`$0` tuyệt đối, độ an toàn kênh cao nhất)**.

## 3 Chế độ Đăng bài Chính thức

1. **Cách 2 — PC Web Studio Handoff (`WEB_STUDIO_HANDOFF` — Khuyên dùng, `$0` mãi mãi):**
   - **Không cần TikTok API Key, không cần Audit, không dùng bot/auto-click trình duyệt.**
   - Hệ thống vẫn chạy trọn bộ Anti-Spam 5 lớp, FFmpeg clean normalization, xoay caption 6 góc, Golden Slot + Jitter + Multi-Account Stagger và quản lý Room Cooldown / Daily Cap.
   - Gom chuẩn bị cả tuần (**7–10 ngày**) chỉ bằng 1 bấm; tới từng bài chỉ cần bấm **1 nút** để tự động copy full caption + mở sẵn `https://www.tiktok.com/tiktokstudio/upload` + mở Explorer chọn sẵn file MP4 sạch để kéo thả và **Schedule** (`15 phút – 10 ngày`, quyền xem `Everyone`) trực tiếp trên web chính chủ TikTok.
2. **Mode A — Inbox Draft (`INBOX_DRAFT`, `video.upload`):**
   - Chạy qua TikTok Content Posting API v2 không cần chờ Direct Post Audit; đẩy video vào Hộp thư Nháp trên App TikTok kèm thông báo Telegram/Webhook (giới hạn an toàn `<= 4` draft chờ / 24h).
3. **Mode B — Direct Post (`DIRECT_POST`, `video.publish`):**
   - Tích hợp giao diện tuân thủ TikTok UX Guidelines (`/v2/post/creator_info/query/`, chọn tay privacy không mặc định, interaction toggles, Commercial Content Disclosure, Music Usage Confirmation) sẵn sàng cho TikTok Developer Audit.

## Bộ lọc Anti-Spam 5 lớp & Lập lịch Tự nhiên

- **Lớp 1 — Media QA & Anti-Slideshow:** Kiểm tra khung dọc 9:16, thời lượng (`>= 8s`, tối ưu `15–60s`), audio, xóa metadata ứng dụng thứ 3 (`CapCut`/`Douyin`/`TikTok`), phát hiện slideshow ảnh tĩnh qua phân tích chuyển động 2 tầng (evenly-spaced + burst pairs `0.22s`).
- **Lớp 2 — Chống trùng lặp (SHA-256 + Keyframe dHash 90 ngày):** Chặn file trùng y hệt và video xuất lại/lật gương so với kho 90 ngày trên mọi phòng và mọi kênh, kết hợp **Room Cooldown** (mặc định `14` ngày).
- **Lớp 3 — FFmpeg Clean Normalization:** Tự động xuất MP4 chuẩn `H.264 (High 4.1) / yuv420p / 1080x1920 @ 30fps / AAC 128k / -movflags +faststart` và xóa sạch metadata (`-map_metadata -1`).
- **Lớp 4 — Vietnamese Caption Linter & 6 góc Review:** Chặn số điện thoại (kể cả viết chữ/lách ký tự/homoglyph), từ khóa điều hướng ngoài (`Zalo/ZL/FB/Telegram/link`), CTA giục cọc, nhồi hashtag (`>10`), viết hoa quá đà và chặn lặp nội dung `>= 70%` so với 30 bài gần nhất.
- **Lớp 5 — Frame OCR & QR Scanner (tùy chọn):** Bật `ENABLE_FRAME_OCR=true` và cài `pip install -e ".[ocr]"` để quét SĐT, chữ Zalo, watermark và mã QR dính trên khung hình.
- **Human-like Cadence & Circuit Breaker:** Hỗ trợ `WARMUP` (1 bài/ngày, cách `>= 20h`) và `ESTABLISHED` (1–4 bài/ngày, giãn cách `>= 3.5h`), khung giờ vàng ICT + jitter, stagger đa kênh `>= 30 phút`, tự ngắt kênh `24h–48h` khi gặp lỗi API `spam_risk`/auth (riêng lỗi cục bộ của `WEB_STUDIO_HANDOFF` được cách ly hoàn toàn), và tự hủy job `QUEUED` / `READY_FOR_WEB_STUDIO` khi phòng chuyển sang **Đã thuê (`RENTED`)**.

## Tài liệu Đặc tả Chuyên sâu (`docs/`)

| Tài liệu | Nội dung chính |
| :--- | :--- |
| [01 — Kiến trúc Hệ thống](docs/01-system-architecture.md) | Stack local-first, ma trận so sánh 3 chế độ, sơ đồ Mermaid kiến trúc & luồng 3 pha `WEB_STUDIO_HANDOFF`, bảo mật đường dẫn & bảng cấu hình `.env`. |
| [02 — Đặc tả Chức năng Sản phẩm](docs/02-product-functional-spec.md) | Chi tiết ngưỡng Anti-Spam 5 lớp, thuật toán dHash/Jaccard, bộ lập lịch Golden Slot + Circuit Breaker và quy tắc khung `15m–10d` của Cách 2. |
| [03 — Đặc tả REST API & Database](docs/03-api-and-database-spec.md) | Tham chiếu đầy đủ tất cả REST endpoints (kèm Web Handoff endpoints, payload & mã lỗi), schema 6 bảng SQLite WAL, additive migrations và state machine `PostJob`. |
| [04 — SOP Vận hành Hàng tuần ($0)](docs/04-operations-weekly-sop.md) | Hướng dẫn thực hành từng bước từ cài đặt `start.ps1`, tạo kênh `$0`, kiểm duyệt video/caption đến quy trình gom lịch 7 ngày trong 5–10 phút. |

## Khởi chạy nhanh trên Windows

1. Sao chép cấu hình mẫu:
   ```powershell
   Copy-Item .env.example .env
   ```
   *(Dùng Cách 2 **`WEB_STUDIO_HANDOFF` ($0)** thì không cần điền TikTok API Key — chỉ cần chạy app và tạo kênh **PC Web Studio ($0)** trên UI. Nếu dùng `INBOX_DRAFT` hoặc `DIRECT_POST`, điền `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` từ https://developers.tiktok.com/ và tùy chọn Telegram Bot.)*

2. Khởi chạy 1 lệnh (tự build UI nếu chưa có và mở server tại `http://127.0.0.1:8000`):
   ```powershell
   .\start.ps1
   ```
   *(Truyền `.\start.ps1 -RebuildFrontend` nếu bạn vừa cập nhật mã nguồn frontend.)*

## Kiểm thử & Kiểm tra Build

**Backend (`pytest`):**
```powershell
cd backend
$env:TESTING = "1"
.\.venv\Scripts\pytest.exe -v
```

**Frontend (`TypeScript` & `Vite` production bundle):**
```powershell
cd frontend
npx tsc -b --noEmit
npm run build
```
