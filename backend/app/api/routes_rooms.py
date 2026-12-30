"""Rental room inventory CRUD, CSV bulk import, and cooldown tracking."""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import desc, select

from app.api.schemas import RoomCreate, RoomUpdate
from app.db.models import JobStatus, PostJob, PublishEvent, Room, RoomStatus, VideoAsset, utc_iso
from app.deps import AppContainer, get_container

router = APIRouter(prefix="/api/rooms", tags=["rooms"])

MAX_CSV_IMPORT_BYTES = 5 * 1024 * 1024
REQUIRED_CSV_COLUMNS = frozenset({"room_code", "district", "price_vnd"})


def _serialize_room(room: Room, video_count: int = 0) -> dict:
    now = datetime.now(timezone.utc)
    cooldown_remaining_days = 0
    if room.last_posted_at is not None:
        last_dt = (
            room.last_posted_at.replace(tzinfo=timezone.utc)
            if room.last_posted_at.tzinfo is None
            else room.last_posted_at
        )
        ends_at = last_dt + timedelta(days=room.cooldown_days)
        if ends_at > now:
            cooldown_remaining_days = math.ceil((ends_at - now).total_seconds() / 86400)

    return {
        "id": room.id,
        "room_code": room.room_code,
        "title": room.title,
        "district": room.district,
        "ward": room.ward,
        "room_type": room.room_type,
        "price_vnd": room.price_vnd,
        "area_m2": room.area_m2,
        "amenities": json.loads(room.amenities_json or "[]"),
        "pros_text": room.pros_text,
        "cons_text": room.cons_text,
        "status": room.status,
        "last_posted_at": utc_iso(room.last_posted_at),
        "cooldown_days": room.cooldown_days,
        "cooldown_remaining_days": cooldown_remaining_days,
        "video_count": video_count,
        "created_at": utc_iso(room.created_at),
    }


@router.get("")
def list_rooms(container: AppContainer = Depends(get_container)) -> list[dict]:
    with container.db.session_factory() as session:
        rooms = list(session.scalars(select(Room).order_by(desc(Room.created_at))).all())
        videos = list(session.scalars(select(VideoAsset.room_id)).all())

    counts: dict[str, int] = {}
    for rid in videos:
        counts[rid] = counts.get(rid, 0) + 1
    return [_serialize_room(r, counts.get(r.id, 0)) for r in rooms]


@router.post("")
def create_room(body: RoomCreate, container: AppContainer = Depends(get_container)) -> dict:
    with container.db.session_factory() as session:
        existing = session.scalar(select(Room).where(Room.room_code == body.room_code.strip()))
        if existing:
            raise HTTPException(status_code=409, detail=f"Mã phòng '{body.room_code}' đã tồn tại.")
        room = Room(
            room_code=body.room_code.strip(),
            title=body.title.strip() or f"Phòng {body.room_type} {body.district}",
            district=body.district.strip(),
            ward=body.ward.strip(),
            room_type=body.room_type.strip().lower(),
            price_vnd=body.price_vnd,
            area_m2=body.area_m2,
            amenities_json=json.dumps([a.strip() for a in body.amenities if a.strip()], ensure_ascii=False),
            pros_text=body.pros_text.strip(),
            cons_text=body.cons_text.strip(),
            cooldown_days=body.cooldown_days,
        )
        session.add(room)
        session.commit()
        session.refresh(room)
        return _serialize_room(room, 0)


