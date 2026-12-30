# 01 — Kiến Trúc Hệ Thống (`System Architecture`)

Tài liệu này mô tả kiến trúc kỹ thuật của **TikTok Phòng Trọ Studio** — hệ thống web studio vận hành cục bộ (*local-first*) chuyên biệt cho quy trình kiểm duyệt chống spam 5 lớp, chuẩn hóa video sạch bằng FFmpeg, lập lịch tự nhiên theo giờ Việt Nam (`Asia/Ho_Chi_Minh`) và xuất bản video review phòng trọ lên TikTok qua 3 phương thức chính thức: **PC Web Studio Handoff (`WEB_STUDIO_HANDOFF` — $0 tuyệt đối)**, **Inbox Draft (`INBOX_DRAFT`)** và **Direct Post (`DIRECT_POST`)**.

---

## 1. Tổng quan Stack & Triết lý Local-First

Toàn bộ dữ liệu kênh, kho phòng, file video thô/chuẩn hóa, thumbnail và token mã hóa đều lưu trữ hoàn toàn trên máy tính của người vận hành (không phụ thuộc server đám mây trung gian, không dùng trình duyệt giả lập hay tool bot vượt CAPTCHA).

| Thành phần | Công nghệ / Module thực tế | Vai trò chính |
| :--- | :--- | :--- |
| **Web Backend & API** | `FastAPI` (`uvicorn`, Python `>= 3.11`) | Cung cấp REST API đồng bộ/bất đồng bộ, mount SPA tĩnh tại `http://127.0.0.1:8000` (single-port mode). |
| **Cơ sở dữ liệu** | `SQLite` (chế độ `WAL` + `SQLAlchemy 2.0`) | Lưu trữ 6 bảng chính tại `data/app.db`, hỗ trợ nâng cấp schema cộng thêm (*additive migration*) an toàn khi khởi động. |
| **Background Scheduler** | `APScheduler` (`AsyncIOScheduler`, `worker.py`) | Quét `PostJob` đến hạn mỗi `30s`, khôi phục job bị gián đoạn khi restart, tách biệt hoàn toàn lỗi nội bộ với Circuit Breaker API. |
| **Xử lý Media & QA** | `FFmpeg` + `ffprobe` + `Pillow` | Phân tích kỹ thuật video, trích xuất keyframe dHash, đo chuyển động chống slideshow, chuẩn hóa MP4 sạch (`H.264 / yuv420p / AAC / +faststart`). |
| **OCR Khung hình (Tùy chọn)** | `rapidocr-onnxruntime` + `opencv-python-headless` | Bật qua `ENABLE_FRAME_OCR=true` để quét số điện thoại, từ khóa Zalo/FB, watermark và mã QR dính trên khung hình. |
| **Frontend Studio UI** | `React 18` + `Vite 6` + `TypeScript` + `Tailwind CSS` | Giao diện 4 tab quản trị kênh, kho phòng, kiểm duyệt & xếp lịch, bàn làm việc bàn giao tuần (`WebStudioHandoffCard`). |
| **Bảo mật & Thông báo** | `cryptography.fernet` + `httpx` | Mã hóa OAuth token bằng Fernet (`AES-CBC + HMAC`), gửi cảnh báo Telegram Bot / Webhook cho `INBOX_DRAFT`, `WEB_STUDIO_HANDOFF` và `Circuit Breaker`. |

---

## 2. Ma trận So sánh 3 Chế độ Đăng bài (`PublishMode`)

Hệ thống hỗ trợ song song 3 giá trị `PublishMode` trong `backend/app/db/models.py`:

