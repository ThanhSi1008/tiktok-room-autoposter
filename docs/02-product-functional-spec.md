# 02 — Đặc Tả Chức Năng Sản Phẩm (`Product Functional Specification`)

Tài liệu này quy định đầy đủ các quy tắc nghiệp vụ, ngưỡng thuật toán chống spam 5 lớp, bộ lập lịch hành vi tự nhiên (*Human-like Cadence Planner*), cơ chế ngắt mạch (*Circuit Breaker*) và toàn bộ quy tắc sản phẩm cho **Cách 2: PC Web Studio Handoff (`WEB_STUDIO_HANDOFF`)**.

---

## 1. Động cơ Anti-Spam 5 Lớp Chuyên biệt cho Mảng Phòng Trọ

Mọi video và caption đi qua hệ thống — bất kể đăng qua `WEB_STUDIO_HANDOFF`, `INBOX_DRAFT` hay `DIRECT_POST` — đều phải vượt qua cùng một chuẩn kiểm duyệt 5 lớp.

### Lớp 1: Media QA & Anti-Slideshow (`media_inspector.py`, `scorecard.py`)

Khi người dùng tải file (`.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv`, tối đa `512 MB`) lên `POST /api/videos/upload`, hệ thống dùng `ffprobe` và `ffmpeg` để kiểm tra:

1. **Thông số kỹ thuật & Xoay khung hình:**
   - Tự động đọc metadata `rotation` (từ `side_data_list` hoặc `tags.rotate`); nếu xoay `90°` hoặc `270°` sẽ hoán đổi `width`/`height` để đánh giá đúng khung dọc thực tế của điện thoại.
   - **Thời lượng (`duration_sec`):**
     - `< 8.0s` (`MIN_VIDEO_DURATION_SEC`): **`BLOCK`** (`DURATION_TOO_SHORT`).
     - `15.0s – 60.0s` (`OPTIMAL_MIN_DURATION_SEC` – `OPTIMAL_MAX_DURATION_SEC`): **`PASS`** (`DURATION_OPTIMAL`).
     - Ngoài khung `15s – 60s` nhưng `>= 8.0s`: **`WARN`** (`DURATION_SUBOPTIMAL`).
     - Nếu `Direct Post` vượt `max_video_post_duration_sec` của kênh: **`BLOCK`** khi tạo job (`DURATION_EXCEEDS_CREATOR_LIMIT` / HTTP `422`).
   - **Tỷ lệ khung hình & Độ phân giải:**
     - Nếu `height <= width` (video ngang/vuông): **`WARN`** (`NON_VERTICAL_VIDEO`) — FFmpeg sẽ thêm viền đen vào khung `1080x1920`.
     - Nếu `width < 720` hoặc `height < 1280`: **`WARN`** (`LOW_RESOLUTION_WARN`).
   - **Luồng âm thanh (`has_audio`):** Thiếu audio trả về **`WARN`** (`NO_AUDIO_STREAM`), gợi ý thêm voiceover hoặc ghép nhạc native trên TikTok.
   - **Metadata ứng dụng thứ 3:** Quét tag của container & video stream tìm các từ khóa `capcut`, `douyin`, `tiktok`, `snaptik`, `ssstik`, `tikmate`, `musical.ly`. Nếu phát hiện, gắn **`WARN`** (`THIRD_PARTY_METADATA_CLEANED`) và báo FFmpeg đã xóa sạch metadata.
