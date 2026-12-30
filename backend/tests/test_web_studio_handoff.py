"""Black-box acceptance & regression tests for Cách 2: PC Web Studio Handoff (WEB_STUDIO_HANDOFF)."""

from __future__ import annotations

import json
import random
import sqlite3
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db.models import (
    JobStatus,
    PostJob,
    PublishEvent,
    PublishMode,
    QAStatus,
    Room,
    RoomStatus,
    TikTokAccount,
    VideoAsset,
    WarmupStage,
)
from app.db.session import DatabaseManager
from app.main import create_app
from app.notifications.notifier import Notifier
from app.scheduler.planner import ScheduledSlotInfo, plan_next_slot
from app.scheduler.worker import SchedulerWorker
from app.services.web_handoff import reveal_file_in_os
from app.tiktok.client import TikTokContentPostingClient

ICT = ZoneInfo("Asia/Ho_Chi_Minh")
CLEAN_CAPTION = (
    "Đi xem thực tế phòng studio 25m2 Quận 7 tầm 4.5 triệu, cửa sổ thoáng mát. "
    "Nhắn tin TikTok để mình gửi thêm góc quay nhé."
)


def _unique_caption(idx: int) -> str:
    openers = [
        "Góc review chân thực căn hộ mini sáng sủa ở Quận 7 dành cho sinh viên và nhân viên văn phòng.",
        "Hôm nay dẫn mọi người xem nhanh căn trọ gác lửng mới sơn sửa sạch sẽ gần cầu Kênh Tẻ.",
        "Trải nghiệm thực tế một phòng ban công rộng, nhiều nắng tự nhiên tại khu vực Quận 7.",
        "Chia sẻ chi tiết ưu nhược điểm căn phòng full nội thất cơ bản vừa trống sáng nay.",
        "Đi khảo sát nhanh dãy trọ yên tĩnh có hầm để xe và bảo vệ trực đêm ở Quận 7.",
        "Thêm một lựa chọn phòng ở ghép hoặc ở một mình cực gọn gàng ngay trục đường lớn.",
        "Review thẳng thắn căn phòng giá mềm, không chung chủ và giờ giấc đi lại thoải mái.",
        "Cập nhật phòng mới tinh vừa hoàn thiện nội thất gỗ, phù hợp người đi làm gần khu chế xuất.",
    ]
    bodies = [
        "Ưu điểm là hành lang rộng, có máy lạnh tiết kiệm điện và khu phơi đồ riêng biệt.",
        "Điểm cộng lớn nằm ở toilet sạch sẽ, nước mạnh và hẻm xe hơi vào tận cổng an toàn.",
        "Nhược điểm nhỏ là thang bộ lên tầng hai nhưng bù lại cực kỳ yên tĩnh ban đêm.",
        "Chi phí điện nước tính theo công tơ minh bạch, wifi mạnh sẵn sàng làm việc tại nhà.",
        "Xung quanh có nhiều quán ăn bình dân, siêu thị tiện lợi mở cửa muộn rất dễ mua đồ.",
        "Phòng có sẵn tủ quần áo, kệ bếp nhỏ nấu ăn nhẹ và cửa sổ đón gió rất dễ chịu.",
        "Khu dân cư an ninh, khóa vân tay hai lớp nên đi làm về khuya cũng rất an tâm.",
        "Không gian bố trí hợp lý, tách khu ngủ và khu bếp gọn gàng không bị ám mùi.",
    ]
    ctas = [
        "Nhắn tin TikTok mình gửi định vị xem trực tiếp.",
        "Bình luận khu vực bạn tìm để mình gợi ý thêm.",
        "Inbox kênh để nhận clip quay chi tiết từng góc.",
        "Liên hệ qua tin nhắn TikTok nếu cần xem buổi tối.",
        "Để lại bình luận mình báo chi phí dự kiến nhé.",
        "Nhắn mình trước khi qua để giữ lịch mở cửa.",
        "Theo dõi kênh để cập nhật thêm phòng trống tuần này.",
        "Cần hỏi thêm thông số phòng cứ nhắn tin cho mình.",
    ]
    return f"{openers[idx % len(openers)]} {bodies[(idx * 3) % len(bodies)]} {ctas[(idx * 5) % len(ctas)]} (mã tin {idx + 101})."