| Tiêu chí | Cách 2: `WEB_STUDIO_HANDOFF` (Khuyên dùng $0) | Mode A: `INBOX_DRAFT` | Mode B: `DIRECT_POST` |
| :--- | :--- | :--- | :--- |
| **Chi phí vận hành** | **$0 mãi mãi** | $0 (cần đăng ký TikTok Developer App) | $0 (cần TikTok Developer Audit cho Public) |
| **Yêu cầu TikTok API Key / Audit** | **Không cần API Key, không cần Audit** | Cần `TIKTOK_CLIENT_KEY` & `TIKTOK_CLIENT_SECRET` (`video.upload`) | Cần `video.publish` + bật `TIKTOK_DIRECT_POST_AUDITED=true` để đăng Public |
| **Cơ chế tạo kênh trên UI** | Tạo kênh **Local Web** (`open_id` tiền tố `webstudio_`, `token_scope="web.studio.handoff"`) hoặc chuyển đổi bất kỳ kênh nào | Kết nối OAuth v2 PKCE (hoặc kênh `sandbox_` để test nội bộ) | Kết nối OAuth v2 PKCE (hoặc kênh `sandbox_` để test nội bộ) |
| **Anti-Spam 5 lớp & FFmpeg sạch** | **Chạy đầy đủ 100%** (Media QA, dHash, Caption Linter, FFmpeg, Golden Slot, Room Cooldown) | Chạy đầy đủ 100% | Chạy đầy đủ 100% |
| **Bước đẩy video lên TikTok** | Nút **1-Click Launch** trên PC: Copy full caption -> Mở `tiktok.com/tiktokstudio/upload` -> Mở Explorer chọn sẵn file MP4 sạch -> Kéo thả thủ công | `SchedulerWorker` chunk upload qua `/v2/post/publish/inbox/video/init/` vào Hộp thư Nháp App TikTok | `SchedulerWorker` chunk upload qua `/v2/post/publish/video/init/` và poll trạng thái hoàn tất |
| **Khung giờ hẹn lịch** | Hỗ trợ **Schedule trực tiếp trên TikTok Studio Web** từ **+15 phút đến +10 ngày** (`Everyone`) | Đăng tay trên điện thoại khi nhận thông báo nháp (tránh vượt `5` draft/24h) | Đăng tự động đúng giờ trên server |
| **Ghép nhạc & Chế độ hiển thị** | Đầy đủ công cụ trên PC Web Studio; khuyến nghị quyền xem `Everyone (Công khai)` | Rất tiện ghép nhạc trend native trên điện thoại (âm lượng 10–15%) | Bắt buộc điền `TikTokDirectPostConsentForm` theo TikTok UX Guidelines |
| **Ảnh hưởng Circuit Breaker** | **Cách ly hoàn toàn** khỏi lỗi TikTok API; lỗi cục bộ (FFmpeg, thiếu file, kín lịch 10 ngày) không làm trip Circuit Breaker | Lỗi `spam_risk*`, `access_token_invalid`, hoặc `>= 2` lỗi liên tiếp sẽ tự ngắt kênh `24h–48h` | Lỗi `spam_risk*`, `access_token_invalid`, hoặc `>= 2` lỗi liên tiếp sẽ tự ngắt kênh `24h–48h` |
| **Phù hợp nhất cho** | Quy trình vận hành **5–10 phút/tuần** trên PC, độ an toàn kênh tuyệt đối, $0 chi phí | Kênh muốn đẩy nháp sẵn về điện thoại để thêm nhạc trend | Kênh doanh nghiệp đã qua TikTok Direct Post Audit |

---

## 3. Kiến trúc Thành phần Hệ thống

