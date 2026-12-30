# 03 — Đặc Tả REST API & Cơ Sở Dữ Liệu (`API & Database Specification`)

Tài liệu này đặc tả toàn bộ hợp đồng REST API (verified 100% theo `backend/app/main.py`, `backend/app/api/routes_*.py`, `backend/app/api/schemas.py`), schema SQLite WAL (`backend/app/db/models.py`, `backend/app/db/session.py`), cơ chế migration cộng thêm (*additive migration*) và máy trạng thái của `PostJob`.

---

## 1. Quy ước Chung của REST API

- **Base URL mặc định:** `http://127.0.0.1:8000`
- **Định dạng thời gian:** Tất cả trường datetime trong JSON response được serialize qua `utc_iso(dt)` ở chuẩn ISO-8601 UTC kèm offset `+00:00` (ví dụ `2026-12-31T11:23:10+00:00`).
- **Chuẩn lỗi HTTP:**
  - `400 Bad Request`: Dữ liệu đầu vào sai định dạng (file CSV không phải UTF-8, `publish_mode`/`warmup_stage`/`status` không hợp lệ, `target_path` vượt ra ngoài `data_dir`, sai chế độ cho Web Handoff).
  - `404 Not Found`: Không tìm thấy `account_id`, `room_id`, `video_id`, `job_id` hoặc file vật lý trên đĩa.
  - `409 Conflict`: Xung đột trạng thái hoặc trùng tài nguyên (`room_code` đã tồn tại; xóa account/room/video khi đang `UPLOADING`/`POLLING`; tạo job trùng cho `VideoAsset` đang active; gọi `run-now` hoặc `confirm-web-handoff` sai trạng thái hợp lệ).
  - `413 Content Too Large`: File video vượt `MAX_UPLOAD_SIZE_MB` (`512 MB`) hoặc CSV vượt `5 MB`.
  - `422 Unprocessable Entity`: Vi phạm luật Anti-Spam / nghiệp vụ (phòng `RENTED`, video `QAStatus.BLOCK`, kênh `PAUSED`, caption `BLOCK`, thiếu thông tin Direct Post UX, khung giờ `WEB_STUDIO_HANDOFF` ngoài `[+15m, +10d]`, FFmpeg lỗi khi chuẩn bị ngay).
  - `502 Bad Gateway`: Lỗi giao tiếp upstream TikTok Open API v2.

---

## 2. Tham chiếu REST API Chi tiết

### 2.1 System (`backend/app/main.py`)

#### `GET /api/system/status`
Trả về trạng thái hạ tầng cục bộ và các ngưỡng cấu hình cho UI.

**Response `200 OK`:**
```json
{
  "status": "ok",
  "timezone": "Asia/Ho_Chi_Minh",
  "ffmpeg_available": true,
  "ffprobe_available": true,
  "tiktok_oauth_configured": false,
  "tiktok_direct_post_audited": false,
  "frame_ocr_enabled": false,
  "notifier_configured": false,
  "llm_configured": false,
  "max_upload_size_mb": 512,
  "max_pending_inbox_drafts_24h": 4,
  "web_studio_upload_url": "https://www.tiktok.com/tiktokstudio/upload",
  "web_studio_min_schedule_minutes": 15,
  "web_studio_max_schedule_days": 10,
  "os_reveal_supported": true
}
```

---

### 2.2 Auth & Tạo Kênh (`backend/app/api/routes_auth.py`)

| Method & Path | Mô tả | Tham số / Body | Mã lỗi chính |
| :--- | :--- | :--- | :--- |
| `GET /api/auth/tiktok/start` | Tạo URL ủy quyền TikTok OAuth v2 PKCE (hex SHA-256) | Query: `publish_mode` (`INBOX_DRAFT` \| `DIRECT_POST`), `district_focus` | `400` (chưa cấu hình `TIKTOK_CLIENT_KEY` / `SECRET`) |
| `GET /api/auth/tiktok/callback` | Nhận `code`, `state`, đổi token, mã hóa Fernet, lưu/cập nhật `TikTokAccount` và redirect `/` | Query: `code`, `state`, `error`, `error_description` | `400` (thiếu/hết hạn state), `502` (thiếu `open_id`) |
| `POST /api/auth/demo-account` | Tạo kênh cục bộ **$0 PC Web Studio Handoff** (`webstudio_*`) hoặc **Sandbox** (`sandbox_*`) không cần OAuth key | JSON (`DemoAccountCreate`) | `422` (validation) |

