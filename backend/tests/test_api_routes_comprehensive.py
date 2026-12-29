"""Comprehensive black-box API route, security, CSV import, upload cleanup, and job lifecycle tests."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import (
    JobStatus,
    PostJob,
    PublishMode,
    QAStatus,
    RoomStatus,
    TikTokAccount,
    VideoAsset,
    WarmupStage,
)
from app.main import create_app
from app.security.crypto import TokenCipher

has_ffmpeg = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _make_app(tmp_path: Path, **setting_overrides):
    settings = Settings(
        data_dir=tmp_path / "data",
        tiktok_direct_post_audited=setting_overrides.pop("tiktok_direct_post_audited", False),
        tiktok_client_key=setting_overrides.pop("tiktok_client_key", ""),
        tiktok_client_secret=setting_overrides.pop("tiktok_client_secret", ""),
        **setting_overrides,
    )
    return create_app(settings=settings, db_path=tmp_path / "api_test.db", start_scheduler=False)


def _synth_motion_video(out_path: Path, duration: int = 10) -> Path:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=720x1280:r=15,geq=r='mod(X+T*210,255)':g='mod(Y+T*150,255)':b='mod(X+Y+T*120,255)'",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-t",
            str(duration),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return out_path


def test_system_status_api_404_path_traversal_and_token_cipher(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid TOKEN_ENCRYPTION_KEY"):
        TokenCipher(key="invalid-not-fernet-base64")

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        st = client.get("/api/system/status")
        assert st.status_code == 200
        body = st.json()
        assert body["status"] == "ok"
        assert "max_upload_size_mb" in body
        assert "max_pending_inbox_drafts_24h" in body

        # Unknown /api/* must return 404, never SPA 200
        assert client.get("/api/does-not-exist").status_code == 404
        assert client.get("/api").status_code == 404

        # Path traversal must never leak backend files
        trav = client.get("/..%2f..%2fbackend%2fapp%2fconfig.py")
        assert trav.status_code in (400, 404, 200)
        assert "TokenCipher" not in trav.text
        assert "tiktok_client_secret" not in trav.text


def test_rooms_csv_import_validation_and_delete_conflict(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    container = app.state.container
    client = TestClient(app)

    # 1. Non-UTF8 CSV -> 400
    r_bad_enc = client.post(
        "/api/rooms/import-csv",
        files={"file": ("rooms.csv", b"\xff\xfe\x00\x00invalid", "text/csv")},
    )
    assert r_bad_enc.status_code == 400

    # 2. Missing required columns -> 400
    r_bad_cols = client.post(
        "/api/rooms/import-csv",
        files={"file": ("rooms.csv", b"room_code,district\nA1,Quan 7\n", "text/csv")},
    )
    assert r_bad_cols.status_code == 400

    # 3. Oversized > 5 MB -> 413
    big_csv = b"room_code,district,price_vnd\n" + (b"R1,Quan 7,4500000\n" * 350_000)
    assert len(big_csv) > 5 * 1024 * 1024
    r_big = client.post(
        "/api/rooms/import-csv",
        files={"file": ("big.csv", big_csv, "text/csv")},
    )
    assert r_big.status_code == 413

    # 4. Mixed valid, duplicate, invalid number, punctuation-only price, negative price, NaN/non-positive area_m2, and missing fields
    csv_payload = (
        " room_code , district , price_vnd , area_m2 , amenities \n"
        "CSV-01,Quận 7,4.500.000,25,máy lạnh;tủ lạnh\n"
        "CSV-01,Quận 7,4500000,25,máy lạnh\n"
        "CSV-BAD1,Quận 7,0,25,\n"
        "CSV-BAD2,Quận 7,4500000,-5,\n"
        "CSV-BAD3,Quận 7,4500000,nan,\n"
        "BAD-ROW,Quận 7,not_a_number,25,\n"
        "CSV-DOT,Quận 7,...,25,\n"
        "CSV-MISS,,4500000,25,\n"
        ",Quận 7,4500000,20,\n"
    ).encode("utf-8")
    r_mix = client.post(
        "/api/rooms/import-csv",
        files={"file": ("rooms.csv", csv_payload, "text/csv")},
    )
    assert r_mix.status_code == 200
    res_mix = r_mix.json()
    assert res_mix["created"] == 1
    assert res_mix["skipped"] == 1
    assert res_mix["errors"] == [
        "Dòng 4 (CSV-BAD1): price_vnd phải > 0.",
        "Dòng 5 (CSV-BAD2): area_m2 phải là số hữu hạn > 0.",
        "Dòng 6 (CSV-BAD3): area_m2 phải là số hữu hạn > 0.",
        "Dòng 7 (BAD-ROW): sai định dạng số giá/diện tích/cooldown.",
        "Dòng 8 (CSV-DOT): sai định dạng số giá/diện tích/cooldown.",
        "Dòng 9 (CSV-MISS): thiếu room_code, district hoặc price_vnd.",
        "Dòng 10: thiếu room_code, district hoặc price_vnd.",
    ]

    # 5. Cannot delete room while a video has an active UPLOADING/POLLING job -> 409
    rooms = client.get("/api/rooms").json()
    room_id = rooms[0]["id"]
    acc = client.post("/api/auth/demo-account", json={"nickname": "Sandbox Del"}).json()
    with container.db.session_factory() as session:
        vid = VideoAsset(
            room_id=room_id,
            original_filename="v.mp4",
            raw_path=str(tmp_path / "v.mp4"),
            sha256_hash="h_del_1",
            duration_sec=20.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add(vid)
        session.flush()
        job = PostJob(
            account_id=acc["id"],
            video_asset_id=vid.id,
            caption_text="Active upload",
            scheduled_at=datetime.now(timezone.utc),
            status=JobStatus.POLLING.value,
        )
        session.add(job)
        session.commit()

    r_del_room = client.delete(f"/api/rooms/{room_id}")
    assert r_del_room.status_code == 409
    r_del_acc = client.delete(f"/api/accounts/{acc['id']}")
    assert r_del_acc.status_code == 409


@pytest.mark.skipif(not has_ffmpeg, reason="ffmpeg/ffprobe required")
def test_video_upload_validation_cleanup_and_retry_after_unrent(tmp_path: Path) -> None:
    app = _make_app(tmp_path, max_upload_size_mb=1)
    container = app.state.container
    client = TestClient(app)

    room = client.post(
        "/api/rooms",
        json={"room_code": "UP-01", "district": "Quận Bình Thạnh", "price_vnd": 4_500_000, "area_m2": 26},
    ).json()

    # 1. Invalid extension -> 400
    r_ext = client.post(
        "/api/videos/upload",
        data={"room_id": room["id"]},
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert r_ext.status_code == 400

    # 2. 0-byte upload -> 400 and zero leftover files
    r_zero = client.post(
        "/api/videos/upload",
        data={"room_id": room["id"]},
        files={"file": ("empty.mp4", b"", "video/mp4")},
    )
    assert r_zero.status_code == 400
    assert list(container.settings.raw_videos_dir.iterdir()) == []

    # 3. Oversized > 1 MB -> 413 and zero leftover files
    r_big = client.post(
        "/api/videos/upload",
        data={"room_id": room["id"]},
        files={"file": ("huge.mp4", b"A" * (1_048_576 + 100), "video/mp4")},
    )
    assert r_big.status_code == 413
    assert list(container.settings.raw_videos_dir.iterdir()) == []

    # Restore upload cap to 50 MB for clean video upload & normalization checks
    container.settings.max_upload_size_mb = 50

    # 4. Upload clean clip while room is RENTED -> BLOCK (ROOM_ALREADY_RENTED)
    clean_clip = _synth_motion_video(tmp_path / "clean_room.mp4", duration=16)
    clip_bytes = clean_clip.read_bytes()
    client.patch(f"/api/rooms/{room['id']}", json={"status": "RENTED"})

    r_rented = client.post(
        "/api/videos/upload",
        data={"room_id": room["id"]},
        files={"file": ("../../traversal_name.mp4", clip_bytes, "video/mp4")},
    )
    assert r_rented.status_code == 200
    v_blocked = r_rented.json()
    assert v_blocked["original_filename"] == "traversal_name.mp4"
    assert v_blocked["qa_status"] == "BLOCK"
    assert any(c["code"] == "ROOM_ALREADY_RENTED" for c in v_blocked["qa_report"]["checks"])

    # 5. Mark room AVAILABLE and re-upload EXACT SAME clean clip -> MUST PASS (not poisoned by BLOCKed row)
    client.patch(f"/api/rooms/{room['id']}", json={"status": "AVAILABLE"})
    r_retry = client.post(
        "/api/videos/upload",
        data={"room_id": room["id"]},
        files={"file": ("clean_retry.mp4", clip_bytes, "video/mp4")},
    )
    assert r_retry.status_code == 200
    v_pass = r_retry.json()
    assert v_pass["qa_status"] == "PASS", f"Unexpected QA: {v_pass['qa_report']}"
    assert v_pass["normalized_ready"] is True

    # Thumbnail endpoint works
    r_thumb = client.get(v_pass["thumbnail_url"])
    assert r_thumb.status_code == 200
    assert r_thumb.headers["content-type"].startswith("image/jpeg")

    # 6. Upload exact same clip again now that a PASSing row exists -> BLOCK (EXACT_SHA256)
    r_dup = client.post(
        "/api/videos/upload",
        data={"room_id": room["id"]},
        files={"file": ("dup.mp4", clip_bytes, "video/mp4")},
    )
    assert r_dup.status_code == 200
    v_dup = r_dup.json()
    assert v_dup["qa_status"] == "BLOCK"
    assert any(c["code"] == "DUPLICATE_VIDEO_BLOCK" for c in v_dup["qa_report"]["checks"])

    # 7. Delete conflict while UPLOADING/POLLING, and clean delete after
    acc = client.post("/api/auth/demo-account", json={"nickname": "Vid Del"}).json()
    with container.db.session_factory() as session:
        j = PostJob(
            account_id=acc["id"],
            video_asset_id=v_pass["id"],
            caption_text="Uploading",
            scheduled_at=datetime.now(timezone.utc),
            status=JobStatus.UPLOADING.value,
        )
        session.add(j)
        session.commit()
        j_id = j.id

    assert client.delete(f"/api/videos/{v_pass['id']}").status_code == 409
    with container.db.session_factory() as session:
        session.delete(session.get(PostJob, j_id))
        session.commit()
    assert client.delete(f"/api/videos/{v_pass['id']}").status_code == 200


def test_accounts_captions_and_jobs_full_lifecycle_gates(tmp_path: Path) -> None:
    app = _make_app(tmp_path, tiktok_direct_post_audited=True)
    container = app.state.container
    client = TestClient(app)

    acc = client.post(
        "/api/auth/demo-account",
        json={"nickname": "Kênh Q7", "district_focus": "Quận 7", "publish_mode": "INBOX_DRAFT"},
    ).json()
    room = client.post(
        "/api/rooms",
        json={"room_code": "Q7-55", "district": "Quận 7", "price_vnd": 4_600_000, "area_m2": 25, "cooldown_days": 14},
    ).json()

    # Create a real non-sandbox account without token -> creator-info returns 400 (never 500)
    with container.db.session_factory() as session:
        real_acc = TikTokAccount(
            open_id="real_no_tok",
            nickname="Real No Token",
            warmup_stage=WarmupStage.ESTABLISHED.value,
        )
        vid = VideoAsset(
            room_id=room["id"],
            original_filename="q7.mp4",
            raw_path=str(tmp_path / "q7.mp4"),
            sha256_hash="q7_hash_55",
            duration_sec=35.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add_all([real_acc, vid])
        session.commit()
        real_id, vid_id = real_acc.id, vid.id

    assert client.get(f"/api/accounts/{real_id}/creator-info").status_code == 400
    sb_info = client.get(f"/api/accounts/{acc['id']}/creator-info").json()
    assert sb_info["source"] == "sandbox_preview"
    assert "PUBLIC_TO_EVERYONE" in sb_info["privacy_level_options"]

    # Pause account -> PATCH cannot bypass PAUSED directly; must use /resume
    p_res = client.post(f"/api/accounts/{acc['id']}/pause", json={"hours": 24, "reason": "Manual check"})
    assert p_res.status_code == 200
    assert p_res.json()["warmup_stage"] == "PAUSED"
    assert client.patch(f"/api/accounts/{acc['id']}", json={"warmup_stage": "ESTABLISHED"}).status_code == 400
    r_res = client.post(f"/api/accounts/{acc['id']}/resume?target_stage=ESTABLISHED")
    assert r_res.status_code == 200
    assert r_res.json()["warmup_stage"] == "ESTABLISHED"
    assert r_res.json()["daily_post_cap"] == 2
    assert len(client.get(f"/api/accounts/{acc['id']}/health-logs").json()) >= 2

    # Captions endpoints
    angles = client.get("/api/captions/angles").json()
    assert len(angles) == 6
    gen = client.post("/api/captions/generate", json={"room_id": room["id"], "account_id": acc["id"]}).json()
    assert gen["lint"]["status"] == "PASS"
    bad_lint = client.post(
        "/api/captions/lint",
        json={"caption": "Gọi 0901234567 hoặc nhắn Zalo nha", "room_id": room["id"]},
    ).json()
    assert bad_lint["status"] == "BLOCK"

    # Direct Post validation gates on /api/jobs
    # 1. is_commercial_content=true without toggles -> 422
    assert (
        client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_id,
                "caption_text": gen["caption"],
                "publish_mode": "DIRECT_POST",
                "privacy_level": "PUBLIC_TO_EVERYONE",
                "music_consent_accepted": True,
                "is_commercial_content": True,
            },
        ).status_code
        == 422
    )
    # 2. brand_content_toggle=true with SELF_ONLY -> 422
    assert (
        client.post(
            "/api/jobs",
            json={
                "account_id": acc["id"],
                "video_asset_id": vid_id,
                "caption_text": gen["caption"],
                "publish_mode": "DIRECT_POST",
                "privacy_level": "SELF_ONLY",
                "music_consent_accepted": True,
                "is_commercial_content": True,
                "brand_content_toggle": True,
            },
        ).status_code
        == 422
    )

    # Create valid INBOX_DRAFT job
    slot_preview = client.post("/api/jobs/plan-slot", json={"account_id": acc["id"]}).json()
    assert "scheduled_at_utc" in slot_preview

    job_res = client.post(
        "/api/jobs",
        json={
            "account_id": acc["id"],
            "video_asset_id": vid_id,
            "caption_text": gen["caption"],
            "hashtags": gen["hashtags"],
            "review_angle": gen["angle"],
            "publish_mode": "INBOX_DRAFT",
        },
    )
    assert job_res.status_code == 200
    job = job_res.json()
    job_id = job["id"]

    # Duplicate active job for same video_asset_id -> 409
    dup_job = client.post(
        "/api/jobs",
        json={
            "account_id": acc["id"],
            "video_asset_id": vid_id,
            "caption_text": gen["caption"],
            "publish_mode": "INBOX_DRAFT",
        },
    )
    assert dup_job.status_code == 409

    # run-now on sandbox respects PAUSED account & RENTED room
    client.post(f"/api/accounts/{acc['id']}/pause", json={"hours": 12, "reason": "Test pause"})
    assert client.post(f"/api/jobs/{job_id}/run-now").status_code == 422
    client.post(f"/api/accounts/{acc['id']}/resume?target_stage=ESTABLISHED")

    # Execute sandbox run-now -> INBOX_READY, and confirm accounts list reflects real counters!
    run_res = client.post(f"/api/jobs/{job_id}/run-now")
    assert run_res.status_code == 200
    assert run_res.json()["status"] == "INBOX_READY"

    acc_list = client.get("/api/accounts").json()
    acc_obj = next(a for a in acc_list if a["id"] == acc["id"])
    assert acc_obj["today_posts"] == 1
    assert acc_obj["pending_drafts_24h"] == 1

    # Calling run-now again when no longer QUEUED -> 409
    assert client.post(f"/api/jobs/{job_id}/run-now").status_code == 409

    # Updating metrics before PUBLISHED -> 400
    assert client.patch(f"/api/jobs/{job_id}/metrics", json={"views_24h": 120}).status_code == 400

    # Confirm published -> PUBLISHED + room cooldown active
    conf = client.post(f"/api/jobs/{job_id}/confirm-published")
    assert conf.status_code == 200
    rooms_after = client.get("/api/rooms").json()
    room_after = next(r for r in rooms_after if r["id"] == room["id"])
    assert room_after["cooldown_remaining_days"] == 14

    metrics_res = client.patch(f"/api/jobs/{job_id}/metrics", json={"views_24h": 35})
    assert metrics_res.status_code == 200
    assert metrics_res.json()["reach_tier"] == "WARNING_LOW_REACH"

    # Retry gates on FAILED job
    with container.db.session_factory() as session:
        j_fail = PostJob(
            account_id=acc["id"],
            video_asset_id=vid_id,
            caption_text=gen["caption"],
            publish_mode=PublishMode.INBOX_DRAFT.value,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status=JobStatus.FAILED.value,
        )
        session.add(j_fail)
        session.commit()
        fail_id = j_fail.id

    client.patch(f"/api/rooms/{room['id']}", json={"status": "RENTED"})
    assert client.post(f"/api/jobs/{fail_id}/retry").status_code == 422
    client.patch(f"/api/rooms/{room['id']}", json={"status": "AVAILABLE"})
    assert client.post(f"/api/jobs/{fail_id}/retry").status_code == 200
    assert client.post(f"/api/jobs/{fail_id}/cancel").status_code == 200

    # List jobs with filters & flag FYP warning
    filtered_jobs = client.get(f"/api/jobs?account_id={acc['id']}&status=PUBLISHED").json()
    assert len(filtered_jobs) == 1
    assert client.post(
        f"/api/jobs/{job_id}/flag-fyp-warning",
        json={"reason": "Low views < 50", "auto_pause_hours": 12},
    ).status_code == 200

    # Account PATCH update & live creator-info caching + 502 error handling
    patch_acc = client.patch(
        f"/api/accounts/{acc['id']}",
        json={"nickname": "Kênh Q7 Pro", "daily_post_cap": 3, "min_gap_minutes": 240},
    )
    assert patch_acc.status_code == 200
    assert patch_acc.json()["nickname"] == "Kênh Q7 Pro"

    with container.db.session_factory() as session:
        ra = session.get(TikTokAccount, real_id)
        assert ra is not None
        ra.encrypted_access_token = container.cipher.encrypt("real_tok")
        ra.encrypted_refresh_token = container.cipher.encrypt("real_ref")
        ra.token_expires_at = datetime.now(timezone.utc) + timedelta(hours=6)
        session.commit()

    import httpx
    import respx

    with respx.mock(assert_all_called=True) as mock_router:
        ci_route = mock_router.post("https://open.tiktokapis.com/v2/post/creator_info/query/").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "data": {
                            "creator_nickname": "Real Creator",
                            "creator_username": "real_creator",
                            "privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"],
                            "max_video_post_duration_sec": 300,
                        },
                        "error": {"code": "ok"},
                    },
                ),
                httpx.Response(502, text="Upstream Gateway Error"),
                httpx.Response(502, text="Upstream Gateway Error"),
                httpx.Response(502, text="Upstream Gateway Error"),
            ]
        )
        live1 = client.get(f"/api/accounts/{real_id}/creator-info")
        assert live1.status_code == 200
        assert live1.json()["source"] == "live_tiktok_api"
        # Second call hits 5-minute cache (no HTTP call)
        live_cached = client.get(f"/api/accounts/{real_id}/creator-info")
        assert live_cached.status_code == 200
        assert live_cached.json()["source"] == "cache"
        assert ci_route.call_count == 1
        # force_refresh hits upstream 502 -> returns 502
        live_err = client.get(f"/api/accounts/{real_id}/creator-info?force_refresh=true")
        assert live_err.status_code == 502


def test_concurrent_job_creation_whitespace_validation_health_logs_and_room_delete_cleanup(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    app = _make_app(tmp_path)
    container = app.state.container
    client = TestClient(app)

    # 1. Whitespace-only strings rejected with 422 on create/update schemas (while None remains valid on PATCH)
    assert client.post("/api/auth/demo-account", json={"nickname": "   "}).status_code == 422
    assert client.post("/api/rooms", json={"room_code": "   ", "district": "Quận 7", "price_vnd": 4_000_000}).status_code == 422
    assert client.post("/api/rooms", json={"room_code": "WS-1", "district": "   ", "price_vnd": 4_000_000}).status_code == 422

    acc = client.post("/api/auth/demo-account", json={"nickname": "Race Acc", "district_focus": "Quận 7"}).json()
    room = client.post("/api/rooms", json={"room_code": "RACE-01", "district": "Quận 7", "price_vnd": 4_500_000}).json()

    assert client.patch(f"/api/accounts/{acc['id']}", json={"nickname": "   "}).status_code == 422
    assert client.patch(f"/api/accounts/{acc['id']}", json={"district_focus": "Quận 1"}).status_code == 200
    assert client.patch(f"/api/rooms/{room['id']}", json={"district": "   "}).status_code == 422
    assert client.patch(f"/api/rooms/{room['id']}", json={"title": "Phòng đẹp"}).status_code == 200

    # 2. health-logs limit bounds (< 1 or > 100/200 -> 422)
    assert client.get(f"/api/accounts/{acc['id']}/health-logs?limit=-1").status_code == 422
    assert client.get(f"/api/accounts/{acc['id']}/health-logs?limit=0").status_code == 422
    assert client.get(f"/api/accounts/{acc['id']}/health-logs?limit=201").status_code == 422
    assert client.get(f"/api/accounts/{acc['id']}/health-logs?limit=10").status_code == 200

    # 3. Concurrent POST /api/jobs race for same video_asset_id -> exactly 1x 200 and 5x 409
    raw_f = tmp_path / "race_raw.mp4"
    norm_f = tmp_path / "race_norm.mp4"
    thumb_f = tmp_path / "race_thumb.jpg"
    raw_f.write_bytes(b"raw")
    norm_f.write_bytes(b"norm")
    thumb_f.write_bytes(b"thumb")

    with container.db.session_factory() as session:
        vid = VideoAsset(
            room_id=room["id"],
            original_filename="race.mp4",
            raw_path=str(raw_f),
            normalized_path=str(norm_f),
            thumbnail_path=str(thumb_f),
            sha256_hash="race_h1",
            duration_sec=25.0,
            qa_status=QAStatus.PASS.value,
        )
        session.add(vid)
        session.commit()
        vid_id = vid.id

    clean_caption = (
        "Đi xem thực tế phòng studio 25m2 Quận 7 tầm 4.5 triệu, cửa sổ thoáng mát. "
        "Nhắn tin TikTok để mình gửi thêm góc quay nhé. #reviewphongtro #phongtroq7 #phongtrostudio"
    )
    payload = {
        "account_id": acc["id"],
        "video_asset_id": vid_id,
        "caption_text": clean_caption,
        "publish_mode": "INBOX_DRAFT",
    }

    def _submit_job(_idx: int) -> int:
        return client.post("/api/jobs", json=payload).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(_submit_job, range(6)))

    assert statuses.count(200) == 1, f"Expected 1x 200, got: {statuses}"
    assert statuses.count(409) == 5, f"Expected 5x 409, got: {statuses}"

    # 4. DELETE /api/rooms/{id} unlinks raw_path, normalized_path, and thumbnail_path from disk
    del_res = client.delete(f"/api/rooms/{room['id']}")
    assert del_res.status_code == 200
    assert not raw_f.exists()
    assert not norm_f.exists()
    assert not thumb_f.exists()


def test_account_resume_aligns_warmup_stage_and_daily_post_cap(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)

    # 1. WARMUP account (daily_post_cap == 1)
    warmup_acc = client.post(
        "/api/auth/demo-account",
        json={"nickname": "Kênh Warmup", "district_focus": "Quận 7", "warmup_stage": "WARMUP"},
    ).json()
    acc_id = warmup_acc["id"]

    # Pause then resume WITHOUT target_stage -> defaults to WARMUP and keeps cap=1
    assert client.post(f"/api/accounts/{acc_id}/pause", json={"hours": 24, "reason": "Check warmup"}).status_code == 200
    res_default_warmup = client.post(f"/api/accounts/{acc_id}/resume")
    assert res_default_warmup.status_code == 200
    assert res_default_warmup.json()["warmup_stage"] == "WARMUP"
    assert res_default_warmup.json()["daily_post_cap"] == 1

    # Pause then resume explicitly to WARMUP -> WARMUP with cap=1
    assert client.post(f"/api/accounts/{acc_id}/pause", json={"hours": 12, "reason": "Check explicit warmup"}).status_code == 200
    res_explicit_warmup = client.post(f"/api/accounts/{acc_id}/resume?target_stage=WARMUP")
    assert res_explicit_warmup.status_code == 200
    assert res_explicit_warmup.json()["warmup_stage"] == "WARMUP"
    assert res_explicit_warmup.json()["daily_post_cap"] == 1

    # Invalid target_stage rejected with 400 (account stays PAUSED)
    assert client.post(f"/api/accounts/{acc_id}/pause", json={"hours": 12, "reason": "Check invalid target"}).status_code == 200
    assert client.post(f"/api/accounts/{acc_id}/resume?target_stage=PAUSED").status_code == 400
    assert client.post(f"/api/accounts/{acc_id}/resume?target_stage=BOGUS").status_code == 400

    # Resume WARMUP account explicitly to ESTABLISHED -> promotes daily_post_cap to max(2, cap) == 2
    res_promote = client.post(f"/api/accounts/{acc_id}/resume?target_stage=ESTABLISHED")
    assert res_promote.status_code == 200
    assert res_promote.json()["warmup_stage"] == "ESTABLISHED"
    assert res_promote.json()["daily_post_cap"] == 2

    # 2. ESTABLISHED account with custom daily_post_cap == 3
    assert client.patch(f"/api/accounts/{acc_id}", json={"daily_post_cap": 3}).status_code == 200

    # Pause then resume WITHOUT target_stage -> defaults to ESTABLISHED and preserves cap=3
    assert client.post(f"/api/accounts/{acc_id}/pause", json={"hours": 24, "reason": "Check established"}).status_code == 200
    res_default_est = client.post(f"/api/accounts/{acc_id}/resume")
    assert res_default_est.status_code == 200
    assert res_default_est.json()["warmup_stage"] == "ESTABLISHED"
    assert res_default_est.json()["daily_post_cap"] == 3

    # Pause then resume explicitly to ESTABLISHED -> preserves cap=3 (does not downgrade to 2)
    assert client.post(f"/api/accounts/{acc_id}/pause", json={"hours": 24, "reason": "Check preserve cap"}).status_code == 200
    res_explicit_est = client.post(f"/api/accounts/{acc_id}/resume?target_stage=ESTABLISHED")
    assert res_explicit_est.status_code == 200
    assert res_explicit_est.json()["warmup_stage"] == "ESTABLISHED"
    assert res_explicit_est.json()["daily_post_cap"] == 3

    # Pause then resume explicitly to WARMUP -> sets daily_post_cap back to 1
    assert client.post(f"/api/accounts/{acc_id}/pause", json={"hours": 24, "reason": "Downgrade to warmup"}).status_code == 200
    res_downgrade = client.post(f"/api/accounts/{acc_id}/resume?target_stage=WARMUP")
    assert res_downgrade.status_code == 200
    assert res_downgrade.json()["warmup_stage"] == "WARMUP"
    assert res_downgrade.json()["daily_post_cap"] == 1

    # 3. PATCH warmup_stage without daily_post_cap also keeps daily_post_cap aligned
    res_patch_est = client.patch(f"/api/accounts/{acc_id}", json={"warmup_stage": "ESTABLISHED"})
    assert res_patch_est.status_code == 200
    assert res_patch_est.json()["warmup_stage"] == "ESTABLISHED"
    assert res_patch_est.json()["daily_post_cap"] == 2
    res_patch_warmup = client.patch(f"/api/accounts/{acc_id}", json={"warmup_stage": "WARMUP"})
    assert res_patch_warmup.status_code == 200
    assert res_patch_warmup.json()["warmup_stage"] == "WARMUP"
    assert res_patch_warmup.json()["daily_post_cap"] == 1