```mermaid
flowchart TB
    subgraph Browser["Frontend Studio UI (React 18 + Vite 6 + TypeScript)"]
        Dash["DashboardPage\n(Local Web $0 / OAuth / Sandbox / Health)"]
        Rooms["RoomsLibraryPage\n(Kho phòng, CSV Import, Cooldown, RENTED)"]
        Studio["StudioComposerPage\n(Upload QA, Caption Linter, Direct Post UX)"]
        Queue["ScheduleQueuePage\n(Weekly 7d Workbench + WebStudioHandoffCard)"]
    end

    subgraph FastAPI["Backend FastAPI (http://127.0.0.1:8000)"]
        Routers["REST API Routers\n(auth, accounts, rooms, videos, captions, jobs, system)"]
        AntiSpam["Anti-Spam Engine 5 Lớp\n(media_inspector, fingerprint, video_normalizer,\ncaption_linter, caption_generator, frame_ocr, scorecard)"]
        Planner["Cadence Planner & Circuit Breaker\n(planner.py, circuit_breaker.py)"]
        HandoffSvc["Web Handoff Service (web_handoff.py)\n(3-Phase Prep, Safe Path, OS Reveal, Cooldown Recompute)"]
        Worker["SchedulerWorker (APScheduler 30s)\n(recover_stuck_jobs, poll_due_jobs, execute_job)"]
        TikTokMod["TikTok API v2 Adapter\n(oauth.py, client.py, chunking.py, adapter.py)"]
        Notify["Notifier (Telegram / Webhook)"]
    end

    subgraph LocalStorage["Local Persistence (data/)"]
        SQLite[("SQLite WAL\ndata/app.db\n(6 tables)")]
        Files["Media Artifacts\nraw_videos/ • normalized_videos/ • thumbnails/"]
        FernetKey["Token Cipher Key\ndata/.fernet.key"]
    end

    subgraph External["External Services"]
        TTWeb["TikTok Studio Web\ntiktok.com/tiktokstudio/upload\n(Operator kéo thả $0)"]
        TTAPI["TikTok Open API v2\nopen.tiktokapis.com"]
        OSShell["OS File Manager\n(explorer.exe / open / xdg-open)"]
    end

    Browser <-->|"REST JSON / Multipart"| Routers
    Routers --> AntiSpam
    Routers --> Planner
    Routers --> HandoffSvc
    Worker --> HandoffSvc
    Worker --> TikTokMod
    Worker --> Notify
    AntiSpam --> Files
    HandoffSvc --> Files
    HandoffSvc -->|"reveal_file_in_os"| OSShell
    Routers & Worker & HandoffSvc <--> SQLite
    TikTokMod <--> FernetKey
    TikTokMod <-->|"INBOX_DRAFT / DIRECT_POST"| TTAPI
    Queue -.->|"1-Click Copy + Open Tab"| TTWeb
```

---

## 4. Luồng Dữ liệu Chi tiết cho Cách 2 (`WEB_STUDIO_HANDOFF`)

Điểm cốt lõi về kỹ thuật của `WEB_STUDIO_HANDOFF` là **tách bạch quá trình chạy FFmpeg tốn thời gian (tối đa `300s`) ra khỏi transaction ghi của SQLite**, tránh lỗi `database is locked` khi người dùng thao tác trên UI song song với `SchedulerWorker`.

### 4.1 Chuẩn bị 3 pha ngoài Transaction (`prepare_web_handoff_job` / `prepare_web_handoff_batch`)

1. **Phase A — Preflight & Read (`_phase_a_preflight`):**
   - Mở session SQLite ngắn hạn, kiểm tra `job.status == QUEUED`, `job.publish_mode == WEB_STUDIO_HANDOFF`, `room.status == AVAILABLE`, `video.qa_status != BLOCK`, `evaluate_account_health(account).allowed`, và chạy `lint_caption(...)` so với 30 caption gần nhất của kênh.
   - Kiểm tra đường dẫn video an toàn trong `data_dir`. Nếu `normalized_path` đã tồn tại, bỏ qua bước FFmpeg; nếu chưa, trả về `_PhaseANormalizePlan` rồi **đóng session DB ngay lập tức**.
2. **Phase B — Chuẩn hóa FFmpeg ngoài DB (`_phase_b_normalize`):**
   - Thực thi qua `asyncio.to_thread` dưới khóa per-video `video_job_lock(video_asset_id)` để không chặn event loop của FastAPI và không chạy 2 tiến trình FFmpeg đè lên cùng một `VideoAsset`.
   - Xuất file sạch vào `data/normalized_videos/{video_id}.mp4`.
3. **Phase C — Commit ngắn hạn (`_phase_c_commit`):**
   - Mở lại session DB, tái xác minh `job.status == QUEUED` và `room.status == AVAILABLE` (phòng trường hợp phòng vừa được đánh dấu `RENTED` trong lúc FFmpeg đang chạy).
   - Kiểm tra `job.scheduled_at` với khung giờ TikTok Studio Web `[now + 15m, now + 10d]`:
     - Nếu `scheduled_at > now + 10d`: giữ nguyên `QUEUED`, báo lý do `outside_10d_web_studio_window`.
     - Nếu `scheduled_at < now + 15m` (đã quá giờ hoặc quá sát): tự động gọi `plan_next_slot` với `publish_mode="WEB_STUDIO_HANDOFF"`, `earliest_utc = now + lead_offset`, `max_search_days=10` để tìm khung giờ vàng kế tiếp hợp lệ, đồng bộ cả `job.scheduled_at` và `job.recommended_web_scheduled_at`.
   - Chuyển `job.status = READY_FOR_WEB_STUDIO`, ghi `handoff_prepared_at`, ghi `PublishEvent(stage="WEB_HANDOFF_READY")`.

