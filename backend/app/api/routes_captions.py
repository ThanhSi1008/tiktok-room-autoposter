"""Caption variation generator and real-time Vietnamese anti-spam policy linter endpoints."""

from __future__ import annotations

import json
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select

from app.antispam.caption_generator import (
    REVIEW_ANGLES,
    RoomFacts,
    generate_caption_with_optional_llm,
)
from app.antispam.caption_linter import lint_caption
from app.api.schemas import CaptionGenerateRequest, CaptionLintRequest
from app.db.models import PostJob, Room
from app.deps import AppContainer, get_container

router = APIRouter(prefix="/api/captions", tags=["captions"])


@router.get("/angles")
def list_review_angles() -> list[dict]:
    labels = {
        "HONEST_PROS_CONS": "Ưu & nhược điểm thẳng thắn (giữ chân cao)",
        "BUDGET_CHECK": "Soi theo tầm ngân sách khu vực",
        "PERSONA_FIT": "Gợi ý đối tượng ở phù hợp (SV / văn phòng)",
        "LOCATION_COMMUTE": "Tiện ích xung quanh & di chuyển",
        "DETAIL_WALKTHROUGH": "Quay chi tiết từng góc tránh đi xem nhầm",
        "QA_ENGAGEMENT": "Câu hỏi mở tăng bình luận tự nhiên",
    }
    return [{"code": code, "label": labels[code]} for code in REVIEW_ANGLES]


@router.post("/generate")
async def generate_caption(
    body: CaptionGenerateRequest,
    container: AppContainer = Depends(get_container),
) -> dict:
    cfg = container.settings
    with container.db.session_factory() as session:
        room = session.get(Room, body.room_id)
        if not room:
            raise HTTPException(status_code=404, detail="Không tìm thấy phòng trọ.")

        recent_angles: list[str] = []
        recent_captions: list[str] = []
        if body.account_id:
            recent_jobs = list(
                session.scalars(
                    select(PostJob)
                    .where(PostJob.account_id == body.account_id)
                    .order_by(desc(PostJob.created_at))
                    .limit(30)
                ).all()
            )
            recent_angles = [j.review_angle for j in recent_jobs]
            recent_captions = [j.caption_text for j in recent_jobs]

        facts = RoomFacts(
            room_code=room.room_code,
            district=room.district,
            ward=room.ward,
            room_type=room.room_type,
            price_vnd=room.price_vnd,
            area_m2=room.area_m2,
            amenities=json.loads(room.amenities_json or "[]"),
            pros_text=room.pros_text,
            cons_text=room.cons_text,
        )

    generated = await generate_caption_with_optional_llm(
        facts=facts,
        angle=body.angle,
        recent_angles=recent_angles,
        recent_captions=recent_captions,
        llm_api_base_url=cfg.llm_api_base_url if body.use_llm else "",
        llm_api_key=cfg.llm_api_key if body.use_llm else "",
        llm_model=cfg.llm_model if body.use_llm else "",
        similarity_warn=cfg.caption_similarity_warn,
        similarity_block=cfg.caption_similarity_block,
    )
    lint = lint_caption(
        generated.caption,
        recent_captions=recent_captions,
        expected_district=facts.district,
        similarity_block=cfg.caption_similarity_block,
        similarity_warn=cfg.caption_similarity_warn,
    )
    return {
        "angle": generated.angle,
        "caption": generated.caption,
        "hashtags": generated.hashtags,
        "used_llm": generated.used_llm,
        "lint": asdict(lint),
    }


@router.post("/lint")
def lint_caption_endpoint(
    body: CaptionLintRequest,
    container: AppContainer = Depends(get_container),
) -> dict:
    cfg = container.settings
    recent_captions: list[str] = []
    expected_district = body.expected_district

    with container.db.session_factory() as session:
        if body.account_id:
            recent_jobs = list(
                session.scalars(
                    select(PostJob)
                    .where(PostJob.account_id == body.account_id)
                    .order_by(desc(PostJob.created_at))
                    .limit(30)
                ).all()
            )
            recent_captions = [j.caption_text for j in recent_jobs]
        if body.room_id and not expected_district:
            room = session.get(Room, body.room_id)
            if room:
                expected_district = room.district

    result = lint_caption(
        body.caption,
        recent_captions=recent_captions,
        expected_district=expected_district,
        similarity_block=cfg.caption_similarity_block,
        similarity_warn=cfg.caption_similarity_warn,
    )
    return asdict(result)