@pytest.fixture(autouse=True)
def _guard_against_real_os_shell_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure no test ever spawns a real OS Explorer/Finder/xdg-open window even if TESTING!=1."""

    def _forbid_os_open(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args", "")
        cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        if any(bin_name in cmd_str.lower() for bin_name in ("explorer.exe", "xdg-open", "open -r")):
            raise AssertionError(f"Unexpected real OS file-manager spawn blocked by test guard: {cmd_str}")
        raise AssertionError(f"Unexpected subprocess.Popen blocked in test_web_studio_handoff: {cmd_str}")

    monkeypatch.setattr("app.services.web_handoff.subprocess.Popen", _forbid_os_open)


def _make_app(tmp_path: Path, **setting_overrides):
    settings = Settings(
        data_dir=tmp_path / "data",
        disable_os_shell_open=setting_overrides.pop("disable_os_shell_open", True),
        tiktok_direct_post_audited=setting_overrides.pop("tiktok_direct_post_audited", False),
        tiktok_client_key=setting_overrides.pop("tiktok_client_key", ""),
        tiktok_client_secret=setting_overrides.pop("tiktok_client_secret", ""),
        **setting_overrides,
    )
    return create_app(settings=settings, db_path=tmp_path / "web_handoff_test.db", start_scheduler=False)


def _seed_room_and_video(
    app,
    *,
    room_code: str = "WH-01",
    district: str = "Quận 7",
    room_status: str = RoomStatus.AVAILABLE.value,
    qa_status: str = QAStatus.PASS.value,
    create_raw: bool = True,
    create_normalized: bool = True,
    sha_suffix: str = "1",
) -> tuple[str, str, Path]:
    container = app.state.container
    container.settings.ensure_directories()
    raw_path = container.settings.raw_videos_dir / f"raw_{room_code}_{sha_suffix}.mp4"
    norm_path = container.settings.normalized_videos_dir / f"norm_{room_code}_{sha_suffix}.mp4"
    if create_raw:
        raw_path.write_bytes(b"RAW_MP4_DATA_" + sha_suffix.encode("utf-8"))
    if create_normalized:
        norm_path.write_bytes(b"NORM_MP4_DATA_" + sha_suffix.encode("utf-8"))

    with container.db.session_factory() as session:
        room = Room(
            room_code=room_code,
            title=f"Phòng studio {district}",
            district=district,
            price_vnd=4_500_000,
            area_m2=25.0,
            status=room_status,
            cooldown_days=14,
        )
        session.add(room)
        session.flush()
        video = VideoAsset(
            room_id=room.id,
            original_filename=f"room_{room_code}.mp4",
            raw_path=str(raw_path),
            normalized_path=str(norm_path) if create_normalized else "",
            sha256_hash=f"sha_{room_code}_{sha_suffix}",
            file_size_bytes=len(b"NORM_MP4_DATA_" + sha_suffix.encode("utf-8")) if create_normalized else 100,
            duration_sec=24.5,
            has_audio=True,
            qa_status=qa_status,
        )
        session.add(video)
        session.commit()
        return room.id, video.id, norm_path if create_normalized else raw_path


# ---------------------------------------------------------------------------
# 1. Additive SQLite Legacy Migration Safety
# ---------------------------------------------------------------------------


def test_additive_sqlite_legacy_migration_preserves_data_and_is_idempotent(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy_app.db"
    conn = sqlite3.connect(legacy_db)
    try:
        conn.executescript(
            """
            CREATE TABLE tiktok_accounts (
                id VARCHAR(36) PRIMARY KEY,
                open_id VARCHAR(128) NOT NULL UNIQUE,
                nickname VARCHAR(128) NOT NULL,
                avatar_url TEXT NOT NULL DEFAULT '',
                district_focus VARCHAR(128) NOT NULL DEFAULT '',
                publish_mode VARCHAR(32) NOT NULL DEFAULT 'INBOX_DRAFT',
                warmup_stage VARCHAR(32) NOT NULL DEFAULT 'WARMUP',
                warmup_started_at DATETIME NOT NULL,
                daily_post_cap INTEGER NOT NULL DEFAULT 1,
                min_gap_minutes INTEGER NOT NULL DEFAULT 210,
                encrypted_access_token TEXT NOT NULL DEFAULT '',
                encrypted_refresh_token TEXT NOT NULL DEFAULT '',
                token_scope TEXT NOT NULL DEFAULT '',
                token_expires_at DATETIME,
                refresh_expires_at DATETIME,
                creator_info_json TEXT NOT NULL DEFAULT '{}',
                creator_info_synced_at DATETIME,
                paused_until DATETIME,
                pause_reason TEXT NOT NULL DEFAULT '',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            );
            CREATE TABLE rooms (
                id VARCHAR(36) PRIMARY KEY,
                room_code VARCHAR(64) NOT NULL UNIQUE,
                title VARCHAR(200) NOT NULL DEFAULT '',
                district VARCHAR(128) NOT NULL,
                ward VARCHAR(128) NOT NULL DEFAULT '',
                room_type VARCHAR(64) NOT NULL DEFAULT 'studio',
                price_vnd INTEGER NOT NULL,
                area_m2 FLOAT NOT NULL DEFAULT 25.0,
                amenities_json TEXT NOT NULL DEFAULT '[]',
                pros_text TEXT NOT NULL DEFAULT '',
                cons_text TEXT NOT NULL DEFAULT '',
                status VARCHAR(32) NOT NULL DEFAULT 'AVAILABLE',
                last_posted_at DATETIME,
                cooldown_days INTEGER NOT NULL DEFAULT 14,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            );
            CREATE TABLE video_assets (
                id VARCHAR(36) PRIMARY KEY,
                room_id VARCHAR(36) NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                original_filename VARCHAR(255) NOT NULL,
                raw_path TEXT NOT NULL,
                normalized_path TEXT NOT NULL DEFAULT '',
                thumbnail_path TEXT NOT NULL DEFAULT '',
                sha256_hash VARCHAR(64) NOT NULL,
                keyframe_dhashes_json TEXT NOT NULL DEFAULT '[]',
                file_size_bytes INTEGER NOT NULL DEFAULT 0,
                duration_sec FLOAT NOT NULL DEFAULT 0.0,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                fps FLOAT NOT NULL DEFAULT 0.0,
                has_audio BOOLEAN NOT NULL DEFAULT 1,
                avg_motion_score FLOAT NOT NULL DEFAULT 0.0,
                static_pair_ratio FLOAT NOT NULL DEFAULT 0.0,
                ocr_findings_json TEXT NOT NULL DEFAULT '[]',
                qa_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
                qa_report_json TEXT NOT NULL DEFAULT '{}',
                created_at DATETIME NOT NULL
            );
            CREATE TABLE post_jobs (
                id VARCHAR(36) PRIMARY KEY,
                account_id VARCHAR(36) NOT NULL REFERENCES tiktok_accounts(id) ON DELETE CASCADE,
                video_asset_id VARCHAR(36) NOT NULL REFERENCES video_assets(id) ON DELETE CASCADE,
                caption_text TEXT NOT NULL,
                hashtags_json TEXT NOT NULL DEFAULT '[]',
                review_angle VARCHAR(64) NOT NULL DEFAULT 'HONEST_PROS_CONS',
                publish_mode VARCHAR(32) NOT NULL DEFAULT 'INBOX_DRAFT',
                privacy_level VARCHAR(64) NOT NULL DEFAULT '',
                disable_comment BOOLEAN NOT NULL DEFAULT 0,
                disable_duet BOOLEAN NOT NULL DEFAULT 0,
                disable_stitch BOOLEAN NOT NULL DEFAULT 0,
                is_commercial_content BOOLEAN NOT NULL DEFAULT 0,
                brand_organic_toggle BOOLEAN NOT NULL DEFAULT 0,
                brand_content_toggle BOOLEAN NOT NULL DEFAULT 0,
                music_consent_accepted BOOLEAN NOT NULL DEFAULT 0,
                scheduled_at DATETIME NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'QUEUED',
                tiktok_publish_id VARCHAR(128) NOT NULL DEFAULT '',
                error_code VARCHAR(128) NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '',
                uploaded_at DATETIME,
                published_at DATETIME,
                views_24h INTEGER,
                fyp_warning_flagged BOOLEAN NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            );
            """
        )
        now_str = "2026-12-01 10:00:00"
        conn.execute(
            "INSERT INTO tiktok_accounts (id, open_id, nickname, warmup_started_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("acc-leg-1", "sandbox_legacy1", "Kênh Legacy", now_str, now_str, now_str),
        )
        conn.execute(
            "INSERT INTO rooms (id, room_code, district, price_vnd, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("room-leg-1", "LEG-01", "Quận 7", 4200000, now_str, now_str),
        )
        conn.execute(
            "INSERT INTO video_assets (id, room_id, original_filename, raw_path, sha256_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("vid-leg-1", "room-leg-1", "legacy.mp4", "/data/raw/legacy.mp4", "sha_leg", now_str),
        )
        conn.execute(
            """
            INSERT INTO post_jobs (
                id, account_id, video_asset_id, caption_text, publish_mode,
                scheduled_at, status, tiktok_publish_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "job-leg-1",
                "acc-leg-1",
                "vid-leg-1",
                "Legacy inbox draft caption",
                "INBOX_DRAFT",
                now_str,
                "INBOX_READY",
                "pub_legacy_123",
                now_str,
                now_str,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    db = DatabaseManager(legacy_db)
    db.create_all()
    # Second call must be completely idempotent
    db.create_all()

    conn2 = sqlite3.connect(legacy_db)
    try:
        cols = {row[1] for row in conn2.execute("PRAGMA table_info(post_jobs)").fetchall()}
        indexes = {row[1] for row in conn2.execute("PRAGMA index_list(post_jobs)").fetchall()}
    finally:
        conn2.close()

    for expected_col in (
        "handoff_prepared_at",
        "recommended_web_scheduled_at",
        "web_scheduled_at",
        "handoff_notes",
    ):
        assert expected_col in cols
    assert "ix_post_jobs_publish_mode" in indexes

    with db.session_factory() as session:
        migrated_job = session.get(PostJob, "job-leg-1")
        assert migrated_job is not None
        assert migrated_job.publish_mode == PublishMode.INBOX_DRAFT.value
        assert migrated_job.status == JobStatus.INBOX_READY.value
        assert migrated_job.caption_text == "Legacy inbox draft caption"
        assert migrated_job.tiktok_publish_id == "pub_legacy_123"
        assert migrated_job.handoff_notes == ""
        assert migrated_job.handoff_prepared_at is None
        assert migrated_job.recommended_web_scheduled_at is None
        assert migrated_job.web_scheduled_at is None

    db.engine.dispose()


# ---------------------------------------------------------------------------
# 2. Local Web Channel Creation & System Status
# ---------------------------------------------------------------------------


def test_system_status_and_local_web_channel_creation(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        st = client.get("/api/system/status")
        assert st.status_code == 200
        status_data = st.json()
        assert status_data["web_studio_upload_url"] == "https://www.tiktok.com/tiktokstudio/upload"
        assert status_data["web_studio_min_schedule_minutes"] == 15
        assert status_data["web_studio_max_schedule_days"] == 10
        assert status_data["os_reveal_supported"] is False  # disable_os_shell_open=True

        create_res = client.post(
            "/api/auth/demo-account",
            json={
                "nickname": "Kênh Web Studio 0đ",
                "district_focus": "Quận 7",
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "warmup_stage": "ESTABLISHED",
            },
        )
        assert create_res.status_code == 200
        created = create_res.json()
        assert created["open_id"].startswith("webstudio_")
        assert created["publish_mode"] == "WEB_STUDIO_HANDOFF"
        assert created["is_local_web"] is True
        assert created["is_sandbox"] is False

        accounts = client.get("/api/accounts").json()
        web_acc = next(a for a in accounts if a["id"] == created["id"])
        assert web_acc["token_scope"] == "web.studio.handoff"
        assert web_acc["is_local_web"] is True
        assert web_acc["is_sandbox"] is False
        assert web_acc["daily_post_cap"] == 2

        ci_res = client.get(f"/api/accounts/{created['id']}/creator-info")
        assert ci_res.status_code == 200
        ci_data = ci_res.json()
        assert ci_data["source"] == "local_web_preview"
        assert "PUBLIC_TO_EVERYONE" in ci_data["privacy_level_options"]


# ---------------------------------------------------------------------------
# 3. Mode-Aware Slot Planning & Anti-Spam Accounting
# ---------------------------------------------------------------------------


def test_mode_aware_slot_planning_duplicate_guard_and_daily_cap(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        # Account defaults to INBOX_DRAFT, has 5 pending INBOX_READY drafts in last 24h
        acc = client.post(
            "/api/auth/demo-account",
            json={
                "nickname": "Mixed Mode Channel",
                "publish_mode": "INBOX_DRAFT",
                "warmup_stage": "ESTABLISHED",
            },
        ).json()
        _, vid1_id, _ = _seed_room_and_video(app, room_code="SL-01", sha_suffix="s1")
        _, vid2_id, _ = _seed_room_and_video(app, room_code="SL-02", sha_suffix="s2")
        _, vid3_id, _ = _seed_room_and_video(app, room_code="SL-03", sha_suffix="s3")

        now_utc = datetime.now(timezone.utc)
        with container.db.session_factory() as session:
            for idx in range(5):
                session.add(
                    PostJob(
                        account_id=acc["id"],
                        video_asset_id=vid1_id,
                        caption_text=f"Old draft {idx}",
                        publish_mode=PublishMode.INBOX_DRAFT.value,
                        scheduled_at=now_utc - timedelta(hours=20 - idx),
                        uploaded_at=now_utc - timedelta(hours=19 - idx),
                        status=JobStatus.INBOX_READY.value,
                    )
                )
            session.commit()

        # INBOX_DRAFT must defer >= 24h with warning
        inbox_plan = client.post(
            "/api/jobs/plan-slot",
            json={"account_id": acc["id"], "publish_mode": "INBOX_DRAFT"},
        ).json()
        assert datetime.fromisoformat(inbox_plan["scheduled_at_utc"]) >= now_utc + timedelta(hours=23, minutes=50)
        assert len(inbox_plan["warnings"]) >= 1

        # WEB_STUDIO_HANDOFF on the same account must NOT defer 24h due to inbox drafts
        web_plan = client.post(
            "/api/jobs/plan-slot",
            json={"account_id": acc["id"], "publish_mode": "WEB_STUDIO_HANDOFF"},
        ).json()
        web_dt = datetime.fromisoformat(web_plan["scheduled_at_utc"])
        assert web_dt < now_utc + timedelta(hours=24)

        # Unit check on planner: 20m lead buffer & >10d warning when first 10 days are saturated
        base = datetime(2026, 6, 1, 11, 20, tzinfo=ICT).astimezone(timezone.utc)
        slot_lead = plan_next_slot(
            account_id="acc-w",
            warmup_stage=WarmupStage.ESTABLISHED.value,
            daily_post_cap=2,
            min_gap_minutes=210,
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            existing_jobs=[],
            earliest_utc=base,
            rng=random.Random(10),  # type: ignore[arg-type]
        )
        assert slot_lead.scheduled_at_utc >= base + timedelta(minutes=20)

        saturated_jobs = [
            ScheduledSlotInfo(
                account_id="acc-w",
                scheduled_at=(base + timedelta(days=d)).replace(hour=5, minute=0),
                status=JobStatus.SCHEDULED_ON_WEB.value,
                web_scheduled_at=(base + timedelta(days=d)).replace(hour=5, minute=0),
            )
            for d in range(11)
        ]
        slot_over_10d = plan_next_slot(
            account_id="acc-w",
            warmup_stage=WarmupStage.ESTABLISHED.value,
            daily_post_cap=1,
            min_gap_minutes=210,
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            existing_jobs=saturated_jobs,
            earliest_utc=base,
            rng=random.Random(11),  # type: ignore[arg-type]
        )
        assert slot_over_10d.scheduled_at_utc > base + timedelta(days=10)
        assert any("+10 ngày" in w for w in slot_over_10d.warnings)

        # Duplicate active video guard for READY_FOR_WEB_STUDIO and SCHEDULED_ON_WEB
        with container.db.session_factory() as session:
            session.add(
                PostJob(
                    account_id=acc["id"],
                    video_asset_id=vid2_id,
                    caption_text="Ready video",
                    publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                    scheduled_at=now_utc + timedelta(hours=2),
                    recommended_web_scheduled_at=now_utc + timedelta(hours=2),
                    status=JobStatus.READY_FOR_WEB_STUDIO.value,
                )
            )
            session.add(
                PostJob(
                    account_id=acc["id"],
                    video_asset_id=vid3_id,
                    caption_text="Scheduled video",
                    publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                    scheduled_at=now_utc + timedelta(hours=6),
                    web_scheduled_at=now_utc + timedelta(hours=6),
                    status=JobStatus.SCHEDULED_ON_WEB.value,
                )
            )
            session.commit()

        for blocked_vid in (vid2_id, vid3_id):
            dup_res = client.post(
                "/api/jobs",
                json={
                    "account_id": acc["id"],
                    "video_asset_id": blocked_vid,
                    "caption_text": CLEAN_CAPTION,
                    "publish_mode": "WEB_STUDIO_HANDOFF",
                },
            )
            assert dup_res.status_code == 409

        # Daily cap accounting counts READY_FOR_WEB_STUDIO + SCHEDULED_ON_WEB on effective web date
        today_local = now_utc.astimezone(ICT).date()
        # Put 2 web jobs explicitly on a future local day (today + 3 days) and check planner skips that day
        target_day = today_local + timedelta(days=3)
        target_dt1 = datetime(target_day.year, target_day.month, target_day.day, 11, 30, tzinfo=ICT).astimezone(timezone.utc)
        target_dt2 = datetime(target_day.year, target_day.month, target_day.day, 18, 0, tzinfo=ICT).astimezone(timezone.utc)
        web_acc = client.post(
            "/api/auth/demo-account",
            json={
                "nickname": "Cap Counter Acc",
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "warmup_stage": "ESTABLISHED",
            },
        ).json()
        now_local = now_utc.astimezone(ICT)
        # Ensure today's effective web times are strictly on today_local
        today_noon_utc = datetime(today_local.year, today_local.month, today_local.day, 12, 0, tzinfo=ICT).astimezone(timezone.utc)
        if today_local != now_local.date():
            today_noon_utc = now_utc
        with container.db.session_factory() as session:
            session.add(
                PostJob(
                    account_id=web_acc["id"],
                    video_asset_id=vid2_id,
                    caption_text="Today ready",
                    publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                    scheduled_at=today_noon_utc - timedelta(days=1),
                    recommended_web_scheduled_at=today_noon_utc,
                    status=JobStatus.READY_FOR_WEB_STUDIO.value,
                )
            )
            session.add(
                PostJob(
                    account_id=web_acc["id"],
                    video_asset_id=vid3_id,
                    caption_text="Today scheduled",
                    publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                    scheduled_at=today_noon_utc - timedelta(days=1),
                    web_scheduled_at=today_noon_utc,
                    status=JobStatus.SCHEDULED_ON_WEB.value,
                )
            )
            session.commit()

        acc_rows = client.get("/api/accounts").json()
        cap_acc_row = next(a for a in acc_rows if a["id"] == web_acc["id"])
        assert cap_acc_row["today_posts"] == 2

        planned_cap_skip = plan_next_slot(
            account_id=web_acc["id"],
            warmup_stage=WarmupStage.ESTABLISHED.value,
            daily_post_cap=2,
            min_gap_minutes=210,
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            existing_jobs=[
                ScheduledSlotInfo(
                    account_id=web_acc["id"],
                    scheduled_at=target_dt1 - timedelta(days=2),
                    status=JobStatus.READY_FOR_WEB_STUDIO.value,
                    recommended_web_scheduled_at=target_dt1,
                ),
                ScheduledSlotInfo(
                    account_id=web_acc["id"],
                    scheduled_at=target_dt2 - timedelta(days=2),
                    status=JobStatus.SCHEDULED_ON_WEB.value,
                    web_scheduled_at=target_dt2,
                ),
            ],
            earliest_utc=datetime(target_day.year, target_day.month, target_day.day, 8, 0, tzinfo=ICT).astimezone(timezone.utc),
            rng=random.Random(12),  # type: ignore[arg-type]
        )
        assert planned_cap_skip.scheduled_at_utc.astimezone(ICT).date() > target_day


# ---------------------------------------------------------------------------
# 4. Job Creation (prepare_immediately=True/False) & 5-Layer Anti-Spam
# ---------------------------------------------------------------------------


def test_job_creation_prepare_immediately_and_antispam_gates(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Web Creator", "publish_mode": "WEB_STUDIO_HANDOFF", "warmup_stage": "ESTABLISHED"},
        ).json()
        _, vid_ok, _ = _seed_room_and_video(app, room_code="JC-01", sha_suffix="ok")
        _, vid_rented, _ = _seed_room_and_video(
            app, room_code="JC-02", room_status=RoomStatus.RENTED.value, sha_suffix="rent"
        )
        _, vid_qa_block, _ = _seed_room_and_video(
            app, room_code="JC-03", qa_status=QAStatus.BLOCK.value, sha_suffix="qa"
        )

        # Blocked caption -> 422
        assert (
            client.post(
                "/api/jobs",
                json={
                    "account_id": acc["id"],
                    "video_asset_id": vid_ok,
                    "caption_text": "Nhắn Zalo 0901234567 chốt phòng ngay",
                    "publish_mode": "WEB_STUDIO_HANDOFF",
                },
            ).status_code
            == 422
        )
        # Rented room -> 422
        assert (
            client.post(
                "/api/jobs",
                json={
                    "account_id": acc["id"],
                    "video_asset_id": vid_rented,
                    "caption_text": CLEAN_CAPTION,
                    "publish_mode": "WEB_STUDIO_HANDOFF",
                },
            ).status_code
            == 422
        )
        # QA BLOCK -> 422
        assert (
            client.post(
                "/api/jobs",
                json={
                    "account_id": acc["id"],
                    "video_asset_id": vid_qa_block,
                    "caption_text": CLEAN_CAPTION,
                    "publish_mode": "WEB_STUDIO_HANDOFF",
                },
            ).status_code
            == 422
        )

        now_utc = datetime.now(timezone.utc)
        # Explicit scheduled_at > +10d or < +15m with prepare_immediately=True -> 422 with NO orphan active job
        for bad_dt in (now_utc + timedelta(days=10, hours=2), now_utc + timedelta(minutes=5)):
            bad_res = client.post(
                "/api/jobs",
                json={
                    "account_id": acc["id"],
                    "video_asset_id": vid_ok,
                    "caption_text": CLEAN_CAPTION,
                    "publish_mode": "WEB_STUDIO_HANDOFF",
                    "scheduled_at": bad_dt.isoformat(),
                    "prepare_immediately": True,
                },
            )
            assert bad_res.status_code == 422

        with container.db.session_factory() as session:
            assert list(session.scalars(select(PostJob).where(PostJob.video_asset_id == vid_ok)).all()) == []

        # prepare_immediately=True skips DIRECT_POST privacy/music consent and becomes READY_FOR_WEB_STUDIO
        good_dt = now_utc + timedelta(hours=3)
        ok_res = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_ok,
                "caption_text": CLEAN_CAPTION,
                "hashtags": ["#reviewphongtro", "#quan7"],
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "privacy_level": "",
                "music_consent_accepted": False,
                "scheduled_at": good_dt.isoformat(),
                "prepare_immediately": True,
            },
        )
        assert ok_res.status_code == 200
        job_data = ok_res.json()
        assert job_data["status"] == "READY_FOR_WEB_STUDIO"
        assert job_data["handoff_prepared_at"] is not None
        assert job_data["recommended_web_scheduled_at"] is not None
        assert job_data["account_is_local_web"] is True
        assert job_data["normalized_ready"] is True

        # prepare_immediately=False stays QUEUED
        _, vid_q, _ = _seed_room_and_video(app, room_code="JC-04", sha_suffix="q")
        q_res = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_q,
                "caption_text": _unique_caption(0),
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "prepare_immediately": False,
            },
        )
        assert q_res.status_code == 200
        assert q_res.json()["status"] == "QUEUED"