### 4.2 Sequence Diagram: Từ Tạo Job đến Xác nhận trên TikTok Studio Web

```mermaid
sequenceDiagram
    actor Op as Operator (PC)
    participant UI as WebStudioHandoffCard
    participant API as FastAPI Routes / Worker
    participant Prep as web_handoff.py (3-Phase)
    participant FF as FFmpeg (Thread Pool)
    participant DB as SQLite WAL
    participant OS as Windows Explorer
    participant TT as tiktok.com/tiktokstudio/upload

    Op->>UI: Bấm "Chuẩn bị bàn giao tuần tới (7 ngày)"
    UI->>API: POST /api/jobs/web-handoff/prepare {horizon_days: 7}
    loop Từng job QUEUED trong horizon_days
        API->>Prep: prepare_web_handoff_job_locked(job_id, video_id)
        Prep->>DB: Phase A: Preflight (Room/QA/Health/Caption) & close TX
        alt Thiếu file normalized MP4
            Prep->>FF: Phase B: asyncio.to_thread(normalize_video_for_tiktok)
            FF-->>Prep: Trả về normalized_videos/{id}.mp4
        end
        Prep->>DB: Phase C: Kiểm tra khung [15m..10d] -> READY_FOR_WEB_STUDIO
    end
    API-->>UI: {prepared_count, skipped_count, cancelled_count}

    Note over Op,TT: Thao tác 1-Click Launch theo thứ tự an toàn Chromium
    Op->>UI: Bấm "Copy Caption + Mở Thư Mục + Mở TikTok Studio"
    UI->>UI: 1. navigator.clipboard.writeText(fullCaption)
    UI->>TT: 2. window.open(studioUploadUrl, "_blank", "noopener,noreferrer")
    UI->>API: 3. POST /api/jobs/{id}/reveal-file
    API->>OS: subprocess.Popen('explorer.exe /select,"..."', shell=False)
    Op->>TT: Kéo thả MP4 sạch, dán caption, chọn Everyone + Schedule (ICT)
    Op->>UI: Chọn giờ hẹn (+07:00) & bấm "Đã hẹn lịch trên TikTok Studio"
    UI->>API: POST /api/jobs/{id}/confirm-web-handoff {outcome: "SCHEDULED_ON_WEB"}
    API->>DB: Cập nhật SCHEDULED_ON_WEB + recompute_room_last_posted_at() + reset failures
```

---

## 5. Ranh giới Bảo mật, Concurrency & Độ tin cậy

### 5.1 Ranh giới Đường dẫn & Thực thi OS (`web_handoff.py`)
- **Path Confinement (`resolve_safe_job_video_path`):** Mọi thao tác đọc đường dẫn video để tạo bundle hoặc mở Explorer đều gọi `.resolve()` và kiểm tra `candidate.is_relative_to(cfg.data_dir.resolve())`. Đường dẫn nằm ngoài `data_dir` sẽ bị chặn ngay bằng `ValueError` (HTTP `400`).
- **OS Reveal Guard (`reveal_file_in_os`):**
  - Không bao giờ mở cửa sổ hệ điều hành khi `DISABLE_OS_SHELL_OPEN=true` hoặc `TESTING=1` (trả về `simulated_in_test: true`).
  - Từ chối các đường dẫn chứa ký tự nguy hiểm (`"`, `\r`, `\n`, `\0`).
  - Khởi chạy tiến trình tách rời (`close_fds=True`, `shell=False`):
    - Windows (`win32`): `explorer.exe /select,"<path>"`
    - macOS (`darwin`): `["open", "-R", "<path>"]`
    - Linux: `["xdg-open", "<folder_path>"]`
  - Bắt trọn `OSError` để giao diện vẫn hiển thị đường dẫn copy thủ công nếu môi trường không có GUI.
- **SPA Static Path Guard (`main.py`):** Route `/{full_path:path}` kiểm tra `candidate.is_relative_to(dist_root)` để chặn path traversal qua URL tĩnh.

