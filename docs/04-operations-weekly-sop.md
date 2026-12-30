# 04 — SOP Vận Hành Hàng Tuần 5–10 Phút ($0 Tuyệt Đối)

Quy trình chuẩn (*Standard Operating Procedure*) dưới đây dành cho người vận hành sử dụng **Cách 2: PC Web Studio Handoff (`WEB_STUDIO_HANDOFF`)** để kiểm duyệt video, sinh caption sạch, gom lịch cả tuần **7 ngày** chỉ trong **5–10 phút** trên máy tính với **chi phí $0 mãi mãi** và **không dùng bot tự động hóa trình duyệt**.

---

## Phần A: Thiết lập Ban đầu (Chỉ làm 1 lần)

### 1. Chuẩn bị môi trường trên Windows
1. Đảm bảo đã cài `FFmpeg` / `ffprobe` trong `PATH` hệ thống, Python virtual environment tại `backend\.venv`, và đã build/cài dependencies cho `frontend/`.
2. Tại thư mục gốc `e:\tools\tiktok-room-autoposter`, sao chép file cấu hình mẫu (nếu chưa có `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
   *(Với Cách 2 `$0`, bạn **không cần** điền `TIKTOK_CLIENT_KEY` hay `TIKTOK_CLIENT_SECRET`. Có thể điền thêm `TELEGRAM_BOT_TOKEN` và `TELEGRAM_CHAT_ID` nếu muốn nhận tin nhắn khi có job sẵn sàng bàn giao.)*
3. Khởi chạy hệ thống bằng 1 lệnh:
   ```powershell
   .\start.ps1
   ```
   Nếu có thay đổi mã nguồn giao diện, dùng `.\start.ps1 -RebuildFrontend`.
4. Mở trình duyệt PC (khuyên dùng Chrome/Edge đã đăng nhập sẵn tài khoản TikTok của bạn) truy cập **`http://127.0.0.1:8000`**.

### 2. Tạo kênh PC Web Studio ($0) trên tab **Kênh & Sức khỏe**
1. Quan sát 4 thẻ trạng thái ở đầu trang: kiểm tra mục **FFmpeg / Chuẩn hóa Video** báo **"Sẵn sàng (H.264 + faststart)"** và múi giờ là **`Asia/Ho_Chi_Minh`**.
2. Tại khung **$0 PC Web Studio Handoff**:
   - Nhập **Tên kênh TikTok** (ví dụ: `Trọ Xinh Bình Thạnh`).
   - Nhập **Quận trọng tâm** (ví dụ: `Quận Bình Thạnh`).
   - Bấm **Tạo kênh PC Web Studio ($0)**.
3. Kênh mới tạo sẽ mang nhãn `local_web • $0`, `Web Studio $0`, ở giai đoạn `WARMUP` (**1 bài/ngày**, giãn cách tối thiểu `20 giờ` / `1200 phút` trong planner, mặc định `min_gap_minutes = 210`).
   - *Lưu ý:* Với kênh mới tạo dưới 7–14 ngày, giữ nguyên `WARMUP (1 bài/ngày)`. Khi kênh đã ổn định và có lượt xem đều, đổi sang `Ổn định (2–3 bài/ngày)` (`ESTABLISHED`) ngay trên thẻ kênh.

---

## Phần B: Nhập Kho Phòng & Quay Video Thực tế

### 1. Thêm phòng vào tab **Kho Phòng Trọ**
- Có 2 cách nhập:
  - **Nhập từng phòng:** Điền `Mã phòng *` (ví dụ `BT-P25-302`), `Quận / Huyện *`, `Phường / Khu vực`, `Loại phòng`, `Giá thuê (VNĐ/tháng) *`, `Diện tích (m²)`, `Cooldown giãn cách (ngày)` (mặc định `14`), `Tiện ích`.
  - **Nhập hàng loạt qua CSV UTF-8:** Bấm **Import CSV hàng loạt** (tối đa `5 MB`). Cột bắt buộc: `room_code`, `district`, `price_vnd`; các cột tùy chọn: `title`, `ward`, `room_type`, `area_m2`, `amenities`, `pros_text`, `cons_text`, `cooldown_days`.
- **Mẹo giữ chân người xem:** Luôn điền đầy đủ **Điểm cộng thực tế** (`pros_text`) và **Điểm trừ nhỏ trung thực** (`cons_text`) — công cụ sinh caption sẽ tạo review chân thật thay vì văn mẫu bán hàng.

### 2. Lưu ý khi quay video phòng trọ
- Quay dọc khung **9:16** (`1080x1920`), thời lượng lý tưởng **15–60 giây** (tối thiểu `8s`).
- Di chuyển máy quay thật qua các góc (cửa vào, giường/gác, bếp, WC, cửa sổ/ban công) — **không** ghép video từ ảnh tĩnh (sẽ bị Anti-Slideshow chặn nếu đứng hình `>= 85%`).
- Không chèn chữ số điện thoại, chữ Zalo/FB/Telegram, watermark CapCut/Douyin hay mã QR vào video gốc (nhất là khi bật `ENABLE_FRAME_OCR=true`).

---

## Phần C: Upload Kiểm duyệt & Lập Lịch Tuần (Tab **Kiểm duyệt & Xếp lịch**)

Lặp lại thao tác này cho từng phòng bạn muốn lên lịch trong tuần tới (ví dụ 7 phòng cho 7 ngày):

1. **Bước 1 — Chọn Phòng & Kiểm duyệt Video:**
   - Chọn phòng đang còn trống trong danh sách.
   - Bấm **Chọn file video để phân tích** để tải file `.mp4` / `.mov`.
   - Kiểm tra **Anti-Spam Scorecard**:
     - `PASS` hoặc `WARN` (có thể cân nhắc): cho phép xếp lịch.
     - `BLOCK` (ví dụ trùng `>= 70%` keyframe trong 90 ngày, slideshow ảnh tĩnh, video `< 8s`): xem mục gợi ý sửa màu đỏ, quay lại góc mới hoặc đổi file khác.
   - Nếu vượt qua Scorecard, hệ thống tự động tạo bản MP4 sạch chuẩn `H.264 / yuv420p / AAC / +faststart` tại `data/normalized_videos/`.
2. **Bước 2 — Soạn & Kiểm duyệt Caption tiếng Việt:**
   - Bấm nút **Sinh Caption** (có thể để góc review tự động để hệ thống tự xoay 6 góc tránh lặp 3 bài gần nhất).
   - Chỉnh sửa tự nhiên nếu cần và theo dõi **Caption Policy Linter** theo thời gian thực: tuyệt đối không để trạng thái `BLOCK` (dính SĐT, lách chữ `không chín...`, từ khóa `Zalo/FB/Tele`, link ngoài, giục cọc, >10 hashtag, hoặc giống bài cũ `>= 70%`).
3. **Bước 3 — Chọn Kênh, Chế độ & Khung giờ:**
   - Chọn **Kênh TikTok đích**.
   - Chọn radio **PC Web Studio Handoff ($0 — Kéo thả lên web chính chủ)**.
   - Bấm **Xem trước khung giờ vàng tiếp theo** để kiểm tra slot giờ Việt Nam (`ICT`) đã được cộng jitter ngẫu nhiên và tự động giãn cách `>= 30 phút` giữa các kênh.
   - Chọn nút hành động:
     - **Xếp vào lịch tuần (`QUEUED`)**: khuyến nghị khi bạn muốn gom nhiều bài cho cả tuần rồi chuẩn bị hàng loạt 1 lần.
     - **Chuẩn bị bàn giao ngay (`READY_FOR_WEB_STUDIO`)**: dùng nếu muốn kéo thả lên TikTok Studio Web ngay lập tức (lưu ý giờ dự kiến phải nằm trong `[+15 phút, +10 ngày]`).

---

## Phần D: Quy Trình Bàn Giao Tuần 5–10 Phút (Tab **Hàng đợi Đăng**)

Đây là phiên làm việc tập trung mỗi tuần 1 lần (ví dụ tối Chủ Nhật hoặc sáng Thứ Hai):

### Bước 1: Chuẩn bị gói bàn giao cả tuần (10 giây)
1. Mở tab **Hàng đợi Đăng**.
2. Tại thanh **Web Studio Weekly Batch Workbench**, chọn **Khung chuẩn bị**: `7 ngày tới (Tuần tới)` (hoặc `10 ngày tới (Tối đa Web Studio)`).
3. Bấm **Chuẩn bị bàn giao tuần tới (7 ngày)**.
   - Hệ thống tự động kiểm tra lại phòng còn trống, QA, sức khỏe kênh, đảm bảo file MP4 đã chuẩn hóa sạch và đồng bộ slot vào đúng cửa sổ `[+15 phút, +10 ngày]` của TikTok Studio Web.
   - Các thẻ `READY_FOR_WEB_STUDIO` sẽ tự động sắp xếp **tăng dần theo giờ đề xuất** (từ đầu tuần tới cuối tuần) để bạn làm tuần tự từ trên xuống dưới không bị sót.

### Bước 2: Kéo thả & Hẹn lịch từng bài (~45–60 giây/bài)
Làm lần lượt từng thẻ `READY_FOR_WEB_STUDIO` từ trên xuống dưới:

1. Bấm nút **Copy Caption + Mở Thư Mục + Mở TikTok Studio**:
   - Trình duyệt tự động copy sẵn full caption + hashtag vào Clipboard.
   - Tab mới mở thẳng **`https://www.tiktok.com/tiktokstudio/upload`**.
   - Cửa sổ **Windows Explorer** mở lên và **tô chọn sẵn đúng file MP4 sạch** (`normalized_videos\<video_id>.mp4`).
   - *(Nếu trình duyệt chặn popup, bấm trực tiếp link `Mở TikTok Studio Upload (Popup bị chặn)` hiện ngay bên cạnh.)*
2. Trên trang **TikTok Studio Web**:
   - Kéo thả file MP4 đang được chọn sẵn từ Explorer vào vùng upload.
   - Nhấn `Ctrl + V` vào ô mô tả để dán full caption + hashtag đã qua Anti-Spam.
   - *(Tùy chọn)* Thêm âm thanh nền trên trình chỉnh sửa web nếu video gốc chưa có nhạc.
   - Tại mục quyền xem (*Who can watch this video*), chọn **`Everyone` (Công khai)**.
   - Bật **`Schedule`** và nhập đúng **Ngày & Giờ (ICT)** hiển thị ở phần **"Giờ đề xuất (ICT)"** trên thẻ Studio.
   - Bấm **Schedule** (hoặc **Post** nếu là bài đăng ngay hôm nay).
3. Quay lại thẻ tương ứng trên **TikTok Phòng Trọ Studio**:
   - Kiểm tra ô **"Giờ đã hẹn trên TikTok Studio (Múi giờ Việt Nam +07:00)"** khớp với giờ bạn vừa đặt trên web.
   - Bấm **Đã hẹn lịch trên TikTok Studio** (`SCHEDULED_ON_WEB`) — hoặc bấm **Đã đăng ngay** (`PUBLISHED`) nếu bạn chọn đăng luôn.
   - Hệ thống lập tức cập nhật **Room Cooldown**, **Daily Cap** của kênh và lưu lịch sử thực thi.

---

## Phần E: Xử lý Ngoại lệ, Phòng Đã Thuê & Vệ sinh Kênh Hàng Tuần

### 1. Khi muốn hoãn hoặc dời một thẻ đang `READY_FOR_WEB_STUDIO` / `SCHEDULED_ON_WEB`
- Bấm **Đưa lại hàng đợi** (`RETURN_TO_QUEUE`): hệ thống xóa dấu vết bàn giao cũ, tự tính lại slot tương lai nếu giờ cũ đã sát (`<= now + 5m`), và tính lại `last_posted_at` của phòng một cách chính xác.

### 2. Khi phòng đã có khách chốt thuê (`RENTED`)
1. Vào tab **Kho Phòng Trọ**, bấm vào nút trạng thái **Còn trống** của phòng đó để chuyển sang **Đã thuê** (`RENTED`).
2. Hệ thống tự động hủy toàn bộ job `QUEUED` và `READY_FOR_WEB_STUDIO` của phòng này.
3. **Quan trọng:** Nếu thông báo hiện cảnh báo vẫn còn bài ở trạng thái `SCHEDULED_ON_WEB`, hãy vào mục **Posts / Scheduled** trên TikTok Studio Web để xóa/hủy bài đã hẹn lịch trước đó, sau đó bấm **Hủy lịch** trên thẻ đó trong Studio để giữ sạch dữ liệu cooldown.

### 3. Theo dõi 24h Views & Ngắt mạch Bảo vệ FYP (Mỗi 2–3 ngày hoặc cuối tuần)
1. Với các bài đã phát công khai trên TikTok, chuyển thẻ `SCHEDULED_ON_WEB` sang **Đã đăng ngay** (`PUBLISHED`).
2. Sau `24 giờ`, nhập số lượt xem vào ô **View sau 24h** và bấm **Lưu view**:
   - `>= 300` view: `HEALTHY_FYP` — kênh khỏe, nội dung tự nhiên.
   - `50 – 299` view: `BASELINE` — bình thường với kênh mới.
   - `< 50` view (`WARNING_LOW_REACH`) hoặc bị TikTok báo *"Không đủ điều kiện cho Dành cho bạn (Not eligible for FYP)"*: bấm ngay **Báo 0-view / FYP** để hệ thống gắn cờ và **tạm dừng kênh 24h**, cho bạn thời gian rà lại footage/caption trước khi đăng tiếp.