# ---------------------------------------------------------------------------
# 5. Batch Weekly Prepare (POST /api/jobs/web-handoff/prepare)
# ---------------------------------------------------------------------------


def test_batch_weekly_prepare_handles_horizon_idempotency_rented_missing_and_10d_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Batch Weekly Acc", "publish_mode": "WEB_STUDIO_HANDOFF", "warmup_stage": "ESTABLISHED"},
        ).json()

        _, vid_in_h1, _ = _seed_room_and_video(app, room_code="BW-01", sha_suffix="1")
        _, vid_in_h2, _ = _seed_room_and_video(app, room_code="BW-02", sha_suffix="2")
        _, vid_out_h, _ = _seed_room_and_video(app, room_code="BW-03", sha_suffix="3")
        room_rent_id, vid_rent, _ = _seed_room_and_video(app, room_code="BW-04", sha_suffix="4")
        _, vid_missing, missing_path = _seed_room_and_video(
            app, room_code="BW-05", create_raw=True, create_normalized=False, sha_suffix="5"
        )
        missing_path.unlink()  # Neither raw nor normalized file exists on disk
        _, vid_already, _ = _seed_room_and_video(app, room_code="BW-06", sha_suffix="6")
        _, vid_sat, _ = _seed_room_and_video(app, room_code="BW-07", sha_suffix="7")

        now_utc = datetime.now(timezone.utc)
        with container.db.session_factory() as session:
            j_h1 = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_in_h1,
                caption_text=_unique_caption(1),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc + timedelta(days=1),
                status=JobStatus.QUEUED.value,
            )
            j_h2 = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_in_h2,
                caption_text=_unique_caption(2),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc + timedelta(days=4),
                status=JobStatus.QUEUED.value,
            )
            j_out = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_out_h,
                caption_text=_unique_caption(3),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc + timedelta(days=9),
                status=JobStatus.QUEUED.value,
            )
            j_rent = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_rent,
                caption_text=_unique_caption(4),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc + timedelta(days=2),
                status=JobStatus.QUEUED.value,
            )
            j_miss = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_missing,
                caption_text=_unique_caption(5),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc + timedelta(days=2, hours=1),
                status=JobStatus.QUEUED.value,
            )
            j_ready = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_already,
                caption_text=_unique_caption(6),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc + timedelta(days=3),
                recommended_web_scheduled_at=now_utc + timedelta(days=3),
                status=JobStatus.READY_FOR_WEB_STUDIO.value,
            )
            session.add_all([j_h1, j_h2, j_out, j_rent, j_miss, j_ready])
            session.commit()
            ids = (j_h1.id, j_h2.id, j_out.id, j_rent.id, j_miss.id, j_ready.id)

        # Set BW-04 room RENTED directly in DB (simulating concurrent/unpropagated rent before batch prepare)
        with container.db.session_factory() as session:
            r_rent = session.get(Room, room_rent_id)
            assert r_rent is not None
            r_rent.status = RoomStatus.RENTED.value
            session.commit()

        batch_res = client.post(
            "/api/jobs/web-handoff/prepare",
            json={"account_id": acc["id"], "horizon_days": 7},
        )
        assert batch_res.status_code == 200
        b = batch_res.json()
        assert b["prepared_count"] == 2
        assert set(b["prepared_job_ids"]) == {ids[0], ids[1]}
        assert b["cancelled_count"] == 1
        assert b["skipped_count"] == 1
        assert b["skipped"] == [{"job_id": ids[4], "reason": "video_file_missing"}]

        # Explicit job_ids checks idempotency (already_prepared) and missing IDs without 500
        idem_res = client.post(
            "/api/jobs/web-handoff/prepare",
            json={"job_ids": [ids[0], ids[5], "nonexistent-id"]},
        )
        assert idem_res.status_code == 200
        idem = idem_res.json()
        assert idem["prepared_count"] == 0
        assert {"job_id": ids[0], "reason": "already_prepared"} in idem["skipped"]
        assert {"job_id": ids[5], "reason": "already_prepared"} in idem["skipped"]
        assert {"job_id": "nonexistent-id", "reason": "job_not_found"} in idem["skipped"]

        # Out-of-horizon job (day +9) is still QUEUED
        with container.db.session_factory() as session:
            assert session.get(PostJob, ids[2]).status == JobStatus.QUEUED.value  # type: ignore[union-attr]
            assert session.get(PostJob, ids[3]).status == JobStatus.CANCELLED.value  # type: ignore[union-attr]

            # Add past-due job when planner reports 10d saturated -> cleanly skipped with no_slot_in_10d_window
            j_sat = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_sat,
                caption_text=_unique_caption(7),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=now_utc - timedelta(minutes=10),
                status=JobStatus.QUEUED.value,
            )
            session.add(j_sat)
            session.commit()
            sat_id = j_sat.id

        def _raise_full(*_args, **_kwargs):
            raise RuntimeError("Không tìm được khung giờ trống hợp lệ trong 10 ngày tới")

        monkeypatch.setattr("app.services.web_handoff.plan_next_slot", _raise_full)
        sat_res = client.post("/api/jobs/web-handoff/prepare", json={"job_ids": [sat_id]})
        assert sat_res.status_code == 200
        assert sat_res.json()["skipped"] == [{"job_id": sat_id, "reason": "no_slot_in_10d_window"}]