### 5.2 Bảo mật OAuth & Mã hóa Dữ liệu
- **Mã hóa Token tại chỗ (`security/crypto.py`):** `access_token` và `refresh_token` được mã hóa bằng `Fernet` (`AES-CBC + HMAC`). Nếu `.env` chưa đặt `TOKEN_ENCRYPTION_KEY`, hệ thống tự sinh khóa cục bộ tại `data/.fernet.key` (đặt `chmod 0600` trên POSIX).
- **OAuth v2 PKCE (`tiktok/oauth.py`):** Sử dụng `code_verifier` 64 ký tự và `code_challenge = hex(SHA-256)` đúng đặc tả TikTok Desktop OAuth v2; `PKCEStateStore` giới hạn bộ nhớ tối đa `1000` entry và TTL `600s`.

### 5.3 Đảm bảo Concurrency & Khôi phục sau Sự cố
- **SQLite WAL & Locking:** Khi kết nối SQLite, hệ thống kích hoạt `PRAGMA journal_mode=WAL;`, `PRAGMA foreign_keys=ON;`, `PRAGMA busy_timeout=5000;`, `PRAGMA synchronous=NORMAL;`. Riêng `POST /api/jobs` sử dụng `BEGIN IMMEDIATE` dưới khóa `video_job_lock(video_asset_id)` để ngăn race condition tạo 2 job trùng trên cùng 1 video.
- **Startup Recovery (`worker.recover_stuck_jobs`):** Khi server khởi động lại, mọi job đang kẹt ở `UPLOADING` (chưa có `tiktok_publish_id`) sẽ được kiểm tra lại phòng/QA/health và khôi phục về `QUEUED` (hoặc `CANCELLED`/`FAILED` tương ứng); các job đã có `tiktok_publish_id` hoặc đang `POLLING` được chuyển `FAILED` với mã `interrupted_during_polling` để operator kiểm tra trên TikTok App trước khi retry, tránh đăng trùng.
- **Circuit Breaker Isolation:** Trong `SchedulerWorker.execute_job`, nhánh `job.publish_mode == "WEB_STUDIO_HANDOFF"` được kiểm tra **trước** nhánh `sandbox_` và nhánh TikTok OAuth API. Mọi ngoại lệ cục bộ của nhánh này không bao giờ gọi `record_job_failure` nên kênh không bao giờ bị khóa nhầm vì lỗi FFmpeg hay đầy lịch 10 ngày.

---

## 6. Biến Cấu hình Hệ thống (`backend/app/config.py`)

Bảng dưới đây liệt kê toàn bộ cấu hình trong `Settings` (đọc từ `.env` và biến môi trường):