2. **Thuật toán Anti-Slideshow 2 tầng (Chống video ghép ảnh tĩnh):**
   - **Tầng A (Evenly-spaced):** Trích xuất `10` khung hình trải đều từ `5%` đến `95%` thời lượng, resize về `160x284` grayscale và đo sai khác độ sáng trung bình (`mean luminance delta`). Cặp khung hình có sai khác `< 1.2%` bị đánh dấu là đứng yên (*static pair*).
   - **Tầng B (Short-interval Burst Pairs):** Với video `>= 0.8s`, lấy mẫu thêm `10` cặp khung hình cách nhau `0.22s` (hoặc `max(0.12s, 15% duration)` với clip ngắn) từ `4%` đến `92%` thời lượng. Bước này bắt được các video slideshow giữ mỗi ảnh `2–3` giây mà phương pháp lấy mẫu thưa có thể bỏ sót.
   - **Tổng hợp:** `static_pair_ratio = max(evenly_spaced_ratio, burst_ratio)`, `avg_motion_score = min(avg_even, avg_burst)`:
     - `static_pair_ratio >= 0.85` (`SLIDESHOW_STATIC_RATIO_BLOCK`): **`BLOCK`** (`STATIC_SLIDESHOW_BLOCK`).
     - `static_pair_ratio >= 0.70` (`SLIDESHOW_STATIC_RATIO_WARN`): **`WARN`** (`LOW_MOTION_WARN`).
     - Ngược lại: **`PASS`** (`MOTION_NATURAL_OK`).

### Lớp 2: Chống Trùng lặp Kho 90 Ngày & Room Cooldown (`fingerprint.py`, `scorecard.py`)

Hệ thống đối chiếu video mới với toàn bộ `VideoAsset` có `qa_status != BLOCK` trong **90 ngày gần nhất trên tất cả các phòng và tất cả các kênh**:

1. **Exact Match (SHA-256):** So khớp `sha256_hash` file gốc. Trùng khớp -> `similarity = 1.0`, **`BLOCK`** (`DUPLICATE_VIDEO_BLOCK`).
2. **Perceptual Keyframe dHash (64-bit):**
   - Tính dHash ngang (`8x8`, chuỗi hex 16 ký tự) cho 10 keyframe ở cả **chiều xuôi** (`keyframe_dhashes`) và **chiều lật gương ngang** (`mirror_keyframe_dhashes`) nhằm phát hiện trường hợp lách bản quyền/trùng lặp bằng cách lật video hoặc xuất lại file.
   - Một keyframe coi là khớp nếu khoảng cách Hamming `<= 8` (`DUPLICATE_HAMMING_THRESHOLD`).
   - Lấy `ratio = max(normal_ratio, mirror_ratio)`:
     - `ratio >= 0.70` (`DUPLICATE_KEYFRAME_BLOCK_RATIO`): **`BLOCK`** (`DUPLICATE_VIDEO_BLOCK`).
     - `ratio >= 0.40` (`DUPLICATE_KEYFRAME_WARN_RATIO`): **`WARN`** (`SIMILAR_FOOTAGE_WARN`).
     - Nếu trích xuất được `< 2` keyframe hoặc `duration_sec <= 0`: **`BLOCK`** (`INSPECTION_INCOMPLETE`).
3. **Room Availability & Cooldown:**
   - Nếu `room.status != "AVAILABLE"`: **`BLOCK`** (`ROOM_ALREADY_RENTED`).
   - Nếu `room.last_posted_at + room.cooldown_days > now` (mặc định `14` ngày):
     - Nếu không trùng video (`duplicate == PASS`): **`WARN`** (`ROOM_COOLDOWN_ACTIVE`) — cho phép lên lịch nhưng nhắc nhở quay góc mới.
     - Nếu có dấu hiệu trùng video (`duplicate != PASS`): nâng lên **`BLOCK`** để chặn spam lặp cùng 1 phòng.
4. **Công thức tính Điểm Scorecard (`0..100`):**
   - `score = max(0, 100 - block_count * 35 - warn_count * 10)`
   - `overall_status`: `"BLOCK"` nếu `block_count > 0`, `"WARN"` nếu `warn_count > 0`, `"PASS"` nếu sạch hoàn toàn.
   - `can_schedule = (block_count == 0)`.

### Lớp 3: Chuẩn hóa FFmpeg Sạch (`video_normalizer.py`)

Nếu video vượt qua Scorecard (`can_schedule == True`), FFmpeg tự động render file MP4 sạch lưu tại `data/normalized_videos/{video_id}.mp4` với bộ tham số cố định:

| Tham số FFmpeg | Giá trị thực tế | Mục đích kỹ thuật |
| :--- | :--- | :--- |
| `-map_metadata -1` | Xóa toàn bộ metadata | Loại bỏ dấu vết phần mềm chỉnh sửa (`CapCut`, `Douyin`, thiết bị cũ) |
| `-c:v libx264` | Profile `high`, Level `4.1`, Preset `medium` | Tương thích tuyệt đối với decoder của TikTok API và TikTok Studio Web |
| `-crf 20 -maxrate 8M -bufsize 16M` | Chất lượng cao, kiểm soát bitrate đỉnh | Giữ độ nét nội thất phòng trọ mà dung lượng vẫn gọn nhẹ |
| `-pix_fmt yuv420p` | 8-bit 4:2:0 | Tránh lỗi màn hình đen / sai màu trên trình duyệt và thiết bị di động |
| `-vf scale=1080:1920:...` | `force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,setsar=1` | Chuẩn hóa khung dọc Full HD 9:16 không méo hình |
| `-r 30` | `30 fps` | Khung hình ổn định theo chuẩn TikTok |
| Audio | `-c:a aac -b:a 128k -ar 44100` (hoặc `-an` nếu không có audio) | Chuẩn âm thanh AAC 44.1 kHz |
| `-movflags +faststart` | Đưa `moov` atom lên đầu file | Phát và xử lý streaming nhanh trên TikTok |

### Lớp 4: Vietnamese Caption Policy Linter & 6 Góc Review (`caption_linter.py`, `caption_generator.py`)

1. **Tiền xử lý chống lách luật (`normalize_policy_text`):**
   - Chuẩn hóa `NFKC`, loại bỏ ký tự tàng hình (`Cf`, zero-width joiners/spaces), quy đổi ký tự đồng hình Cyrillic/Greek (`HOMOGLYPH_MAP`, ví dụ `а` Cyrillic -> `a` Latin), và bỏ dấu tiếng Việt (`VIETNAMESE_ACCENT_MAP`).
2. **5 Nhóm Luật Chặn Cứng (`BLOCK`):**
   - `PHONE_NUMBER_DETECTED`: SĐT Việt Nam (`0xxx`, `+84xxx`, thay số `0` bằng chữ `o`, chèn dấu `. - _ / ( )`).
   - `OBFUSCATED_PHONE_DETECTED`: SĐT viết bằng chữ/số lách (`khong chin tam...`, `ko 9...`).
   - `OFF_PLATFORM_SOLICITATION`: Điều hướng nền tảng ngoài (`zalo`, `zl`, `zep lao`, `dep lao`, `facebook`, `fb`, `pho bo`, `telegram`, `tele`, `whatsapp`, `viber`, `messenger`, `instagram`, `ig`, `sdt`).
   - `EXTERNAL_LINK_DETECTED`: URL (`http://`, `https://`, `www.`), rút gọn link (`bit.ly`, `tinyurl.com`, `linktr.ee`, `zalo.me`, `t.me`, `fb.me`, `m.me`, `beacons.ai`, `bio.link`, `goo.gl`, `forms.gle`, `youtu.be`), hoặc tên miền trần (`BARE_DOMAIN_RE` với `.com`, `.vn`, `.net`, `.io`, `.me`, `.ly`, `.ee`, `.info`, `.xyz`, `.site`, `.online`, `.app`, `.link`, `.co`, `.gl`, `.be`).
   - `AGGRESSIVE_SCAM_ADJACENT_CTA`: Cụm từ giục cọc/gọi gấp (`chuyen khoan coc`, `ck coc`, `coc gap`, `dat coc ngay`, `coc giu phong ngay`, `chot coc`, `goi ngay so`, `alo ngay`).