@router.post("/import-csv")
async def import_rooms_csv(
    file: UploadFile = File(...),
    container: AppContainer = Depends(get_container),
) -> dict:
    """Bulk import rental rooms from UTF-8 CSV (max 5 MB)."""
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_CSV_IMPORT_BYTES:
            raise HTTPException(
                status_code=413,
                detail="File CSV vượt quá giới hạn 5 MB.",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=400,
            detail="File CSV không đúng định dạng UTF-8.",
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = {name.strip() for name in (reader.fieldnames or []) if name}
    missing_cols = sorted(REQUIRED_CSV_COLUMNS - fieldnames)
    if not reader.fieldnames or missing_cols:
        raise HTTPException(
            status_code=400,
            detail=f"File CSV thiếu cột bắt buộc: {', '.join(missing_cols or sorted(REQUIRED_CSV_COLUMNS))}.",
        )
    reader.fieldnames = [name.strip() if name else "" for name in reader.fieldnames]

    created = 0
    skipped = 0
    errors: list[str] = []
    seen_codes: set[str] = set()

    with container.db.session_factory() as session:
        for row_num, row in enumerate(reader, start=2):
            room_code = (row.get("room_code") or "").strip()
            district = (row.get("district") or "").strip()
            price_cell = (row.get("price_vnd") or "").strip()
            price_raw = price_cell.replace(".", "").replace(",", "")
            row_label = f"Dòng {row_num} ({room_code})" if room_code else f"Dòng {row_num}"
            if not room_code or not district or not price_cell:
                errors.append(f"{row_label}: thiếu room_code, district hoặc price_vnd.")
                continue
            if room_code in seen_codes or session.scalar(select(Room).where(Room.room_code == room_code)):
                skipped += 1
                continue
            try:
                price_vnd = int(price_raw)
                area_raw = (row.get("area_m2") or "").strip() or "25"
                cooldown_raw = (row.get("cooldown_days") or "").strip() or str(
                    container.settings.default_room_cooldown_days
                )
                area_m2 = float(area_raw)
                cooldown = int(cooldown_raw)
            except ValueError:
                errors.append(f"{row_label}: sai định dạng số giá/diện tích/cooldown.")
                continue

            if price_vnd <= 0:
                errors.append(f"{row_label}: price_vnd phải > 0.")
                continue
            if not math.isfinite(area_m2) or area_m2 <= 0:
                errors.append(f"{row_label}: area_m2 phải là số hữu hạn > 0.")
                continue

            amenities_str = row.get("amenities") or ""
            amenities = [item.strip() for item in amenities_str.replace(";", ",").split(",") if item.strip()]
            room_type = (row.get("room_type") or "studio").strip().lower()
            session.add(
                Room(
                    room_code=room_code,
                    title=(row.get("title") or "").strip() or f"Phòng {room_type} {district}",
                    district=district,
                    ward=(row.get("ward") or "").strip(),
                    room_type=room_type,
                    price_vnd=price_vnd,
                    area_m2=area_m2,
                    amenities_json=json.dumps(amenities, ensure_ascii=False),
                    pros_text=(row.get("pros_text") or "").strip(),
                    cons_text=(row.get("cons_text") or "").strip(),
                    cooldown_days=max(1, min(cooldown, 90)),
                )
            )
            seen_codes.add(room_code)
            created += 1
        session.commit()

    return {"created": created, "skipped": skipped, "errors": errors}


@router.patch("/{room_id}")
def update_room(
    room_id: str,
    body: RoomUpdate,
    container: AppContainer = Depends(get_container),
) -> dict:
    cancelled_jobs = 0
    scheduled_on_web_warning_count = 0
    with container.db.session_factory() as session:
        room = session.get(Room, room_id)
        if not room:
            raise HTTPException(status_code=404, detail="Không tìm thấy phòng.")

        if body.title is not None:
            room.title = body.title.strip()
        if body.district is not None:
            room.district = body.district.strip()
        if body.ward is not None:
            room.ward = body.ward.strip()
        if body.room_type is not None:
            room.room_type = body.room_type.strip().lower()
        if body.price_vnd is not None:
            room.price_vnd = body.price_vnd
        if body.area_m2 is not None:
            room.area_m2 = body.area_m2
        if body.amenities is not None:
            room.amenities_json = json.dumps([a.strip() for a in body.amenities if a.strip()], ensure_ascii=False)
        if body.pros_text is not None:
            room.pros_text = body.pros_text.strip()
        if body.cons_text is not None:
            room.cons_text = body.cons_text.strip()
        if body.cooldown_days is not None:
            room.cooldown_days = body.cooldown_days
        if body.status is not None:
            if body.status not in {RoomStatus.AVAILABLE.value, RoomStatus.RENTED.value}:
                raise HTTPException(status_code=400, detail="Trạng thái phòng chỉ nhận AVAILABLE hoặc RENTED.")
            room.status = body.status
            if body.status == RoomStatus.RENTED.value:
                # Auto-cancel queued and ready-for-web-studio jobs for rented room so channel never posts stale listings
                video_ids = [v.id for v in room.videos]
                if video_ids:
                    cancellable_jobs = list(
                        session.scalars(
                            select(PostJob)
                            .where(PostJob.video_asset_id.in_(video_ids))
                            .where(
                                PostJob.status.in_(
                                    [JobStatus.QUEUED.value, JobStatus.READY_FOR_WEB_STUDIO.value]
                                )
                            )
                        ).all()
                    )
                    for job in cancellable_jobs:
                        job.status = JobStatus.CANCELLED.value
                        job.error_code = "room_marked_rented"
                        job.error_message = "Tự động hủy lịch vì phòng đã chuyển trạng thái Đã thuê."
                        session.add(
                            PublishEvent(
                                job_id=job.id,
                                stage="AUTO_CANCEL",
                                level="WARN",
                                message=job.error_message,
                            )
                        )
                        cancelled_jobs += 1
                    scheduled_on_web_warning_count = len(
                        list(
                            session.scalars(
                                select(PostJob.id)
                                .where(PostJob.video_asset_id.in_(video_ids))
                                .where(PostJob.status == JobStatus.SCHEDULED_ON_WEB.value)
                            ).all()
                        )
                    )

        session.commit()
        session.refresh(room)
        data = _serialize_room(room, len(room.videos))
        data["cancelled_jobs"] = cancelled_jobs
        data["scheduled_on_web_warning_count"] = scheduled_on_web_warning_count
        return data


@router.delete("/{room_id}")
def delete_room(room_id: str, container: AppContainer = Depends(get_container)) -> dict:
    with container.db.session_factory() as session:
        room = session.get(Room, room_id)
        if not room:
            raise HTTPException(status_code=404, detail="Không tìm thấy phòng.")
        active_job = session.scalar(
            select(PostJob.id)
            .join(VideoAsset, PostJob.video_asset_id == VideoAsset.id)
            .where(VideoAsset.room_id == room_id)
            .where(PostJob.status.in_([JobStatus.UPLOADING.value, JobStatus.POLLING.value]))
        )
        if active_job:
            raise HTTPException(
                status_code=409,
                detail="Không thể xóa phòng khi có video đang ở trạng thái UPLOADING hoặc POLLING.",
            )
        paths = [
            p
            for video in room.videos
            for p in (video.raw_path, video.normalized_path, video.thumbnail_path)
            if p
        ]
        session.delete(room)
        session.commit()

    for p in paths:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass
    return {"ok": True, "deleted_id": room_id}