# ---------------------------------------------------------------------------
# 6. Bundle, Path Confinement & OS Reveal Safety
# ---------------------------------------------------------------------------


def test_web_handoff_bundle_path_confinement_and_reveal_file_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Bundle Channel", "publish_mode": "WEB_STUDIO_HANDOFF"},
        ).json()
        _, vid_id, norm_path = _seed_room_and_video(app, room_code="BN-01", sha_suffix="bn")

        sched_utc = datetime.now(timezone.utc) + timedelta(hours=5)
        job_res = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_id,
                "caption_text": f"{CLEAN_CAPTION} #ReviewPhongTro",
                "hashtags": ["#reviewphongtro", "#PhongTroQuan7", "ThuePhong"],
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "scheduled_at": sched_utc.isoformat(),
                "prepare_immediately": True,
            },
        )
        assert job_res.status_code == 200
        job_id = job_res.json()["id"]

        bundle_res = client.get(f"/api/jobs/{job_id}/web-handoff-bundle")
        assert bundle_res.status_code == 200
        bundle = bundle_res.json()
        # Case-insensitive hashtag dedup: #ReviewPhongTro already in caption, not duplicated
        assert bundle["full_caption"].lower().count("#reviewphongtro") == 1
        assert "#PhongTroQuan7" in bundle["full_caption"]
        assert "#ThuePhong" in bundle["full_caption"]
        assert bundle["recommended_web_scheduled_at_utc"].endswith("+00:00")
        assert bundle["recommended_web_scheduled_at_local"].endswith("+07:00")
        assert bundle["window_valid"] is True
        assert bundle["studio_upload_url"] == "https://www.tiktok.com/tiktokstudio/upload"
        assert bundle["recommended_privacy"] == "PUBLIC_TO_EVERYONE"
        assert len(bundle["checklist"]) == 4

        # Safe reveal under TESTING / disable_os_shell_open=True never spawns Explorer
        rev_ok = client.post(f"/api/jobs/{job_id}/reveal-file")
        assert rev_ok.status_code == 200
        rev_data = rev_ok.json()
        assert rev_data["ok"] is True
        assert rev_data["opened"] is False
        assert rev_data["simulated_in_test"] is True
        assert rev_data["filename"] == norm_path.name

        # Missing file on disk -> 404
        norm_path.unlink()
        raw_p = container.settings.raw_videos_dir / "raw_BN-01_bn.mp4"
        raw_p.unlink()
        assert client.post(f"/api/jobs/{job_id}/reveal-file").status_code == 404

        # Path traversal outside data_dir -> 400
        outside_file = tmp_path / "outside_secret.mp4"
        outside_file.write_bytes(b"outside")
        with container.db.session_factory() as session:
            v = session.get(VideoAsset, vid_id)
            assert v is not None
            v.normalized_path = str(outside_file)
            v.raw_path = str(outside_file)
            session.commit()
        assert client.post(f"/api/jobs/{job_id}/reveal-file").status_code == 400
        assert client.get(f"/api/jobs/{job_id}/web-handoff-bundle").status_code == 400

    # Unit-test reveal_file_in_os command construction & OSError handling with mocked Popen
    spaced_file = tmp_path / "folder with spaces" / "clip test 01.mp4"
    spaced_file.parent.mkdir(parents=True, exist_ok=True)
    spaced_file.write_bytes(b"mp4")

    popen_calls: list[tuple[object, dict]] = []

    def _fake_popen(cmd, **kwargs):
        popen_calls.append((cmd, kwargs))
        return object()

    monkeypatch.setenv("TESTING", "0")
    monkeypatch.setattr("app.services.web_handoff.sys.platform", "win32")
    monkeypatch.setattr("app.services.web_handoff.subprocess.Popen", _fake_popen)

    res_win = reveal_file_in_os(spaced_file, allow_os_open=True)
    assert res_win["ok"] is True
    assert res_win["opened"] is True
    assert popen_calls[-1][0] == f'explorer.exe /select,"{spaced_file}"'
    assert popen_calls[-1][1]["shell"] is False
    assert popen_calls[-1][1]["close_fds"] is True

    # Unsafe quote in path is rejected before calling Popen
    unsafe_res = reveal_file_in_os(Path('C:/bad"path/clip.mp4'), allow_os_open=True)
    assert unsafe_res["ok"] is True
    assert unsafe_res["opened"] is False
    assert "error" in unsafe_res
    assert len(popen_calls) == 1

    # OSError from Popen handled gracefully without raising
    def _failing_popen(*_args, **_kwargs):
        raise FileNotFoundError("explorer.exe not found")

    monkeypatch.setattr("app.services.web_handoff.subprocess.Popen", _failing_popen)
    err_res = reveal_file_in_os(spaced_file, allow_os_open=True)
    assert err_res["ok"] is True
    assert err_res["opened"] is False
    assert err_res["simulated_in_test"] is False
    assert "explorer.exe not found" in err_res["error"]