3. **Vệ sinh Hashtag, Chữ hoa, Emoji & SEO Địa phương:**
   - Hashtag: `> 10` -> **`BLOCK`** (`HASHTAG_STUFFING_BLOCK`); `> 6` -> **`WARN`**; `< 2` -> **`WARN`** (khuyến nghị `3–5` hashtag).
   - Chữ IN HOA (khi phần thân có `>= 20` chữ cái): `> 60%` -> **`BLOCK`** (`EXCESSIVE_CAPS_BLOCK`); `> 35%` -> **`WARN`**.
   - Emoji `> 8` -> **`WARN`**; độ dài thân `< 30` ký tự hoặc tổng `> 1500` ký tự -> **`WARN`**.
   - SEO quận/huyện: Nếu truyền `expected_district` mà caption không nhắc tới tên quận (hoặc hashtag quận) -> **`WARN`** (`MISSING_DISTRICT_SEO_WARN`).
4. **Chống lặp nội dung (`caption_similarity`):**
   - Bóc bỏ hashtag, chuẩn hóa text, tính blended Jaccard trên **character 3-grams (trọng số `0.55`)** và **word 2-grams (trọng số `0.45`)** so với tối đa **30 bài gần nhất** của kênh:
     - `>= 0.70` (`CAPTION_SIMILARITY_BLOCK`): **`BLOCK`** (`CAPTION_TOO_SIMILAR_BLOCK`).
     - `>= 0.50` (`CAPTION_SIMILARITY_WARN`): **`WARN`** (`CAPTION_SIMILAR_WARN`).
5. **Bộ sinh Caption Xoay 6 Góc Review (`REVIEW_ANGLES`):**
   - 6 góc review: `HONEST_PROS_CONS`, `BUDGET_CHECK`, `PERSONA_FIT`, `LOCATION_COMMUTE`, `DETAIL_WALKTHROUGH`, `QA_ENGAGEMENT`.
   - `pick_next_angle` tự động tránh trùng `3` góc gần nhất của kênh; `generate_offline_caption` tự thử các góc thay thế nếu gặp `BLOCK` hoặc độ tương đồng `>= 0.50`.
   - Nếu bật `use_llm=true` và cấu hình `LLM_API_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`, kết quả LLM luôn được chạy qua `lint_caption` và tự động fallback về bản nháp offline nếu bị `BLOCK`.

### Lớp 5: Quét Chữ & Mã QR trên Khung hình (`frame_ocr.py`, Tùy chọn)

- Mặc định tắt (`ENABLE_FRAME_OCR=false`) để chạy nhanh không cần tải model ONNX.
- Khi bật `ENABLE_FRAME_OCR=true` và cài `pip install -e ".[ocr]"`, hệ thống quét tối đa `6` keyframe đầu bằng **OpenCV QRCodeDetector** và **RapidOCR**:
  - Mã QR dính trên video -> **`BLOCK`** (`QR_CODE_ON_FRAME`).
  - SĐT dính trên khung hình -> **`BLOCK`** (`PHONE_ON_FRAME`).
  - Chữ Zalo/FB/Telegram/SĐT dính trên khung hình -> **`BLOCK`** (`WATERMARK_OR_CONTACT_ON_FRAME`).
  - Watermark chữ `capcut`, `douyin`, `tiktok`, `snaptik`, `ssstik`, `tikmate` -> **`WARN`** (`WATERMARK_OR_CONTACT_ON_FRAME`).

---

## 2. Human-like Cadence Planner & Circuit Breaker

### 2.1 Khung giờ vàng ICT & Giãn cách tự nhiên (`planner.py`)

| Giai đoạn (`WarmupStage`) | Giới hạn ngày (`effective_cap`) | Giãn cách tối thiểu (`effective_min_gap`) | Khung giờ vàng ICT (`Asia/Ho_Chi_Minh`) |
| :--- | :--- | :--- | :--- |
| **`WARMUP`** | Cố định `1` bài/ngày | `>= 1200` phút (`20` giờ) | `18:00 – 21:00` |
| **`ESTABLISHED`** | `1..4` bài/ngày (kẹp trần `HARD_DAILY_CAP_CEILING = 4`) | `>= max(180, account.min_gap_minutes)` phút (mặc định `210` phút = `3.5h`) | `11:15 – 12:45`, `17:30 – 19:30`, `20:15 – 22:00` |