#### `POST /api/auth/demo-account`
- **Request (`DemoAccountCreate`):**
  ```json
  {
    "nickname": "Trọ Xinh Bình Thạnh",
    "district_focus": "Quận Bình Thạnh",
    "publish_mode": "WEB_STUDIO_HANDOFF",
    "warmup_stage": "WARMUP",
    "is_local_web": true
  }
  ```
- **Quy tắc sinh tài khoản:** Nếu `publish_mode == "WEB_STUDIO_HANDOFF"` hoặc `is_local_web == true`, hệ thống gán `open_id = "webstudio_<12 hex>"` và `token_scope = "web.studio.handoff"`; ngược lại gán `open_id = "sandbox_<12 hex>"` và `token_scope = "sandbox.local"`. Nếu `warmup_stage == "WARMUP"` thì `daily_post_cap = 1`, nếu `ESTABLISHED` thì `daily_post_cap = 2`.
- **Response `200 OK`:**
  ```json
  {
    "id": "uuid",
    "open_id": "webstudio_a1b2c3d4e5f6",
    "nickname": "Trọ Xinh Bình Thạnh",
    "district_focus": "Quận Bình Thạnh",
    "publish_mode": "WEB_STUDIO_HANDOFF",
    "warmup_stage": "WARMUP",
    "is_sandbox": false,
    "is_local_web": true
  }
  ```

---

### 2.3 Quản lý Kênh (`backend/app/api/routes_accounts.py`)

| Method & Path | Mô tả | Request / Query | Mã lỗi chính |
| :--- | :--- | :--- | :--- |
| `GET /api/accounts` | Liệt kê kênh kèm `health_allowed`, `today_posts`, `pending_drafts_24h`, `is_sandbox`, `is_local_web` | — | — |
| `PATCH /api/accounts/{account_id}` | Cập nhật `nickname`, `district_focus`, `publish_mode`, `warmup_stage`, `daily_post_cap` (`1..4`), `min_gap_minutes` (`180..2880`) | JSON (`AccountUpdate`) | `400`, `404` |
| `POST /api/accounts/{account_id}/pause` | Tạm dừng thủ công kênh trong `hours` (`1..168`, mặc định `24`) | JSON (`AccountPauseRequest`: `hours`, `reason`) | `404` |
| `POST /api/accounts/{account_id}/resume` | Mở khóa kênh sau khi bị `PAUSED`, reset `consecutive_failures = 0` | Query: `target_stage` (`WARMUP` \| `ESTABLISHED`) | `400`, `404` |
| `GET /api/accounts/{account_id}/creator-info` | Lấy Creator Info (cache 5 phút cho OAuth; trả mock preview cho `webstudio_` / `sandbox_`) | Query: `force_refresh` (`bool`) | `400`, `404`, `502` |
| `GET /api/accounts/{account_id}/health-logs` | Lấy nhật ký sức khỏe / Circuit Breaker của kênh | Query: `limit` (`1..200`, mặc định `30`) | — |
| `DELETE /api/accounts/{account_id}` | Xóa kênh (chặn nếu đang có job `UPLOADING` / `POLLING`) | — | `404`, `409` |

*Lưu ý:* Không thể bỏ trạng thái `PAUSED` bằng `PATCH /api/accounts/{id}` (trả `400`); bắt buộc dùng `POST /api/accounts/{id}/resume` để lưu vết `ChannelHealthLog`.

---

### 2.4 Kho Phòng Trọ (`backend/app/api/routes_rooms.py`)