# ---------------------------------------------------------------------------
# 7. Confirmation, ICT Naive Localization, Anti-Bounce & Cooldown Recompute
# ---------------------------------------------------------------------------


def test_confirm_web_handoff_ict_localization_antibounce_and_cooldown_recompute(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Confirm Acc", "publish_mode": "WEB_STUDIO_HANDOFF", "warmup_stage": "ESTABLISHED"},
        ).json()
        room_id, vid1_id, _ = _seed_room_and_video(app, room_code="CF-01", sha_suffix="c1")
        _, vid2_id, _ = _seed_room_and_video(app, room_code="CF-02", sha_suffix="c2")

        # Seed an older PUBLISHED job on room CF-01 so cooldown recompute can fall back to it
        prior_pub_dt = datetime.now(timezone.utc) - timedelta(days=5)
        with container.db.session_factory() as session:
            session.add(
                PostJob(
                    account_id=acc["id"],
                    video_asset_id=vid1_id,
                    caption_text="Prior published",
                    publish_mode=PublishMode.INBOX_DRAFT.value,
                    scheduled_at=prior_pub_dt,
                    published_at=prior_pub_dt,
                    status=JobStatus.PUBLISHED.value,
                )
            )
            session.commit()

        # Prepare job 2 on the same room (using vid2 bound to same room_id via DB)
        with container.db.session_factory() as session:
            v2 = session.get(VideoAsset, vid2_id)
            assert v2 is not None
            v2.room_id = room_id
            session.commit()

        j_res = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid2_id,
                "caption_text": CLEAN_CAPTION,
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
                "prepare_immediately": True,
            },
        ).json()
        job_id = j_res["id"]

        # Out-of-window (>10d) -> 422
        too_far = datetime.now(timezone.utc) + timedelta(days=11)
        assert (
            client.post(
                f"/api/jobs/{job_id}/confirm-web-handoff",
                json={"outcome": "SCHEDULED_ON_WEB", "web_scheduled_at": too_far.isoformat()},
            ).status_code
            == 422
        )

        # Explicit +07:00 ISO timestamp
        target_ict_aware = (datetime.now(ICT) + timedelta(days=2)).replace(hour=19, minute=30, second=0, microsecond=0)
        conf_aware = client.post(
            f"/api/jobs/{job_id}/confirm-web-handoff",
            json={"outcome": "SCHEDULED_ON_WEB", "web_scheduled_at": target_ict_aware.isoformat(), "note": "Scheduled ICT"},
        )
        assert conf_aware.status_code == 200
        assert conf_aware.json()["status"] == "SCHEDULED_ON_WEB"
        expected_utc = target_ict_aware.astimezone(timezone.utc)
        assert datetime.fromisoformat(conf_aware.json()["web_scheduled_at"]) == expected_utc
        assert datetime.fromisoformat(conf_aware.json()["room_last_posted_at"]) == expected_utc

        # Force job.scheduled_at into the past so RETURN_TO_QUEUE must re-plan future slot (anti-bounce!)
        with container.db.session_factory() as session:
            j = session.get(PostJob, job_id)
            assert j is not None
            j.scheduled_at = datetime.now(timezone.utc) - timedelta(hours=1)
            session.commit()

        ret_res = client.post(
            f"/api/jobs/{job_id}/confirm-web-handoff",
            json={"outcome": "RETURN_TO_QUEUE", "note": "Đưa lại"},
        )
        assert ret_res.status_code == 200
        ret_data = ret_res.json()
        assert ret_data["status"] == "QUEUED"
        assert ret_data["web_scheduled_at"] is None
        assert datetime.fromisoformat(ret_data["scheduled_at"]) > datetime.now(timezone.utc) + timedelta(minutes=15)
        # room.last_posted_at recomputed back to prior_pub_dt!
        assert abs((datetime.fromisoformat(ret_data["room_last_posted_at"]) - prior_pub_dt).total_seconds()) < 2

        with container.db.session_factory() as session:
            j_after = session.get(PostJob, job_id)
            assert j_after is not None
            assert j_after.handoff_prepared_at is None
            assert j_after.recommended_web_scheduled_at is None
            assert j_after.web_scheduled_at is None

        # Re-prepare and confirm using NAIVE ICT datetime string (no tz offset -> localized as +07:00)
        assert client.post(f"/api/jobs/{job_id}/run-now").status_code == 200
        naive_ict = (datetime.now(ICT) + timedelta(days=1)).replace(hour=18, minute=15, second=0, microsecond=0, tzinfo=None)
        conf_naive = client.post(
            f"/api/jobs/{job_id}/confirm-web-handoff",
            json={"outcome": "SCHEDULED_ON_WEB", "web_scheduled_at": naive_ict.isoformat()},
        )
        assert conf_naive.status_code == 200
        expected_naive_utc = naive_ict.replace(tzinfo=ICT).astimezone(timezone.utc)
        assert datetime.fromisoformat(conf_naive.json()["web_scheduled_at"]) == expected_naive_utc

        # PATCH room to RENTED while SCHEDULED_ON_WEB exists -> warns scheduled_on_web_warning_count=1
        # Also seed a READY_FOR_WEB_STUDIO job on another video of same room to verify auto-cancel
        _, vid3_id, _ = _seed_room_and_video(app, room_code="CF-03", sha_suffix="c3")
        with container.db.session_factory() as session:
            v3 = session.get(VideoAsset, vid3_id)
            assert v3 is not None
            v3.room_id = room_id
            session.add(
                PostJob(
                    account_id=acc["id"],
                    video_asset_id=vid3_id,
                    caption_text=CLEAN_CAPTION + " ready",
                    publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                    scheduled_at=datetime.now(timezone.utc) + timedelta(hours=4),
                    recommended_web_scheduled_at=datetime.now(timezone.utc) + timedelta(hours=4),
                    status=JobStatus.READY_FOR_WEB_STUDIO.value,
                )
            )
            session.commit()

        rent_res = client.patch(f"/api/rooms/{room_id}", json={"status": "RENTED"})
        assert rent_res.status_code == 200
        assert rent_res.json()["cancelled_jobs"] == 1
        assert rent_res.json()["scheduled_on_web_warning_count"] == 1

        # Cancel from SCHEDULED_ON_WEB recomputes room.last_posted_at back to prior_pub_dt
        cancel_res = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 200
        with container.db.session_factory() as session:
            room_obj = session.get(Room, room_id)
            assert room_obj is not None and room_obj.last_posted_at is not None
            recomputed = room_obj.last_posted_at.replace(tzinfo=timezone.utc)
            assert abs((recomputed - prior_pub_dt).total_seconds()) < 2