| Nhóm | Biến cấu hình | Giá trị mặc định | Mô tả |
| :--- | :--- | :--- | :--- |
| **Server & Storage** | `APP_HOST` | `127.0.0.1` | Host lắng nghe của FastAPI |
| | `APP_PORT` | `8000` | Port lắng nghe của FastAPI |
| | `APP_TIMEZONE` | `Asia/Ho_Chi_Minh` | Múi giờ chuẩn cho lịch đăng và bundle |
| | `DATA_DIR` | `<PROJECT_ROOT>/data` | Thư mục gốc chứa `app.db`, video và `.fernet.key` |
| | `MAX_UPLOAD_SIZE_MB` | `512` | Giới hạn dung lượng file video tải lên |
| | `FFMPEG_TIMEOUT_SEC` | `300` | Timeout tối đa cho bước chuẩn hóa FFmpeg |
| | `FFPROBE_TIMEOUT_SEC` | `30` | Timeout tối đa cho `ffprobe` |
| **PC Web Studio (Cách 2)** | `WEB_STUDIO_UPLOAD_URL` | `https://www.tiktok.com/tiktokstudio/upload` | URL trang upload chính chủ TikTok Studio |
| | `WEB_STUDIO_MIN_SCHEDULE_MINUTES` | `15` | Thời gian tối thiểu từ hiện tại để hẹn lịch Web |
| | `WEB_STUDIO_LEAD_BUFFER_MINUTES` | `20` | Khoảng đệm an toàn khi planner xếp slot Web mới |
| | `WEB_STUDIO_MAX_SCHEDULE_DAYS` | `10` | Giới hạn hẹn lịch tối đa của TikTok Studio Web (`Everyone`) |
| | `DISABLE_OS_SHELL_OPEN` | `false` | Tắt gọi Explorer/Finder khi chạy headless hoặc test |
| **Anti-Spam Policy** | `DEFAULT_ROOM_COOLDOWN_DAYS` | `14` | Số ngày giãn cách mặc định cho cùng 1 mã phòng |
| | `DUPLICATE_KEYFRAME_BLOCK_RATIO` | `0.70` | Ngưỡng tỷ lệ trùng keyframe dHash dẫn đến `BLOCK` |
| | `DUPLICATE_KEYFRAME_WARN_RATIO` | `0.40` | Ngưỡng tỷ lệ trùng keyframe dHash dẫn đến `WARN` |
| | `DUPLICATE_HAMMING_THRESHOLD` | `8` | Khoảng cách Hamming tối đa (trên 64 bit) coi là khớp frame |
| | `CAPTION_SIMILARITY_BLOCK` | `0.70` | Ngưỡng giống caption cũ dẫn đến `BLOCK` |
| | `CAPTION_SIMILARITY_WARN` | `0.50` | Ngưỡng giống caption cũ dẫn đến `WARN` |
| | `MIN_VIDEO_DURATION_SEC` | `8.0` | Thời lượng video tối thiểu (dưới mức này bị `BLOCK`) |
| | `OPTIMAL_MIN_DURATION_SEC` | `15.0` | Thời lượng tối ưu dưới cho video review phòng |
| | `OPTIMAL_MAX_DURATION_SEC` | `60.0` | Thời lượng tối ưu trên cho video review phòng |
| | `SLIDESHOW_STATIC_RATIO_BLOCK` | `0.85` | Tỷ lệ cặp frame đứng yên dẫn đến `BLOCK` |
| | `SLIDESHOW_STATIC_RATIO_WARN` | `0.70` | Tỷ lệ cặp frame đứng yên dẫn đến `WARN` |
| | `ENABLE_FRAME_OCR` | `false` | Bật/tắt quét chữ & mã QR trên khung hình |
| **Scheduler & CB** | `SCHEDULER_POLL_SECONDS` | `30` | Chu kỳ worker kiểm tra job `QUEUED` đến hạn |
| | `MULTI_ACCOUNT_STAGGER_MINUTES` | `30` | Khoảng giãn cách tối thiểu giữa các kênh khác nhau |
| | `MAX_PENDING_INBOX_DRAFTS_24H` | `4` | Ngưỡng nháp chờ/24h (chỉ áp dụng cho `INBOX_DRAFT`) |
| | `CIRCUIT_BREAKER_FAILURE_THRESHOLD` | `2` | Số lỗi liên tiếp kích hoạt tạm dừng kênh |
| | `CIRCUIT_BREAKER_PAUSE_HOURS` | `24` | Thời gian tạm dừng kênh khi đạt ngưỡng lỗi thường |
| | `CIRCUIT_BREAKER_SPAM_PAUSE_HOURS` | `48` | Thời gian tạm dừng kênh khi gặp lỗi `spam_risk` / auth |
| **TikTok API v2** | `TIKTOK_CLIENT_KEY` | `""` | Client Key từ TikTok Developer Portal |
| | `TIKTOK_CLIENT_SECRET` | `""` | Client Secret từ TikTok Developer Portal |
| | `TIKTOK_REDIRECT_URI` | `http://127.0.0.1:8000/api/auth/tiktok/callback` | Callback URI đăng ký trên TikTok App |
| | `TIKTOK_DIRECT_POST_AUDITED` | `false` | Chỉ bật `true` sau khi TikTok duyệt Audit `video.publish` |
| | `TIKTOK_API_BASE_URL` | `https://open.tiktokapis.com` | Base URL của TikTok Open API v2 |
| | `TIKTOK_AUTH_BASE_URL` | `https://www.tiktok.com/v2/auth/authorize/` | URL trang ủy quyền OAuth v2 |
| **Notifications & LLM** | `TELEGRAM_BOT_TOKEN` | `""` | Token bot Telegram thông báo nháp/handoff/CB |
| | `TELEGRAM_CHAT_ID` | `""` | Chat ID nhận thông báo Telegram |
| | `WEBHOOK_URL` | `""` | Generic HTTP POST webhook |
| | `LLM_API_BASE_URL` | `""` | Endpoint OpenAI-compatible tùy chọn để viết mượt caption |
| | `LLM_API_KEY` | `""` | API key cho LLM tùy chọn |
| | `LLM_MODEL` | `""` | Tên model LLM tùy chọn |
