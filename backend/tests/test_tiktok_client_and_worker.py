"""Tests for TikTokContentPostingClient resilience, DirectPost multi-chunk flow, Worker crash recovery, and Notifier."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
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
from app.main import create_app
from app.notifications.notifier import TELEGRAM_MAX_MESSAGE_LENGTH, Notifier
from app.scheduler.worker import SchedulerWorker
from app.tiktok.adapter import PublishRequest, TikTokDirectPostAdapter
from app.tiktok.client import TikTokAPIError, TikTokContentPostingClient


@pytest.mark.asyncio
async def test_client_handles_html_502_and_retries_idempotent_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fast_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr("app.tiktok.client.asyncio.sleep", _fast_sleep)

    with respx.mock(assert_all_called=True) as mock_router:
        # Non-idempotent init endpoint returns HTML 502 proxy error -> raises TikTokAPIError("http_502") without JSONDecodeError
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/").mock(
            return_value=httpx.Response(502, text="<html><body>502 Bad Gateway</body></html>")
        )

        # Idempotent status/fetch suffers transient 502, 503, then PROCESSING_UPLOAD, then PUBLISH_COMPLETE
        status_route = mock_router.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").mock(
            side_effect=[
                httpx.Response(502, text="<html>502</html>"),
                httpx.Response(503, text="Service Unavailable"),
                httpx.Response(200, json={"data": {"status": "PROCESSING_UPLOAD"}, "error": {"code": "ok"}}),
                httpx.Response(
                    200,
                    json={
                        "data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [987654]},
                        "error": {"code": "ok"},
                    },
                ),
            ]
        )

        async with httpx.AsyncClient() as http_client:
            client = TikTokContentPostingClient(http_client=http_client)
            from app.tiktok.chunking import build_chunk_plan

            with pytest.raises(TikTokAPIError) as exc_init:
                await client.init_inbox_video_upload("tok", "acc-1", build_chunk_plan(1024))
            assert exc_init.value.error_code == "http_502"
            assert exc_init.value.status_code == 502

            final = await client.poll_until_terminal(
                access_token="tok",
                account_id="acc-1",
                publish_id="pub_1",
                max_attempts=5,
                backoff_schedule=(0.01,),
            )
            assert final.status == "PUBLISH_COMPLETE"
            assert final.publicaly_available_post_id == [987654]
            assert status_route.call_count == 4


@pytest.mark.asyncio
async def test_direct_post_adapter_multichunk_and_ux_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fast_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr("app.tiktok.client.asyncio.sleep", _fast_sleep)

    # Sparse > 64 MB file -> 6 chunks (64_000_001 bytes)
    big_file = tmp_path / "big_room.mp4"
    with big_file.open("wb") as fh:
        fh.seek(64_000_000)
        fh.write(b"\x01")

    small_file = tmp_path / "small.mp4"
    small_file.write_bytes(b"\x00" * 2048)

    async with httpx.AsyncClient() as http_client:
        client = TikTokContentPostingClient(http_client=http_client)
        audited_adapter = TikTokDirectPostAdapter(client=client, direct_post_audited=True)
        unaudited_adapter = TikTokDirectPostAdapter(client=client, direct_post_audited=False)

        # UX & safety guard checks (no network calls expected)
        with pytest.raises(TikTokAPIError) as e1:
            await audited_adapter.publish(
                PublishRequest("acc", "tok", small_file, 20.0, "cap", "", is_commercial_content=False)
            )
        assert e1.value.error_code == "missing_privacy_level"

        with pytest.raises(TikTokAPIError) as e2:
            await audited_adapter.publish(
                PublishRequest("acc", "tok", small_file, 20.0, "cap", "PUBLIC_TO_EVERYONE", is_commercial_content=True)
            )
        assert e2.value.error_code == "invalid_commercial_content"

        with pytest.raises(TikTokAPIError) as e3:
            await audited_adapter.publish(
                PublishRequest(
                    "acc",
                    "tok",
                    small_file,
                    20.0,
                    "cap",
                    "SELF_ONLY",
                    is_commercial_content=True,
                    brand_content_toggle=True,
                )
            )
        assert e3.value.error_code == "brand_content_privacy_conflict"

        with pytest.raises(TikTokAPIError) as e4:
            await unaudited_adapter.publish(
                PublishRequest("acc", "tok", small_file, 20.0, "cap", "PUBLIC_TO_EVERYONE")
            )
        assert e4.value.error_code == "unaudited_app_privacy_blocked"

    # Full multi-chunk Direct Post flow with creator_info + 6 PUT chunks + on_polling + status poll
    seen_ranges: list[str] = []
    polling_ids: list[str] = []

    async def _capture_polling(pid: str) -> None:
        polling_ids.append(pid)

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/post/creator_info/query/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "creator_nickname": "Review Trọ Xịn",
                        "privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"],
                        "comment_disabled": False,
                        "duet_disabled": True,
                        "stitch_disabled": False,
                        "max_video_post_duration_sec": 180,
                    },
                    "error": {"code": "ok"},
                },
            )
        )
        init_route = mock_router.post("https://open.tiktokapis.com/v2/post/publish/video/init/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "publish_id": "v_pub_multi_1",
                        "upload_url": "https://open-upload.tiktokapis.com/upload/multi1",
                    },
                    "error": {"code": "ok"},
                },
            )
        )

        def _put_handler(request: httpx.Request) -> httpx.Response:
            seen_ranges.append(request.headers["Content-Range"])
            return httpx.Response(206 if len(seen_ranges) < 6 else 201)

        mock_router.put("https://open-upload.tiktokapis.com/upload/multi1").mock(side_effect=_put_handler)
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [111]}, "error": {"code": "ok"}},
            )
        )

        async with httpx.AsyncClient() as http_client:
            client = TikTokContentPostingClient(http_client=http_client)
            adapter = TikTokDirectPostAdapter(client=client, direct_post_audited=True)
            res = await adapter.publish(
                PublishRequest(
                    account_id="acc-1",
                    access_token="tok-1",
                    video_path=big_file,
                    duration_sec=35.0,
                    caption_text="Review studio mới #reviewphongtro",
                    privacy_level="PUBLIC_TO_EVERYONE",
                    is_commercial_content=True,
                    brand_organic_toggle=True,
                    brand_content_toggle=False,
                ),
                on_polling=_capture_polling,
            )

    assert res.publish_id == "v_pub_multi_1"
    assert res.terminal_status == "PUBLISH_COMPLETE"
    assert polling_ids == ["v_pub_multi_1"]
    assert len(seen_ranges) == 6
    assert seen_ranges[0] == "bytes 0-9999999/64000001"
    assert seen_ranges[-1] == "bytes 50000000-64000000/64000001"
    import json

    sent_payload = json.loads(init_route.calls[0].request.content.decode("utf-8"))
    assert sent_payload["post_info"]["disable_duet"] is True  # inherited from creator_info.duet_disabled
    assert sent_payload["post_info"]["brand_organic_toggle"] is True
    assert sent_payload["post_info"]["brand_content_toggle"] is False


@pytest.mark.asyncio
async def test_direct_post_blocks_duration_exceeding_creator_limit(tmp_path: Path) -> None:
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"\x00" * 1024)
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/post/creator_info/query/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "privacy_level_options": ["SELF_ONLY"],
                        "max_video_post_duration_sec": 60,
                    },
                    "error": {"code": "ok"},
                },
            )
        )
        async with httpx.AsyncClient() as http_client:
            adapter = TikTokDirectPostAdapter(TikTokContentPostingClient(http_client=http_client), direct_post_audited=False)
            with pytest.raises(TikTokAPIError) as exc_dur:
                await adapter.publish(PublishRequest("acc", "tok", vid, 90.0, "cap", "SELF_ONLY"))
            assert exc_dur.value.error_code == "video_duration_exceeds_limit"


@pytest.mark.asyncio
async def test_worker_persists_polling_state_recovers_stuck_jobs_and_defers_to_daytime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(data_dir=tmp_path / "data", tiktok_client_key="ck", tiktok_client_secret="cs")
    app = create_app(settings=settings, db_path=tmp_path / "worker.db", start_scheduler=False)
    container = app.state.container
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"\x00" * 2048)

    with container.db.session_factory() as session:
        acc = TikTokAccount(
            open_id="real_worker_1",
            nickname="Worker Channel",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
            encrypted_access_token=container.cipher.encrypt("tok_ok"),
            encrypted_refresh_token=container.cipher.encrypt("ref_ok"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        room_ok = Room(room_code="WK-01", district="Quận 7", price_vnd=4_500_000, status=RoomStatus.AVAILABLE.value)
        room_rented = Room(room_code="WK-02", district="Quận 7", price_vnd=4_000_000, status=RoomStatus.RENTED.value)
        session.add_all([acc, room_ok, room_rented])
        session.flush()

        vid_ok = VideoAsset(
            room_id=room_ok.id,
            original_filename="ok.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="wk_h1",
            duration_sec=20.0,
            qa_status=QAStatus.PASS.value,
        )
        vid_rented = VideoAsset(
            room_id=room_rented.id,
            original_filename="r.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="wk_h2",
            duration_sec=20.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add_all([vid_ok, vid_rented])
        session.flush()

        # 1. Job to run & inspect mid-flight POLLING state in DB
        job_live = PostJob(
            account_id=acc.id,
            video_asset_id=vid_ok.id,
            caption_text="Live polling check",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        # 2. Stuck UPLOADING (no publish_id, healthy) -> recovers to QUEUED
        job_stuck_up = PostJob(
            account_id=acc.id,
            video_asset_id=vid_ok.id,
            caption_text="Stuck uploading",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
            status=JobStatus.UPLOADING.value,
            tiktok_publish_id="",
        )
        # 3. Stuck UPLOADING (no publish_id, rented room) -> CANCELLED
        job_stuck_rented = PostJob(
            account_id=acc.id,
            video_asset_id=vid_rented.id,
            caption_text="Stuck rented",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=4),
            status=JobStatus.UPLOADING.value,
            tiktok_publish_id="",
        )
        # 4. Stuck POLLING (has publish_id) -> FAILED interrupted_during_polling
        job_stuck_poll = PostJob(
            account_id=acc.id,
            video_asset_id=vid_ok.id,
            caption_text="Stuck polling",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=5),
            status=JobStatus.POLLING.value,
            tiktok_publish_id="pub_interrupted_99",
        )
        session.add_all([job_live, job_stuck_up, job_stuck_rented, job_stuck_poll])
        session.commit()
        ids = (job_live.id, job_stuck_up.id, job_stuck_rented.id, job_stuck_poll.id, acc.id, vid_ok.id)

    observed_midflight: list[tuple[str, str]] = []

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"publish_id": "v_live_poll_1", "upload_url": "https://open-upload.tiktokapis.com/up/1"}, "error": {"code": "ok"}},
            )
        )
        mock_router.put("https://open-upload.tiktokapis.com/up/1").mock(return_value=httpx.Response(201))

        def _status_side_effect(_req: httpx.Request) -> httpx.Response:
            with container.db.session_factory() as s:
                j = s.get(PostJob, ids[0])
                assert j is not None
                observed_midflight.append((j.status, j.tiktok_publish_id))
            return httpx.Response(
                200,
                json={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}},
            )

        mock_router.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").mock(
            side_effect=_status_side_effect
        )

        async with httpx.AsyncClient() as http_client:
            worker = SchedulerWorker(
                settings=container.settings,
                session_factory=container.db.session_factory,
                token_manager=container.token_manager,
                tiktok_client=TikTokContentPostingClient(http_client=http_client),
                notifier=Notifier(),
            )
            recovered = worker.recover_stuck_jobs()
            assert recovered == 3

            final_live = await worker.execute_job(ids[0])
            assert final_live == JobStatus.INBOX_READY.value

    assert observed_midflight == [(JobStatus.POLLING.value, "v_live_poll_1")]

    with container.db.session_factory() as session:
        j_up = session.get(PostJob, ids[1])
        j_rent = session.get(PostJob, ids[2])
        j_poll = session.get(PostJob, ids[3])
        assert j_up is not None and j_up.status == JobStatus.QUEUED.value
        assert j_rent is not None and j_rent.status == JobStatus.CANCELLED.value
        assert j_poll is not None and j_poll.status == JobStatus.FAILED.value
        assert j_poll.error_code == "interrupted_during_polling"
        poll_events = list(session.scalars(select(PublishEvent).where(PublishEvent.job_id == ids[3])).all())
        assert any(ev.stage == "RECOVERY" for ev in poll_events)

        # Now test DRAFT_CAP_DEFER at 23:30 ICT (where now+2h would be 01:30 ICT overnight)
        tz = ZoneInfo("Asia/Ho_Chi_Minh")
        late_night_utc = datetime(2026, 6, 1, 23, 30, tzinfo=tz).astimezone(timezone.utc)

        class _FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return late_night_utc if tz is None else late_night_utc.astimezone(tz)

        # Create 4 recent INBOX_READY drafts within 24h of late_night_utc
        for i in range(4):
            session.add(
                PostJob(
                    account_id=ids[4],
                    video_asset_id=ids[5],
                    caption_text=f"Draft {i}",
                    publish_mode=PublishMode.INBOX_DRAFT.value,
                    scheduled_at=late_night_utc - timedelta(hours=3 + i),
                    uploaded_at=late_night_utc - timedelta(hours=2 + i),
                    status=JobStatus.INBOX_READY.value,
                )
            )
        job_defer = PostJob(
            account_id=ids[4],
            video_asset_id=ids[5],
            caption_text="To defer",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=late_night_utc - timedelta(minutes=5),
            status=JobStatus.QUEUED.value,
        )
        session.add(job_defer)
        session.commit()
        defer_id = job_defer.id

    monkeypatch.setattr("app.scheduler.worker.datetime", _FrozenDatetime)
    async with httpx.AsyncClient() as http_client:
        worker = SchedulerWorker(
            settings=container.settings,
            session_factory=container.db.session_factory,
            token_manager=container.token_manager,
            tiktok_client=TikTokContentPostingClient(http_client=http_client),
            notifier=Notifier(),
        )
        defer_res = await worker.execute_job(defer_id)
        assert defer_res == "DEFERRED"

    with container.db.session_factory() as session:
        deferred = session.get(PostJob, defer_id)
        assert deferred is not None
        local_dt = deferred.scheduled_at.replace(tzinfo=timezone.utc).astimezone(tz)
        assert 7 <= local_dt.hour <= 22
        assert deferred.scheduled_at.replace(tzinfo=timezone.utc) >= late_night_utc + timedelta(hours=24)


@pytest.mark.asyncio
async def test_notifier_truncates_telegram_and_handles_http_errors(caplog: pytest.LogCaptureFixture) -> None:
    sent_texts: list[str] = []

    with respx.mock(assert_all_called=True) as mock_router:
        def _tg_handler(req: httpx.Request) -> httpx.Response:
            import json

            payload = json.loads(req.content.decode("utf-8"))
            sent_texts.append(payload["text"])
            return httpx.Response(400, json={"ok": False, "description": "Bad Request"})

        mock_router.post("https://api.telegram.org/botbad_tok/sendMessage").mock(side_effect=_tg_handler)
        mock_router.post("https://hooks.example.test/notify").mock(
            return_value=httpx.Response(500, text="Hook failed")
        )

        async with httpx.AsyncClient() as http_client:
            notifier = Notifier(
                telegram_bot_token="bad_tok",
                telegram_chat_id="chat_1",
                webhook_url="https://hooks.example.test/notify",
                http_client=http_client,
            )
            with caplog.at_level(logging.WARNING):
                await notifier.send_alert(title="Long Alert", message="A" * 5000, severity="CRITICAL")

    assert len(sent_texts) == 1
    assert len(sent_texts[0]) <= TELEGRAM_MAX_MESSAGE_LENGTH
    assert sent_texts[0].endswith("...(truncated)")
    assert "Telegram notification returned HTTP 400" in caplog.text
    assert "Webhook notification returned HTTP 500" in caplog.text


@pytest.mark.asyncio
async def test_worker_poll_due_jobs_direct_post_and_circuit_breaker_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _fast_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr("app.tiktok.client.asyncio.sleep", _fast_sleep)

    settings = Settings(
        data_dir=tmp_path / "data",
        tiktok_client_key="ck",
        tiktok_client_secret="cs",
        tiktok_direct_post_audited=True,
    )
    app = create_app(settings=settings, db_path=tmp_path / "worker_dp.db", start_scheduler=False)
    container = app.state.container
    video_file = tmp_path / "dp.mp4"
    video_file.write_bytes(b"\x00" * 2048)

    with container.db.session_factory() as session:
        acc_ok = TikTokAccount(
            open_id="dp_ok",
            nickname="Direct OK",
            publish_mode=PublishMode.DIRECT_POST.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
            encrypted_access_token=container.cipher.encrypt("tok_dp"),
            encrypted_refresh_token=container.cipher.encrypt("ref_dp"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        acc_fail = TikTokAccount(
            open_id="dp_fail",
            nickname="Direct Fail",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
            encrypted_access_token=container.cipher.encrypt("tok_fail"),
            encrypted_refresh_token=container.cipher.encrypt("ref_fail"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        room = Room(room_code="DP-01", district="Quận 1", price_vnd=6_000_000, status=RoomStatus.AVAILABLE.value)
        session.add_all([acc_ok, acc_fail, room])
        session.flush()
        vid = VideoAsset(
            room_id=room.id,
            original_filename="dp.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="dp_h1",
            duration_sec=25.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add(vid)
        session.flush()

        job_dp = PostJob(
            account_id=acc_ok.id,
            video_asset_id=vid.id,
            caption_text="Direct post room #reviewphongtro",
            publish_mode=PublishMode.DIRECT_POST.value,
            privacy_level="PUBLIC_TO_EVERYONE",
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=2),
            status=JobStatus.QUEUED.value,
        )
        job_fail = PostJob(
            account_id=acc_fail.id,
            video_asset_id=vid.id,
            caption_text="Spam error job",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        session.add_all([job_dp, job_fail])
        session.commit()
        dp_id, fail_id, acc_fail_id, room_id = job_dp.id, job_fail.id, acc_fail.id, room.id

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/post/creator_info/query/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {"privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"], "max_video_post_duration_sec": 300},
                    "error": {"code": "ok"},
                },
            )
        )
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/video/init/").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"publish_id": "v_dp_1", "upload_url": "https://open-upload.tiktokapis.com/up/dp1"}, "error": {"code": "ok"}},
            )
        )
        mock_router.put("https://open-upload.tiktokapis.com/up/dp1").mock(return_value=httpx.Response(201))
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [444]}, "error": {"code": "ok"}},
            )
        )
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/").mock(
            return_value=httpx.Response(
                429,
                json={"error": {"code": "spam_risk_too_many_posts", "message": "Too many posts"}},
            )
        )
        tg_route = mock_router.post("https://api.telegram.org/botb_tok/sendMessage").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )

        async with httpx.AsyncClient() as http_client:
            worker = SchedulerWorker(
                settings=container.settings,
                session_factory=container.db.session_factory,
                token_manager=container.token_manager,
                tiktok_client=TikTokContentPostingClient(http_client=http_client),
                notifier=Notifier(telegram_bot_token="b_tok", telegram_chat_id="c_id", http_client=http_client),
            )
            worker.start()
            executed = await worker.poll_due_jobs()
            worker.shutdown()

    assert executed == 2
    assert tg_route.call_count == 2  # 1 Direct Post published alert + 1 Circuit Breaker alert

    with container.db.session_factory() as session:
        j_dp = session.get(PostJob, dp_id)
        j_fl = session.get(PostJob, fail_id)
        a_fl = session.get(TikTokAccount, acc_fail_id)
        rm = session.get(Room, room_id)
        assert j_dp is not None and j_dp.status == JobStatus.PUBLISHED.value
        assert rm is not None and rm.last_posted_at is not None
        assert j_fl is not None and j_fl.status == JobStatus.FAILED.value
        assert a_fl is not None and a_fl.warmup_stage == WarmupStage.PAUSED.value


@pytest.mark.asyncio
async def test_worker_sandbox_execution_and_async_polling_spam_fail_reason(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        tiktok_client_key="ck",
        tiktok_client_secret="cs",
        tiktok_direct_post_audited=True,
    )
    app = create_app(settings=settings, db_path=tmp_path / "worker_regressions.db", start_scheduler=False)
    container = app.state.container
    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"\x00" * 2048)

    with container.db.session_factory() as session:
        sb_inbox = TikTokAccount(
            open_id="sandbox_w_1",
            nickname="Sandbox Worker Inbox",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
        )
        sb_direct = TikTokAccount(
            open_id="sandbox_w_2",
            nickname="Sandbox Worker Direct",
            publish_mode=PublishMode.DIRECT_POST.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
        )
        real_poll_fail = TikTokAccount(
            open_id="real_poll_fail",
            nickname="Real Async Fail",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            warmup_stage=WarmupStage.ESTABLISHED.value,
            encrypted_access_token=container.cipher.encrypt("tok_pf"),
            encrypted_refresh_token=container.cipher.encrypt("ref_pf"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        room_sb = Room(room_code="SB-W1", district="Quận 7", price_vnd=4_500_000, status=RoomStatus.AVAILABLE.value)
        room_dp = Room(room_code="SB-W2", district="Quận 7", price_vnd=4_600_000, status=RoomStatus.AVAILABLE.value)
        session.add_all([sb_inbox, sb_direct, real_poll_fail, room_sb, room_dp])
        session.flush()

        vid_sb = VideoAsset(
            room_id=room_sb.id,
            original_filename="sb.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="sb_w1",
            duration_sec=20.0,
            qa_status=QAStatus.PASS.value,
        )
        vid_dp = VideoAsset(
            room_id=room_dp.id,
            original_filename="dp.mp4",
            raw_path=str(video_file),
            normalized_path=str(video_file),
            sha256_hash="sb_w2",
            duration_sec=20.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add_all([vid_sb, vid_dp])
        session.flush()

        j_sb_inbox = PostJob(
            account_id=sb_inbox.id,
            video_asset_id=vid_sb.id,
            caption_text="Sandbox inbox job",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        j_sb_direct = PostJob(
            account_id=sb_direct.id,
            video_asset_id=vid_dp.id,
            caption_text="Sandbox direct job",
            publish_mode=PublishMode.DIRECT_POST.value,
            privacy_level="PUBLIC_TO_EVERYONE",
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        j_poll_fail = PostJob(
            account_id=real_poll_fail.id,
            video_asset_id=vid_sb.id,
            caption_text="Async poll fail spam",
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.QUEUED.value,
        )
        session.add_all([j_sb_inbox, j_sb_direct, j_poll_fail])
        session.commit()
        ids = (j_sb_inbox.id, j_sb_direct.id, j_poll_fail.id, sb_inbox.id, sb_direct.id, real_poll_fail.id, room_dp.id)

    with respx.mock(assert_all_called=True) as mock_router:
        # Only real_poll_fail should hit TikTok API; sandbox accounts must NOT call TikTok API
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"publish_id": "v_pf_1", "upload_url": "https://open-upload.tiktokapis.com/up/pf1"}, "error": {"code": "ok"}},
            )
        )
        mock_router.put("https://open-upload.tiktokapis.com/up/pf1").mock(return_value=httpx.Response(201))
        mock_router.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {"status": "FAILED", "fail_reason": "spam_risk_too_many_posts"},
                    "error": {"code": "ok"},
                },
            )
        )

        async with httpx.AsyncClient() as http_client:
            worker = SchedulerWorker(
                settings=container.settings,
                session_factory=container.db.session_factory,
                token_manager=container.token_manager,
                tiktok_client=TikTokContentPostingClient(http_client=http_client),
                notifier=Notifier(),
            )
            res_sb_in = await worker.execute_job(ids[0])
            res_sb_dp = await worker.execute_job(ids[1])
            res_pf = await worker.execute_job(ids[2])

    assert res_sb_in == JobStatus.INBOX_READY.value
    assert res_sb_dp == JobStatus.PUBLISHED.value
    assert res_pf == JobStatus.FAILED.value

    with container.db.session_factory() as session:
        a_in = session.get(TikTokAccount, ids[3])
        a_dp = session.get(TikTokAccount, ids[4])
        r_dp = session.get(Room, ids[6])
        assert a_in is not None and a_in.warmup_stage == WarmupStage.ESTABLISHED.value
        assert a_dp is not None and a_dp.warmup_stage == WarmupStage.ESTABLISHED.value
        assert r_dp is not None and r_dp.last_posted_at is not None

        j_pf = session.get(PostJob, ids[2])
        a_pf = session.get(TikTokAccount, ids[5])
        assert j_pf is not None and j_pf.error_code == "spam_risk_too_many_posts"
        assert a_pf is not None and a_pf.warmup_stage == WarmupStage.PAUSED.value