# ---------------------------------------------------------------------------
# 8. Worker Execution & Circuit Breaker Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_worker_web_handoff_precedence_no_tiktok_api_and_circuit_breaker_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, tiktok_client_key="ck", tiktok_client_secret="cs")
    container = app.state.container
    _, vid_sb, _ = _seed_room_and_video(app, room_code="WK-01", sha_suffix="w1")
    _, vid_oauth, _ = _seed_room_and_video(app, room_code="WK-02", sha_suffix="w2")
    _, vid_fail, missing_file = _seed_room_and_video(
        app, room_code="WK-03", create_raw=True, create_normalized=False, sha_suffix="w3"
    )
    missing_file.unlink()

    with container.db.session_factory() as session:
        # Even sandbox_ and OAuth accounts running WEB_STUDIO_HANDOFF must skip TikTok API / token_manager
        sb_acc = TikTokAccount(
            open_id="sandbox_web_1",
            nickname="Sandbox Switched Web",
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
        )
        oauth_acc = TikTokAccount(
            open_id="oauth_web_2",
            nickname="OAuth Switched Web",
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
            consecutive_failures=1,  # 1 away from circuit breaker threshold=2!
        )
        session.add_all([sb_acc, oauth_acc])
        session.flush()

        due_time = datetime.now(timezone.utc) + timedelta(minutes=30)
        j_sb = PostJob(
            account_id=sb_acc.id,
            video_asset_id=vid_sb,
            caption_text=_unique_caption(1),
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            scheduled_at=due_time,
            status=JobStatus.QUEUED.value,
        )
        j_oauth = PostJob(
            account_id=oauth_acc.id,
            video_asset_id=vid_oauth,
            caption_text=_unique_caption(2),
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            scheduled_at=due_time + timedelta(hours=5),
            status=JobStatus.QUEUED.value,
        )
        j_fail = PostJob(
            account_id=oauth_acc.id,
            video_asset_id=vid_fail,
            caption_text=_unique_caption(3),
            publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
            scheduled_at=due_time + timedelta(hours=10),
            status=JobStatus.QUEUED.value,
        )
        session.add_all([j_sb, j_oauth, j_fail])
        session.commit()
        ids = (j_sb.id, j_oauth.id, j_fail.id, oauth_acc.id)

    async def _forbid_token_manager(*_args, **_kwargs):
        raise AssertionError("token_manager MUST NOT be called for WEB_STUDIO_HANDOFF")

    monkeypatch.setattr(container.token_manager, "get_valid_access_token", _forbid_token_manager)

    with respx.mock(assert_all_called=False) as mock_router:
        tg_route = mock_router.post("https://api.telegram.org/botweb_tok/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        async with httpx.AsyncClient() as http_client:
            worker = SchedulerWorker(
                settings=container.settings,
                session_factory=container.db.session_factory,
                token_manager=container.token_manager,
                tiktok_client=TikTokContentPostingClient(http_client=http_client),
                notifier=Notifier(telegram_bot_token="web_tok", telegram_chat_id="chat_1", http_client=http_client),
            )
            res_sb = await worker.execute_job(ids[0])
            res_oauth = await worker.execute_job(ids[1])
            res_fail = await worker.execute_job(ids[2])

    assert res_sb == JobStatus.READY_FOR_WEB_STUDIO.value
    assert res_oauth == JobStatus.READY_FOR_WEB_STUDIO.value
    assert res_fail == JobStatus.FAILED.value
    assert tg_route.call_count == 2  # Notified for the 2 READY_FOR_WEB_STUDIO jobs, NOT circuit breaker

    with container.db.session_factory() as session:
        acc_after = session.get(TikTokAccount, ids[3])
        assert acc_after is not None
        assert acc_after.warmup_stage == WarmupStage.ESTABLISHED.value
        assert acc_after.consecutive_failures == 1  # Never incremented by local web handoff failure!
        failed_job = session.get(PostJob, ids[2])
        assert failed_job is not None and failed_job.error_code == "video_file_missing"


# ---------------------------------------------------------------------------
# 9. Backward Compatibility Sanity (INBOX_DRAFT & DIRECT_POST)
# ---------------------------------------------------------------------------


def test_backward_compatibility_inbox_draft_and_direct_post_alongside_web_handoff(tmp_path: Path) -> None:
    app = _make_app(tmp_path, tiktok_direct_post_audited=True)
    with TestClient(app) as client:
        web_acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Web Channel", "publish_mode": "WEB_STUDIO_HANDOFF"},
        ).json()
        sb_acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Sandbox API Channel", "publish_mode": "INBOX_DRAFT"},
        ).json()

        _, vid_web, _ = _seed_room_and_video(app, room_code="BC-01", sha_suffix="b1")
        _, vid_in, _ = _seed_room_and_video(app, room_code="BC-02", sha_suffix="b2")
        _, vid_dp, _ = _seed_room_and_video(app, room_code="BC-03", sha_suffix="b3")

        # 1. WEB_STUDIO_HANDOFF
        r_web = client.post(
            "/api/jobs",
            json={
                "account_id": web_acc["id"],
                "video_asset_id": vid_web,
                "caption_text": CLEAN_CAPTION + " web",
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "prepare_immediately": True,
            },
        )
        assert r_web.status_code == 200
        assert r_web.json()["status"] == "READY_FOR_WEB_STUDIO"

        # 2. INBOX_DRAFT -> run-now -> INBOX_READY -> confirm-published -> PUBLISHED
        r_in = client.post(
            "/api/jobs",
            json={
                "account_id": sb_acc["id"],
                "video_asset_id": vid_in,
                "caption_text": _unique_caption(1),
                "publish_mode": "INBOX_DRAFT",
            },
        )
        assert r_in.status_code == 200
        in_id = r_in.json()["id"]
        assert client.post(f"/api/jobs/{in_id}/run-now").json()["status"] == "INBOX_READY"
        assert client.post(f"/api/jobs/{in_id}/confirm-published").json()["status"] == "PUBLISHED"

        # 3. DIRECT_POST still enforces privacy_level & music_consent_accepted, and succeeds when provided
        assert (
            client.post(
                "/api/jobs",
                json={
                    "account_id": sb_acc["id"],
                    "video_asset_id": vid_dp,
                    "caption_text": _unique_caption(2),
                    "publish_mode": "DIRECT_POST",
                },
            ).status_code
            == 422
        )
        r_dp = client.post(
            "/api/jobs",
            json={
                "account_id": sb_acc["id"],
                "video_asset_id": vid_dp,
                "caption_text": _unique_caption(2),
                "publish_mode": "DIRECT_POST",
                "privacy_level": "PUBLIC_TO_EVERYONE",
                "music_consent_accepted": True,
            },
        )
        assert r_dp.status_code == 200
        dp_id = r_dp.json()["id"]
        assert client.post(f"/api/jobs/{dp_id}/run-now").json()["status"] == "PUBLISHED"