| Method & Path | Mô tả | Request / Query | Mã lỗi chính |
| :--- | :--- | :--- | :--- |
| `GET /api/rooms` | Liệt kê phòng kèm `cooldown_remaining_days` và `video_count` | — | — |
| `POST /api/rooms` | Thêm phòng mới (`RoomCreate`) | JSON (`room_code`, `district`, `price_vnd > 0`, `area_m2 > 0`, `cooldown_days` `1..90`, ...) | `409` (trùng `room_code`) |
| `POST /api/rooms/import-csv` | Import hàng loạt từ CSV UTF-8 (tối đa `5 MB`; cột bắt buộc: `room_code`, `district`, `price_vnd`) | `multipart/form-data` (`file`) | `400`, `413` |
| `PATCH /api/rooms/{room_id}` | Cập nhật thông tin hoặc chuyển `status` (`AVAILABLE` \| `RENTED`) | JSON (`RoomUpdate`) | `400`, `404` |
| `DELETE /api/rooms/{room_id}` | Xóa phòng và file media liên quan trên đĩa | — | `404`, `409` (đang `UPLOADING`/`POLLING`) |

**Hành vi đặc biệt khi `PATCH /api/rooms/{room_id}` đặt `status = "RENTED"`:**
- Tự động hủy tất cả job `QUEUED` và `READY_FOR_WEB_STUDIO` gắn với phòng (`error_code = "room_marked_rented"`).
- Trả thêm `cancelled_jobs` (số job đã tự hủy) và `scheduled_on_web_warning_count` (số job đang ở trạng thái `SCHEDULED_ON_WEB` cần người dùng vào TikTok Studio Web gỡ thủ công).

---

### 2.5 Video & Anti-Spam QA (`backend/app/api/routes_videos.py`)

| Method & Path | Mô tả | Request / Query | Mã lỗi chính |
| :--- | :--- | :--- | :--- |
| `GET /api/videos` | Danh sách video kèm `normalized_ready`, `thumbnail_url`, `qa_status`, `qa_report` | Query: `room_id` (tùy chọn) | — |
| `POST /api/videos/upload` | Upload video (`.mp4/.mov/.m4v/.webm/.mkv`, tối đa `512 MB`), chạy Anti-Spam 5 lớp và FFmpeg normalize (nếu `can_schedule=true` và `skip_normalize=false`) | `multipart/form-data`: `room_id`, `skip_normalize` (`bool`), `file` | `400`, `404`, `413`, `422` |
| `GET /api/videos/{video_id}/thumbnail` | Trả ảnh JPEG thumbnail trích xuất từ giữa video | — | `404` |
| `DELETE /api/videos/{video_id}` | Xóa bản ghi `VideoAsset` và các file `raw_path`, `normalized_path`, `thumbnail_path` | — | `404`, `409` (đang `UPLOADING`/`POLLING`) |

---

### 2.6 Caption Studio & Linter (`backend/app/api/routes_captions.py`)

| Method & Path | Mô tả | Request / Response | Mã lỗi chính |
| :--- | :--- | :--- | :--- |
| `GET /api/captions/angles` | Liệt kê 6 mã góc review (`REVIEW_ANGLES`) và nhãn tiếng Việt | `[{"code": "...", "label": "..."}]` | — |
| `POST /api/captions/generate` | Sinh caption theo 6 góc (hoặc `angle` chỉ định), tự xoay vòng tránh 3 góc gần nhất và chạy `lint_caption` | Body (`CaptionGenerateRequest`): `{ room_id, account_id?, angle?, use_llm? }` | `404` |
| `POST /api/captions/lint` | Kiểm tra real-time caption chống SĐT, Zalo/FB, link, hashtag, in hoa, SEO quận và độ trùng với 30 bài gần nhất | Body (`CaptionLintRequest`): `{ caption, account_id?, room_id?, expected_district? }` | — |

---

### 2.7 PostJob & PC Web Studio Handoff (`backend/app/api/routes_jobs.py`)