**Các bất biến bảo vệ lịch đăng:**
- **Cửa sổ ban ngày an toàn:** Chỉ xếp lịch trong `07:00 – 22:45` ICT, tuyệt đối không đăng vào ban đêm (`22:46 – 06:59`).
- **Jitter mật mã học:** Dùng `secrets.SystemRandom()` thử tối đa `18` mốc phút + giây ngẫu nhiên trong mỗi khung giờ vàng để tránh giờ chẵn máy móc (như `18:00:00`).
- **Multi-Account Staggering:** Mọi job của các kênh khác nhau trong cơ sở dữ liệu phải cách nhau tối thiểu `MULTI_ACCOUNT_STAGGER_MINUTES = 30` phút.
- **Bảo vệ giới hạn 5 nháp/24h (Chỉ cho `INBOX_DRAFT`):** Nếu kênh đang có `>= 4` (`MAX_PENDING_INBOX_DRAFTS_24H`) job ở trạng thái `INBOX_READY` trong 24h gần nhất, `plan_next_slot` (chỉ khi `publish_mode == "INBOX_DRAFT"`) tự động đẩy slot sang sau `+24h`. Quy tắc này **không** áp dụng cho `WEB_STUDIO_HANDOFF`.
- **Thời điểm hiệu lực theo trạng thái (`_effective_job_time` / `_effective_slot_time`):**
  - `INBOX_READY`, `PUBLISHED`: `published_at || uploaded_at || scheduled_at`
  - `SCHEDULED_ON_WEB`: `web_scheduled_at || scheduled_at`
  - `READY_FOR_WEB_STUDIO`: `recommended_web_scheduled_at || scheduled_at`
  - Trạng thái khác (`QUEUED`, `UPLOADING`, `POLLING`): `scheduled_at`

### 2.2 Cơ chế Ngắt mạch Circuit Breaker (`circuit_breaker.py`)

- **Ngắt mạch 48 giờ (`CIRCUIT_BREAKER_SPAM_PAUSE_HOURS`):** Kích hoạt ngay ở lần lỗi đầu tiên nếu mã lỗi thuộc `SPAM_RISK_CODES` (`spam_risk_too_many_posts`, `spam_risk_user_banned_from_posting`, `spam_risk_too_many_pending_share`, `reached_active_user_cap`, `unaudited_client_can_only_post_to_private_accounts`), `AUTH_ERROR_CODES` (`access_token_invalid`, `scope_not_authorized`, `invalid_grant`), hoặc bắt đầu bằng `spam_risk`.
- **Ngắt mạch 24 giờ (`CIRCUIT_BREAKER_PAUSE_HOURS`):** Kích hoạt khi `consecutive_failures >= 2` (`CIRCUIT_BREAKER_FAILURE_THRESHOLD`).
- **Hành vi khi `PAUSED`:** Kênh chuyển sang `warmup_stage = "PAUSED"`, đặt `paused_until`, chặn tạo job mới (`422`) và hoãn chạy worker (`PAUSED`). Sau khi kiểm tra kênh, operator phải bấm **Resume** thủ công (ngoại lệ duy nhất: kênh bị pause do lỗi xác thực `AUTH_ERROR_CODES` và không có `spam_risk` sẽ tự mở lại khi OAuth callback cấp token mới thành công).
- **Báo cáo 0-View / Không đủ điều kiện FYP (`flag-fyp-warning`):** Khi bài `PUBLISHED` có dấu hiệu `< 50` view sau 24h, operator gắn cờ FYP để khóa kênh `24h` (tùy chỉnh `0..168h`) và rà soát lại nội dung.

---

## 3. Quy tắc Sản phẩm cho Cách 2 (`WEB_STUDIO_HANDOFF`)