# ---------------------------------------------------------------------------
# 10. Gate 2 Challenger Regression Tests (Concurrency, Null-Byte Path, Poll)
# ---------------------------------------------------------------------------


def test_null_byte_path_rejected_and_return_to_queue_not_polled(tmp_path: Path) -> None:
    """Verify null-byte path injection returns HTTP 400 and RETURN_TO_QUEUE prevents immediate worker poll."""
    import asyncio

    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Edge Probe Acc", "publish_mode": "WEB_STUDIO_HANDOFF", "warmup_stage": "ESTABLISHED"},
        ).json()
        _, vid_null, _ = _seed_room_and_video(app, room_code="NB-01", create_normalized=False, sha_suffix="nb")
        _, vid_rq, _ = _seed_room_and_video(app, room_code="RQ-01", sha_suffix="rq")

        with container.db.session_factory() as session:
            v_null = session.get(VideoAsset, vid_null)
            assert v_null is not None
            v_null.raw_path = str(container.settings.raw_videos_dir / "bad\x00clip.mp4")
            j_null = PostJob(
                account_id=acc["id"],
                video_asset_id=vid_null,
                caption_text=_unique_caption(0),
                publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
                status=JobStatus.READY_FOR_WEB_STUDIO.value,
            )
            session.add(j_null)
            session.commit()
            null_job_id = j_null.id

        assert client.post(f"/api/jobs/{null_job_id}/reveal-file").status_code == 400
        assert client.get(f"/api/jobs/{null_job_id}/web-handoff-bundle").status_code == 400

        # RETURN_TO_QUEUE on a job whose scheduled_at slipped into the past must re-plan forward
        # so SchedulerWorker.poll_due_jobs() does not immediately re-prepare it.
        j_rq = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_rq,
                "caption_text": _unique_caption(1),
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "prepare_immediately": True,
            },
        ).json()
        rq_id = j_rq["id"]
        with container.db.session_factory() as session:
            j_db = session.get(PostJob, rq_id)
            assert j_db is not None
            j_db.scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=2)
            session.commit()

        ret_res = client.post(f"/api/jobs/{rq_id}/confirm-web-handoff", json={"outcome": "RETURN_TO_QUEUE"})
        assert ret_res.status_code == 200
        assert ret_res.json()["status"] == "QUEUED"
        assert asyncio.run(container.worker.poll_due_jobs()) == 0
        with container.db.session_factory() as session:
            assert session.get(PostJob, rq_id).status == JobStatus.QUEUED.value  # type: ignore[union-attr]