| Method & Path | Mô tả | Request / Query | Mã lỗi chính |
| :--- | :--- | :--- | :--- |
| `GET /api/jobs` | Liệt kê `PostJob` (sắp theo `scheduled_at` giảm dần), kèm 10 `events` mới nhất mỗi job | Query: `account_id`, `status` | — |
| `POST /api/jobs/plan-slot` | Xem trước khung giờ vàng tiếp theo theo `publish_mode` (`publish_mode` tùy chọn, mặc định theo `account.publish_mode`) | Body (`SlotPlanRequest`): `{ account_id, publish_mode? }` | `404`, `422` |
| `POST /api/jobs` | Tạo `PostJob` dưới `video_job_lock` + `BEGIN IMMEDIATE`; nếu `publish_mode == "WEB_STUDIO_HANDOFF"` và `prepare_immediately=true`, chuẩn hóa & chuyển thẳng `READY_FOR_WEB_STUDIO` | Body (`PostJobCreate`) | `404`, `409`, `422` |
| `POST /api/jobs/web-handoff/prepare` | Chuẩn bị hàng loạt job `QUEUED` sang `READY_FOR_WEB_STUDIO` theo `horizon_days` (`1..10`, mặc định `7`) hoặc `job_ids` chỉ định | Body (`WebHandoffPrepareRequest`) | `422` |
| `POST /api/jobs/{job_id}/run-now` | Chạy ngay 1 job `QUEUED`: nếu `WEB_STUDIO_HANDOFF` -> chuẩn bị 3 pha sang `READY_FOR_WEB_STUDIO`; nếu `sandbox_` -> mô phỏng; nếu OAuth -> gọi `worker.execute_job` | — | `404`, `409`, `422` |
| `GET /api/jobs/{job_id}/web-handoff-bundle` | Lấy toàn bộ gói bàn giao (full caption, đường dẫn MP4 sạch, khung giờ ICT, kiểm tra cửa sổ 15m–10d, checklist) | — | `400`, `404` |
| `POST /api/jobs/{job_id}/reveal-file` | Mở trình quản lý tệp OS chọn sẵn file MP4 sạch (an toàn trong `data_dir`, tắt OS spawn khi `TESTING=1` hoặc `DISABLE_OS_SHELL_OPEN=true`) | — | `400`, `404` |
| `POST /api/jobs/{job_id}/confirm-web-handoff` | Xác nhận kết quả thao tác trên TikTok Studio Web (`SCHEDULED_ON_WEB`, `PUBLISHED`, `RETURN_TO_QUEUE`) | Body (`WebHandoffConfirmRequest`) | `400`, `404`, `409`, `422` |
| `POST /api/jobs/{job_id}/confirm-published` | Xác nhận bài `INBOX_READY` đã được bấm đăng trên App TikTok -> `PUBLISHED` & cập nhật `room.last_posted_at` | — | `400`, `404` |
| `POST /api/jobs/{job_id}/flag-fyp-warning` | Gắn cờ 0-view / không đủ điều kiện FYP và tùy chọn tạm dừng kênh (`auto_pause_hours` `0..168`) | Body (`JobFypWarningRequest`): `{ reason, auto_pause_hours }` | `404` |
| `PATCH /api/jobs/{job_id}/metrics` | Lưu lượt xem sau 24h cho job `PUBLISHED`; trả `reach_tier` (`WARNING_LOW_REACH` `<50`, `BASELINE` `<300`, `HEALTHY_FYP` `>=300`) | Body (`JobMetricsUpdate`): `{ views_24h >= 0 }` | `400`, `404` |
| `POST /api/jobs/{job_id}/cancel` | Hủy job ở trạng thái `QUEUED`, `DRAFT`, `FAILED`, `READY_FOR_WEB_STUDIO`, `SCHEDULED_ON_WEB` (tính lại `room.last_posted_at` nếu đang `SCHEDULED_ON_WEB`) | — | `400`, `404` |
| `POST /api/jobs/{job_id}/retry` | Đưa job `FAILED` về `QUEUED` ở slot hợp lệ kế tiếp, xóa `handoff_*` và lỗi cũ | — | `400`, `404`, `422` |