1. **Khung giờ TikTok Studio Web (`Everyone` / Công khai):**
   - Mọi mốc đề xuất (`recommended_web_scheduled_at`) và xác nhận (`web_scheduled_at`) cho chế độ hẹn lịch trên web phải nằm trong cửa sổ **`[now + 15 phút, now + 10 ngày]`** (`web_studio_min_schedule_minutes = 15`, `web_studio_max_schedule_days = 10`).
   - Khi `plan_next_slot` xếp slot cho `WEB_STUDIO_HANDOFF`, hệ thống áp dụng **lead buffer `+20 phút`** (`web_studio_lead_buffer_minutes = 20`) để operator có dư tối thiểu 5 phút thao tác kéo thả trước khi chạm ngưỡng 15 phút của TikTok Studio Web.
   - Khi xác nhận `confirm-web-handoff(SCHEDULED_ON_WEB)`, server cho phép sai số trôi đồng hồ `±5 phút` (`now - 5m <= target_dt <= now + 10d + 5m`).
2. **Quyền xem & Thuật toán:**
   - Gói bàn giao (`web-handoff-bundle`) và giao diện `WebStudioHandoffCard` luôn đề xuất **`PUBLIC_TO_EVERYONE` ("Everyone (Công khai)")** — điều kiện để TikTok Studio Web cho phép hẹn lịch đến 10 ngày và phân phối lên FYP.
3. **Bàn làm việc Tuần 7 ngày (`Weekly Batch Workbench`):**
   - `POST /api/jobs/web-handoff/prepare` nhận `horizon_days` từ `1..10` (mặc định `7` ngày).
   - Trên `ScheduleQueuePage`, các thẻ `READY_FOR_WEB_STUDIO` được sắp xếp **tăng dần theo thời gian** (`recommended_web_scheduled_at || scheduled_at`) để người vận hành xử lý tuần tự từ đầu tuần đến cuối tuần.
4. **Hợp đồng Múi giờ Việt Nam (`ICT +07:00`) cho Frontend & Backend:**
   - `WebStudioHandoffCard` luôn hiển thị và nhập liệu ô `<input type="datetime-local">` theo múi giờ **`Asia/Ho_Chi_Minh`** (`formatIctDateTimeLocal`), độc lập với múi giờ hệ điều hành trình duyệt, và gửi lên backend kèm offset `+07:00` (`ictDateTimeLocalToIso`, ví dụ `2026-12-31T18:23:00+07:00`).
   - Ở phía backend (`confirm_web_handoff`), nếu nhận `datetime` chưa có `tzinfo` (naive) từ API client bên ngoài, server tự gắn `ZoneInfo(cfg.app_timezone)` trước khi quy đổi sang UTC.
5. **Độ toàn vẹn Room Cooldown (`recompute_room_last_posted_at`):**
   - Mỗi khi job chuyển sang `SCHEDULED_ON_WEB`, `PUBLISHED`, `RETURN_TO_QUEUE` hoặc `CANCELLED` (từ `SCHEDULED_ON_WEB`), `room.last_posted_at` được tính lại một cách xác định (*deterministic*) bằng `max` các mốc hiệu lực của các job `PUBLISHED` (`published_at || uploaded_at || scheduled_at`) và `SCHEDULED_ON_WEB` (`web_scheduled_at || scheduled_at`) thuộc phòng đó.
   - Do `SCHEDULED_ON_WEB` có thể hẹn tới `+10` ngày trong tương lai, `room.last_posted_at` có thể lớn hơn `now` — hệ thống cooldown xử lý an toàn bằng `elapsed_days = max(0, ...)`. Nếu operator hủy lịch hoặc đưa lại hàng đợi (`RETURN_TO_QUEUE`), `room.last_posted_at` tự động lùi về mốc trước đó (hoặc `None`).
6. **Xử lý Phòng Đã thuê (`RENTED`):**
   - Khi phòng chuyển sang `RENTED` (`PATCH /api/rooms/{room_id}`), hệ thống tự động hủy cả job `QUEUED` lẫn `READY_FOR_WEB_STUDIO` gắn với phòng đó (`error_code = "room_marked_rented"`).
   - Nếu vẫn còn job đã nằm ở trạng thái `SCHEDULED_ON_WEB` (tức đã bấm hẹn lịch trên trang web TikTok Studio), API trả về `scheduled_on_web_warning_count > 0` để nhắc operator vào TikTok Studio Web gỡ bài đã hẹn.