def test_concurrent_confirm_web_handoff_is_serialized_no_double_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Regression test: two concurrent confirm-web-handoff(SCHEDULED_ON_WEB) calls on the same
    READY_FOR_WEB_STUDIO job must serialize (e.g. BEGIN IMMEDIATE) so only one succeeds (200)
    and the second returns 409 Conflict with a single WEB_SCHEDULED_CONFIRMED event.
    """
    import app.api.routes_jobs as routes_jobs_mod

    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={"nickname": "Double Confirm Acc", "publish_mode": "WEB_STUDIO_HANDOFF"},
        ).json()
        _, vid_id, _ = _seed_room_and_video(app, room_code="DC-01", sha_suffix="dc1")
        job_id = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_id,
                "caption_text": _unique_caption(0),
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "prepare_immediately": True,
            },
        ).json()["id"]

        orig_recompute = routes_jobs_mod.recompute_room_last_posted_at
        barrier = threading.Barrier(2, timeout=0.3)

        def _sync_recompute(session, room):
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
            return orig_recompute(session, room)

        monkeypatch.setattr(routes_jobs_mod, "recompute_room_last_posted_at", _sync_recompute)

        def _confirm():
            return client.post(
                f"/api/jobs/{job_id}/confirm-web-handoff",
                json={"outcome": "SCHEDULED_ON_WEB"},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(list(pool.map(lambda _: _confirm(), range(2))))

        assert statuses == [200, 409], f"Expected [200, 409] under concurrent confirm, got {statuses}"
        with container.db.session_factory() as session:
            events = list(
                session.scalars(
                    select(PublishEvent)
                    .where(PublishEvent.job_id == job_id)
                    .where(PublishEvent.stage == "WEB_SCHEDULED_CONFIRMED")
                ).all()
            )
            assert len(events) == 1


def test_concurrent_prepare_same_warmup_account_respects_daily_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Regression test: two concurrent POST /api/jobs/web-handoff/prepare requests on different videos
    of the same WARMUP account (daily_post_cap=1) must not race in _phase_c_commit and schedule
    both jobs onto the same ICT calendar day.
    """
    import app.services.web_handoff as wh_mod

    app = _make_app(tmp_path)
    container = app.state.container
    with TestClient(app) as client:
        acc = client.post(
            "/api/auth/demo-account",
            json={
                "nickname": "Concurrent Warmup Acc",
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "warmup_stage": "WARMUP",
            },
        ).json()
        _, vid1, _ = _seed_room_and_video(app, room_code="CW-01", sha_suffix="cw1")
        _, vid2, _ = _seed_room_and_video(app, room_code="CW-02", sha_suffix="cw2")

        past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        j1 = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid1,
                "caption_text": _unique_caption(1),
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "scheduled_at": past,
            },
        ).json()["id"]
        j2 = client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid2,
                "caption_text": _unique_caption(2),
                "publish_mode": "WEB_STUDIO_HANDOFF",
                "scheduled_at": past,
            },
        ).json()["id"]

        orig_plan = wh_mod.plan_next_slot
        barrier = threading.Barrier(2, timeout=0.3)

        def _sync_plan(*args, **kwargs):
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
            return orig_plan(*args, **kwargs)

        monkeypatch.setattr(wh_mod, "plan_next_slot", _sync_plan)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(lambda: client.post("/api/jobs/web-handoff/prepare", json={"job_ids": [j1]}))
            f2 = pool.submit(lambda: client.post("/api/jobs/web-handoff/prepare", json={"job_ids": [j2]}))
            r1, r2 = f1.result(), f2.result()

        assert r1.status_code == 200 and r2.status_code == 200
        with container.db.session_factory() as session:
            pj1 = session.get(PostJob, j1)
            pj2 = session.get(PostJob, j2)
            assert pj1 is not None and pj2 is not None
            assert pj1.recommended_web_scheduled_at is not None
            assert pj2.recommended_web_scheduled_at is not None
            d1 = pj1.recommended_web_scheduled_at.replace(tzinfo=timezone.utc).astimezone(ICT).date()
            d2 = pj2.recommended_web_scheduled_at.replace(tzinfo=timezone.utc).astimezone(ICT).date()
            assert d1 != d2, f"WARMUP daily_post_cap=1 violated under concurrent prepare: both scheduled on {d1}"