#### Chi tiết Payload các Endpoint `WEB_STUDIO_HANDOFF`

1. **`POST /api/jobs/web-handoff/prepare`**
   - Request:
     ```json
     {
       "account_id": null,
       "job_ids": null,
       "horizon_days": 7
     }
     ```
   - Response `200 OK`:
     ```json
     {
       "ok": true,
       "prepared_count": 3,
       "skipped_count": 1,
       "cancelled_count": 0,
       "prepared_job_ids": ["job-1", "job-2", "job-3"],
       "skipped": [
         { "job_id": "job-4", "reason": "already_prepared" }
       ]
     }
     ```
   - Các `reason` có thể xuất hiện trong `skipped`: `job_not_found`, `account_mismatch`, `unsupported_publish_mode`, `already_prepared`, `invalid_status:<status>`, `worker_in_progress`, `video_qa_blocked`, `account_paused`, `caption_blocked`, `unsafe_video_path`, `video_file_missing`, `ffmpeg_normalize_failed`, `outside_10d_web_studio_window`, `no_slot_in_10d_window`.

2. **`GET /api/jobs/{job_id}/web-handoff-bundle`**
   - Response `200 OK`:
     ```json
     {
       "job_id": "uuid",
       "status": "READY_FOR_WEB_STUDIO",
       "publish_mode": "WEB_STUDIO_HANDOFF",
       "account_nickname": "Trọ Xinh Bình Thạnh",
       "room_code": "BT-P25-302",
       "room_district": "Quận Bình Thạnh",
       "room_price_vnd": 4500000,
       "caption_text": "...",
       "hashtags": ["#reviewphongtro", "#phongtrobinhthanh"],
       "full_caption": "...\n\n#reviewphongtro #phongtrobinhthanh",
       "video_file_path": "E:\\tools\\tiktok-room-autoposter\\data\\normalized_videos\\vid.mp4",
       "video_folder_path": "E:\\tools\\tiktok-room-autoposter\\data\\normalized_videos",
       "video_filename": "vid.mp4",
       "normalized_ready": true,
       "file_exists": true,
       "file_size_bytes": 12345678,
       "duration_sec": 28.5,
       "recommended_web_scheduled_at_utc": "2026-12-31T11:23:10+00:00",
       "recommended_web_scheduled_at_local": "2026-12-31T18:23:10+07:00",
       "recommended_local_date": "2026-12-31",
       "recommended_local_time": "18:23",
       "window_valid": true,
       "window_note": "Hợp lệ trong khung TikTok Studio Web (tối thiểu +15 phút, tối đa +10 ngày).",
       "studio_upload_url": "https://www.tiktok.com/tiktokstudio/upload",
       "recommended_privacy": "PUBLIC_TO_EVERYONE",
       "recommended_privacy_label": "Everyone (Công khai)",
       "checklist": [
         "1. Kéo thả file MP4 đã chuẩn hóa sạch từ cửa sổ Explorer vào TikTok Studio Web.",
         "2. Dán caption & hashtag đã copy (đã qua bộ lọc Anti-Spam 5 lớp).",
         "3. Chọn quyền xem Everyone (Công khai) và đặt lịch Schedule đúng khung giờ đề xuất.",
         "4. Quay lại Studio bấm 'Đã hẹn lịch trên TikTok Studio' hoặc 'Đã đăng ngay' để cập nhật Cooldown & Daily Cap."
       ]
     }
     ```

3. **`POST /api/jobs/{job_id}/reveal-file`**
   - Response `200 OK`:
     ```json
     {
       "ok": true,
       "opened": true,
       "simulated_in_test": false,
       "file_path": "E:\\tools\\tiktok-room-autoposter\\data\\normalized_videos\\vid.mp4",
       "folder_path": "E:\\tools\\tiktok-room-autoposter\\data\\normalized_videos",
       "filename": "vid.mp4"
     }
     ```

