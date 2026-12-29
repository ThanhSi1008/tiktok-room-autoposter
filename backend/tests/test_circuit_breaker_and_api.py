"""Integration tests for Circuit Breaker, Worker end-to-end TikTok Inbox upload, and FastAPI compliance gates."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import (
    JobStatus,
    PostJob,
    PublishMode,
    QAStatus,
    Room,
    RoomStatus,
    TikTokAccount,
    VideoAsset,
    WarmupStage,
)
from app.main import create_app
from app.notifications.notifier import Notifier
from app.scheduler.circuit_breaker import (
    evaluate_account_health,
    flag_fyp_warning,
    record_job_failure,
    record_job_success,
)
from app.scheduler.worker import SchedulerWorker
from app.tiktok.client import TikTokContentPostingClient


def _make_test_app(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        tiktok_direct_post_audited=False,
        tiktok_client_key="test_ck",
        tiktok_client_secret="test_cs",
    )
    return create_app(settings=settings, db_path=tmp_path / "test.db", start_scheduler=False)


def test_circuit_breaker_trips_on_spam_error_and_consecutive_failures(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path)
    container = app.state.container

    with container.db.session_factory() as session:
        acc1 = TikTokAccount(open_id="cb_1", nickname="Channel 1", warmup_stage=WarmupStage.ESTABLISHED.value)
        acc2 = TikTokAccount(open_id="cb_2", nickname="Channel 2", warmup_stage=WarmupStage.ESTABLISHED.value)
        session.add_all([acc1, acc2])
        session.commit()

        # Single spam_risk error must trip immediately for 48h
        tripped_spam = record_job_failure(
            session, acc1, "spam_risk_too_many_posts", "Too many posts", failure_threshold=2
        )
        assert tripped_spam is True
        assert acc1.warmup_stage == WarmupStage.PAUSED.value
        assert evaluate_account_health(acc1).allowed is False

        # Generic error #1 does not trip; #2 trips for 24h
        t1 = record_job_failure(session, acc2, "http_502", "Bad gateway", failure_threshold=2)
        assert t1 is False
        assert evaluate_account_health(acc2).allowed is True
        t2 = record_job_failure(session, acc2, "http_502", "Bad gateway again", failure_threshold=2)
        assert t2 is True
        assert acc2.warmup_stage == WarmupStage.PAUSED.value
        assert evaluate_account_health(acc2).allowed is False

        # Auth error trips immediately
        acc3 = TikTokAccount(open_id="cb_3", nickname="Channel 3", warmup_stage=WarmupStage.ESTABLISHED.value)
        session.add(acc3)
        session.flush()
        tripped_auth = record_job_failure(session, acc3, "invalid_grant", "Token revoked", failure_threshold=5)
        assert tripped_auth is True
        assert acc3.warmup_stage == WarmupStage.PAUSED.value

        # record_job_success resets consecutive_failures
        acc2.consecutive_failures = 1
        record_job_success(session, acc2)
        assert acc2.consecutive_failures == 0

        # PAUSED account stays blocked even after paused_until expires until manual Resume
        acc4 = TikTokAccount(
            open_id="cb_4",
            nickname="Channel 4",
            warmup_stage=WarmupStage.PAUSED.value,
            paused_until=datetime.now(timezone.utc) - timedelta(minutes=5),
            pause_reason="Temporary cooldown",
        )
        session.add(acc4)
        session.flush()
        decision_paused = evaluate_account_health(acc4)
        assert decision_paused.allowed is False
        assert "Resume" in decision_paused.reason

        # Non-PAUSED account with expired paused_until is allowed
        acc4.warmup_stage = WarmupStage.ESTABLISHED.value
        assert evaluate_account_health(acc4).allowed is True

        # flag_fyp_warning marks job & optionally pauses account
        room = Room(room_code="CB-R1", district="Quận 1", price_vnd=5_000_000)
        session.add(room)
        session.flush()
        vid = VideoAsset(
            room_id=room.id,
            original_filename="v.mp4",
            raw_path=str(tmp_path / "v.mp4"),
            sha256_hash="cb_h",
            duration_sec=20.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add(vid)
        session.flush()
        job = PostJob(
            account_id=acc4.id,
            video_asset_id=vid.id,
            caption_text="Test",
            scheduled_at=datetime.now(timezone.utc),
            status=JobStatus.PUBLISHED.value,
        )
        session.add(job)
        session.flush()
        flag_fyp_warning(session, acc4, job, reason="0 views after 24h", auto_pause_hours=12)
        assert job.fyp_warning_flagged is True
        assert acc4.warmup_stage == WarmupStage.PAUSED.value
        assert evaluate_account_health(acc4).allowed is False


@pytest.mark.asyncio
async def test_worker_executes_inbox_upload_end_to_end_and_cancels_rented_room(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path)
    container = app.state.container
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"0" * 4096)

    with container.db.session_factory() as session:
        acc = TikTokAccount(
            open_id="real_open_1",
            nickname="Review Trọ Q7",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
            encrypted_access_token=container.cipher.encrypt("valid_tok"),
            encrypted_refresh_token=container.cipher.encrypt("valid_ref"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        room_ok = Room(room_code="Q7-01", district="Quận 7", price_vnd=5_000_000, status=RoomStatus.AVAILABLE.value)
        room_rented = Room(room_code="Q7-02", district="Quận 7", price_vnd=4_500_000, status=RoomStatus.RENTED.value)
        session.add_all([acc, room_ok, room_rented])
        session.flush()

        vid_ok = VideoAsset(
            room_id=room_ok.id,
            original_filename="ok.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="h1",
            duration_sec=25.0,
            qa_status=QAStatus.PASS.value,
        )
        vid_rented = VideoAsset(
            room_id=room_rented.id,
            original_filename="rented.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="h2",
            duration_sec=25.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add_all([vid_ok, vid_rented])
        session.flush()

        job_ok = PostJob(
            account_id=acc.id,
            video_asset_id=vid_ok.id,
            caption_text="Review studio 28m2 Quận 7 #reviewphongtro #phongtroq7 #phongtrostudio",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        job_rented = PostJob(
            account_id=acc.id,
            video_asset_id=vid_rented.id,
            caption_text="Review studio Quận 7 khác #reviewphongtro #phongtroq7 #phongtrostudio",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        session.add_all([job_ok, job_rented])
        session.commit()
        job_ok_id, job_rented_id = job_ok.id, job_rented.id

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "publish_id": "v_inbox_12345",
                        "upload_url": "https://open-upload.tiktokapis.com/upload/abc",
                    },
                    "error": {"code": "ok", "message": ""},
                },
            )
        )
        mock_router.put("https://open-upload.tiktokapis.com/upload/abc").mock(
            return_value=httpx.Response(201)
        )
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {"status": "SEND_TO_USER_INBOX"},
                    "error": {"code": "ok", "message": ""},
                },
            )
        )
        tg_route = mock_router.post("https://api.telegram.org/botfake_bot/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )

        async with httpx.AsyncClient() as http_client:
            worker = SchedulerWorker(
                settings=container.settings,
                session_factory=container.db.session_factory,
                token_manager=container.token_manager,
                tiktok_client=TikTokContentPostingClient(http_client=http_client),
                notifier=Notifier(
                    telegram_bot_token="fake_bot",
                    telegram_chat_id="12345",
                    http_client=http_client,
                ),
            )
            status_ok = await worker.execute_job(job_ok_id)
            status_rented = await worker.execute_job(job_rented_id)

        assert status_ok == JobStatus.INBOX_READY.value
        assert status_rented == JobStatus.CANCELLED.value
        assert tg_route.call_count == 1


def test_api_enforces_direct_post_ux_guidelines_and_auto_cancels_when_rented(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path)
    container = app.state.container
    client = TestClient(app)

    # Create sandbox channel & room
    acc = client.post(
        "/api/auth/demo-account",
        json={"nickname": "Kênh Review Trọ", "district_focus": "Quận 10", "publish_mode": "DIRECT_POST"},
    ).json()
    room = client.post(
        "/api/rooms",
        json={"room_code": "Q10-99", "district": "Quận 10", "price_vnd": 4_200_000, "area_m2": 24},
    ).json()

    # Seed a passing video asset
    with container.db.session_factory() as session:
        vid = VideoAsset(
            room_id=room["id"],
            original_filename="clip.mp4",
            raw_path=str(tmp_path / "clip.mp4"),
            sha256_hash="clean_hash_99",
            duration_sec=30.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add(vid)
        session.commit()
        vid_id = vid.id

    clean_caption = (
        "Đi xem thực tế phòng studio 24m2 Quận 10 tầm 4.2 triệu, cửa sổ thoáng mát. "
        "Bạn cần thêm góc quay nhắn tin TikTok nhé. #reviewphongtro #phongtroq10 #phongtrostudio"
    )

    # 1. Missing privacy_level -> blocked 422
    r1 = client.post(
        "/api/jobs",
        json={
            "account_id": acc["id"],
            "video_asset_id": vid_id,
            "caption_text": clean_caption,
            "publish_mode": "DIRECT_POST",
            "privacy_level": "",
            "music_consent_accepted": True,
        },
    )
    assert r1.status_code == 422

    # 2. PUBLIC_TO_EVERYONE while unaudited -> blocked 422
    r2 = client.post(
        "/api/jobs",
        json={
            "account_id": acc["id"],
            "video_asset_id": vid_id,
            "caption_text": clean_caption,
            "publish_mode": "DIRECT_POST",
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "music_consent_accepted": True,
        },
    )
    assert r2.status_code == 422

    # 3. SELF_ONLY with music consent -> succeeds
    r3 = client.post(
        "/api/jobs",
        json={
            "account_id": acc["id"],
            "video_asset_id": vid_id,
            "caption_text": clean_caption,
            "publish_mode": "DIRECT_POST",
            "privacy_level": "SELF_ONLY",
            "music_consent_accepted": True,
        },
    )
    assert r3.status_code == 200
    created_job = r3.json()
    job_id = created_job["id"]
    # Regression guard: SQLite-persisted UTC timestamps must serialize with explicit +00:00 offset
    assert created_job["scheduled_at"].endswith("+00:00")

    # 4. Marking room RENTED auto-cancels the queued job
    r_patch = client.patch(f"/api/rooms/{room['id']}", json={"status": "RENTED"})
    assert r_patch.status_code == 200
    assert r_patch.json()["cancelled_jobs"] == 1

    jobs_after = client.get("/api/jobs").json()
    found = next(j for j in jobs_after if j["id"] == job_id)
    assert found["status"] == "CANCELLED"
    assert found["scheduled_at"].endswith("+00:00")