4. **`POST /api/jobs/{job_id}/confirm-web-handoff`**
   - Request (`WebHandoffConfirmRequest`):
     ```json
     {
       "outcome": "SCHEDULED_ON_WEB",
       "web_scheduled_at": "2026-12-31T18:23:00+07:00",
       "note": "Đã chọn Everyone + Schedule chuẩn trên Chrome"
     }
     ```
   - Response `200 OK`:
     ```json
     {
       "ok": true,
       "job_id": "uuid",
       "status": "SCHEDULED_ON_WEB",
       "scheduled_at": "2026-12-31T11:23:00+00:00",
       "web_scheduled_at": "2026-12-31T11:23:00+00:00",
       "room_last_posted_at": "2026-12-31T11:23:00+00:00"
     }
     ```

---

## 3. Schema Cơ sở Dữ liệu SQLite WAL (`data/app.db`)

Engine SQLite luôn khởi tạo các PRAGMA:
- `PRAGMA journal_mode=WAL;`
- `PRAGMA foreign_keys=ON;`
- `PRAGMA busy_timeout=5000;`
- `PRAGMA synchronous=NORMAL;`

Hệ thống gồm **6 bảng**:

### 3.1 Bảng `tiktok_accounts`
| Cột | Kiểu SQLAlchemy / SQLite | Ràng buộc & Mặc định |
| :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` (UUID4) |
| `open_id` | `String(128)` | `UNIQUE NOT NULL`, index `ix_tiktok_accounts_open_id` |
| `nickname` | `String(128)` | `NOT NULL` |
| `avatar_url` | `Text` | `NOT NULL DEFAULT ''` |
| `district_focus` | `String(128)` | `NOT NULL DEFAULT ''` |
| `publish_mode` | `String(32)` | `NOT NULL DEFAULT 'INBOX_DRAFT'` |
| `warmup_stage` | `String(32)` | `NOT NULL DEFAULT 'WARMUP'` |
| `warmup_started_at` | `DateTime(timezone=True)` | `utcnow` |
| `daily_post_cap` | `Integer` | `NOT NULL DEFAULT 1` |
| `min_gap_minutes` | `Integer` | `NOT NULL DEFAULT 210` |
| `encrypted_access_token` | `Text` | `NOT NULL DEFAULT ''` |
| `encrypted_refresh_token` | `Text` | `NOT NULL DEFAULT ''` |
| `token_scope` | `Text` | `NOT NULL DEFAULT ''` |
| `token_expires_at` | `DateTime(timezone=True)` | `NULL` |
| `refresh_expires_at` | `DateTime(timezone=True)` | `NULL` |
| `creator_info_json` | `Text` | `NOT NULL DEFAULT '{}'` |
| `creator_info_synced_at` | `DateTime(timezone=True)` | `NULL` |
| `paused_until` | `DateTime(timezone=True)` | `NULL` |
| `pause_reason` | `Text` | `NOT NULL DEFAULT ''` |
| `consecutive_failures` | `Integer` | `NOT NULL DEFAULT 0` |
| `created_at`, `updated_at` | `DateTime(timezone=True)` | `utcnow` |

### 3.2 Bảng `rooms`
| Cột | Kiểu | Ràng buộc & Mặc định |
| :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` |
| `room_code` | `String(64)` | `UNIQUE NOT NULL`, index `ix_rooms_room_code` |
| `title` | `String(200)` | `NOT NULL DEFAULT ''` |
| `district` | `String(128)` | `NOT NULL`, index `ix_rooms_district` |
| `ward` | `String(128)` | `NOT NULL DEFAULT ''` |
| `room_type` | `String(64)` | `NOT NULL DEFAULT 'studio'` |
| `price_vnd` | `Integer` | `NOT NULL` |
| `area_m2` | `Float` | `NOT NULL DEFAULT 25.0` |
| `amenities_json` | `Text` | `NOT NULL DEFAULT '[]'` |
| `pros_text`, `cons_text` | `Text` | `NOT NULL DEFAULT ''` |
| `status` | `String(32)` | `NOT NULL DEFAULT 'AVAILABLE'` |
| `last_posted_at` | `DateTime(timezone=True)` | `NULL` |
| `cooldown_days` | `Integer` | `NOT NULL DEFAULT 14` |
| `created_at`, `updated_at` | `DateTime(timezone=True)` | `utcnow` |

### 3.3 Bảng `video_assets`
| Cột | Kiểu | Ràng buộc & Mặc định |
| :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` |
| `room_id` | `String(36)` | `FK -> rooms.id ON DELETE CASCADE`, index |
| `original_filename` | `String(255)` | `NOT NULL` |
| `raw_path`, `normalized_path`, `thumbnail_path` | `Text` | `normalized_path`/`thumbnail_path` default `''` |
| `sha256_hash` | `String(64)` | `NOT NULL`, index |
| `keyframe_dhashes_json` | `Text` | `NOT NULL DEFAULT '[]'` |
| `file_size_bytes`, `width`, `height` | `Integer` | `NOT NULL DEFAULT 0` |
| `duration_sec`, `fps`, `avg_motion_score`, `static_pair_ratio` | `Float` | `NOT NULL DEFAULT 0.0` |
| `has_audio` | `Boolean` | `NOT NULL DEFAULT True` |
| `ocr_findings_json` | `Text` | `NOT NULL DEFAULT '[]'` |
| `qa_status` | `String(16)` | `NOT NULL DEFAULT 'PENDING'` |
| `qa_report_json` | `Text` | `NOT NULL DEFAULT '{}'` |
| `created_at` | `DateTime(timezone=True)` | `utcnow` |

### 3.4 Bảng `post_jobs` & Additive Migration
| Cột | Kiểu | Ràng buộc & Mặc định |
| :--- | :--- | :--- |
| `id` | `String(36)` | `PRIMARY KEY` |
| `account_id` | `String(36)` | `FK -> tiktok_accounts.id ON DELETE CASCADE`, index |
| `video_asset_id` | `String(36)` | `FK -> video_assets.id ON DELETE CASCADE`, index |
| `caption_text` | `Text` | `NOT NULL` |
| `hashtags_json` | `Text` | `NOT NULL DEFAULT '[]'` |
| `review_angle` | `String(64)` | `NOT NULL DEFAULT 'HONEST_PROS_CONS'` |
| `publish_mode` | `String(32)` | `NOT NULL DEFAULT 'INBOX_DRAFT'`, index `ix_post_jobs_publish_mode` |
| `privacy_level` | `String(64)` | `NOT NULL DEFAULT ''` |
| `disable_comment`, `disable_duet`, `disable_stitch` | `Boolean` | `NOT NULL DEFAULT False` |
| `is_commercial_content`, `brand_organic_toggle`, `brand_content_toggle`, `music_consent_accepted` | `Boolean` | `NOT NULL DEFAULT False` |
| `scheduled_at` | `DateTime(timezone=True)` | `NOT NULL`, index |
| `status` | `String(32)` | `NOT NULL DEFAULT 'QUEUED'`, index |
| `tiktok_publish_id`, `error_code` | `String(128)` | `NOT NULL DEFAULT ''` |
| `error_message` | `Text` | `NOT NULL DEFAULT ''` |
| `uploaded_at`, `published_at` | `DateTime(timezone=True)` | `NULL` |
| `handoff_prepared_at` | `DateTime(timezone=True)` | `NULL` *(Additive Migration)* |
| `recommended_web_scheduled_at` | `DateTime(timezone=True)` | `NULL` *(Additive Migration)* |
| `web_scheduled_at` | `DateTime(timezone=True)` | `NULL` *(Additive Migration)* |
| `handoff_notes` | `Text` | `NOT NULL DEFAULT ''` *(Additive Migration)* |
| `views_24h` | `Integer` | `NULL` |
| `fyp_warning_flagged` | `Boolean` | `NOT NULL DEFAULT False` |
| `created_at`, `updated_at` | `DateTime(timezone=True)` | `utcnow` |

**Cơ chế nâng cấp schema an toàn (`DatabaseManager._apply_additive_migrations`):**
Khi khởi động, `DatabaseManager.create_all()` chạy `Base.metadata.create_all()` rồi kiểm tra `PRAGMA table_info(post_jobs)`. Các cột/index sau sẽ được bổ sung bằng `ALTER TABLE` / `CREATE INDEX IF NOT EXISTS` nếu chưa tồn tại mà không làm mất dữ liệu cũ:

| Đối tượng nâng cấp | DDL SQLite thực thi |
| :--- | :--- |
| `handoff_prepared_at` | `ALTER TABLE post_jobs ADD COLUMN handoff_prepared_at DATETIME` |
| `recommended_web_scheduled_at` | `ALTER TABLE post_jobs ADD COLUMN recommended_web_scheduled_at DATETIME` |
| `web_scheduled_at` | `ALTER TABLE post_jobs ADD COLUMN web_scheduled_at DATETIME` |
| `handoff_notes` | `ALTER TABLE post_jobs ADD COLUMN handoff_notes TEXT NOT NULL DEFAULT ''` |
| `ix_post_jobs_publish_mode` | `CREATE INDEX IF NOT EXISTS ix_post_jobs_publish_mode ON post_jobs (publish_mode)` |

### 3.5 Bảng `publish_events` và `channel_health_logs`
- **`publish_events`:** `id`, `job_id` (FK `post_jobs.id` cascade, index), `stage` (`String(64)`), `level` (`String(16)`, default `'INFO'`), `message` (`Text`), `payload_json` (`Text`, default `'{}'`), `created_at`.
- **`channel_health_logs`:** `id`, `account_id` (FK `tiktok_accounts.id` cascade, index), `event_type` (`String(64)`), `severity` (`String(16)`, default `'INFO'`), `detail` (`Text`), `created_at`.

---

## 4. Máy Trạng Thái `PostJob` (Cả 3 Chế độ)

```mermaid
stateDiagram-v2
    [*] --> QUEUED: POST /api/jobs (prepare_immediately=false hoặc API mode)
    [*] --> READY_FOR_WEB_STUDIO: POST /api/jobs (WEB_STUDIO_HANDOFF & prepare_immediately=true)

    QUEUED --> READY_FOR_WEB_STUDIO: WEB_STUDIO_HANDOFF via /web-handoff/prepare, /run-now, hoặc Worker due
    QUEUED --> UPLOADING: INBOX_DRAFT / DIRECT_POST via Worker hoặc /run-now (OAuth)
    QUEUED --> INBOX_READY: INBOX_DRAFT (Sandbox simulation)
    QUEUED --> PUBLISHED: DIRECT_POST (Sandbox simulation)
    QUEUED --> CANCELLED: User /cancel hoặc Room marked RENTED

    UPLOADING --> POLLING: Upload chunks xong (có publish_id)
    UPLOADING --> QUEUED: Crash recovery khi chưa có publish_id
    UPLOADING --> FAILED: TikTok API error / Timeout / Interrupted

    POLLING --> INBOX_READY: SEND_TO_USER_INBOX
    POLLING --> PUBLISHED: PUBLISH_COMPLETE
    POLLING --> FAILED: FAILED / Poll timeout / Crash recovery

    INBOX_READY --> PUBLISHED: POST /confirm-published

    READY_FOR_WEB_STUDIO --> SCHEDULED_ON_WEB: confirm-web-handoff(SCHEDULED_ON_WEB)
    READY_FOR_WEB_STUDIO --> PUBLISHED: confirm-web-handoff(PUBLISHED)
    READY_FOR_WEB_STUDIO --> QUEUED: confirm-web-handoff(RETURN_TO_QUEUE)
    READY_FOR_WEB_STUDIO --> CANCELLED: User /cancel hoặc Room marked RENTED

    SCHEDULED_ON_WEB --> PUBLISHED: confirm-web-handoff(PUBLISHED)
    SCHEDULED_ON_WEB --> QUEUED: confirm-web-handoff(RETURN_TO_QUEUE)
    SCHEDULED_ON_WEB --> CANCELLED: User /cancel (recompute room.last_posted_at)

    FAILED --> QUEUED: POST /retry
```
