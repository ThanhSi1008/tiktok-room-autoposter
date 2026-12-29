"""Natural Vietnamese rental-room review caption generator with 6 rotating angles and optional LLM polish."""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass

import httpx

from app.antispam.caption_linter import HASHTAG_RE, lint_caption, strip_vietnamese_accents

logger = logging.getLogger(__name__)
_rng = secrets.SystemRandom()

REVIEW_ANGLES = (
    "HONEST_PROS_CONS",
    "BUDGET_CHECK",
    "PERSONA_FIT",
    "LOCATION_COMMUTE",
    "DETAIL_WALKTHROUGH",
    "QA_ENGAGEMENT",
)

SAFE_CTAS = (
    "Cần xem thêm góc quay hoặc hỏi chi tiết giờ giấc thì nhắn tin TikTok cho mình nhé.",
    "Comment tên quận và mức ngân sách bạn đang tìm để mình lên clip review tiếp nhé.",
    "Thông tin chi tiết phòng mình để gọn ở đầu trang, bạn ghé xem thêm nhé.",
    "Lưu lại video này để cuối tuần tiện so sánh khi đi xem phòng trực tiếp nha.",
    "Nếu bạn cần tìm phòng quanh khu vực này cứ để lại bình luận tầm giá mình gợi ý thêm.",
)

ROOM_TYPE_LABELS = {
    "studio": "phòng studio",
    "duplex": "phòng duplex có gác",
    "1pn": "căn hộ 1 phòng ngủ",
    "bancong": "phòng có ban công",
    "cuaso": "phòng có cửa sổ lớn",
    "ktx": "ký túc xá / sleepbox",
}


@dataclass
class RoomFacts:
    room_code: str
    district: str
    ward: str
    room_type: str
    price_vnd: int
    area_m2: float
    amenities: list[str]
    pros_text: str
    cons_text: str


@dataclass
class GeneratedCaption:
    angle: str
    caption: str
    hashtags: list[str]
    used_llm: bool = False


def format_price_vn(price_vnd: int) -> str:
    if price_vnd >= 1_000_000:
        trieu = price_vnd / 1_000_000
        if trieu.is_integer():
            return f"{int(trieu)} triệu"
        return f"{trieu:.1f}".rstrip("0").rstrip(".") + " triệu"
    if price_vnd >= 1_000:
        return f"{price_vnd // 1000}k"
    return f"{price_vnd}đ"


def slugify_hashtag(text: str) -> str:
    ascii_text = strip_vietnamese_accents(text).lower()
    ascii_text = re.sub(r"\b(quan|huyen|phuong|thanh pho|tp)\b", "", ascii_text)
    compact = re.sub(r"[^a-z0-9]+", "", ascii_text)
    return compact


def build_local_hashtags(facts: RoomFacts) -> list[str]:
    """Build 4 high-relevance local SEO hashtags (never exceeding TikTok spam threshold)."""
    tags: list[str] = ["#reviewphongtro"]
    dist_slug = slugify_hashtag(facts.district)
    if dist_slug:
        if dist_slug.isdigit():
            tags.append(f"#phongtroq{dist_slug}")
            tags.append(f"#thuephongq{dist_slug}")
        else:
            tags.append(f"#phongtro{dist_slug}")
            tags.append(f"#thuephong{dist_slug}")

    type_tag_map = {
        "studio": "#phongtrostudio",
        "duplex": "#phongtroduplex",
        "1pn": "#canho1pn",
        "bancong": "#phongtrobancong",
        "cuaso": "#phongtrocuaso",
        "ktx": "#phongtrosinhvien",
    }
    type_tag = type_tag_map.get(facts.room_type.lower(), "#phongtrodep")
    if type_tag not in tags:
        tags.append(type_tag)

    # Deduplicate while keeping order, strictly 4 hashtags
    unique_tags = list(dict.fromkeys(tags))[:4]
    if len(unique_tags) < 3:
        unique_tags.append("#timphongtro")
    return unique_tags


def pick_next_angle(recent_angles: list[str]) -> str:
    """Choose a review angle that avoids repeating the most recent 2-3 posts."""
    recent_set = set(recent_angles[:3])
    candidates = [a for a in REVIEW_ANGLES if a not in recent_set]
    if not candidates:
        candidates = [a for a in REVIEW_ANGLES if a != (recent_angles[0] if recent_angles else "")]
    return _rng.choice(candidates)


def _render_offline_draft(facts: RoomFacts, chosen_angle: str) -> GeneratedCaption:
    price_str = format_price_vn(facts.price_vnd)
    type_label = ROOM_TYPE_LABELS.get(facts.room_type.lower(), "phòng trọ")
    location = f"{facts.ward}, {facts.district}" if facts.ward else facts.district
    area_str = f"{facts.area_m2:g}m2" if facts.area_m2 > 0 else ""
    amenities_preview = ", ".join(facts.amenities[:3]) if facts.amenities else "nội thất cơ bản"
    pros = facts.pros_text.strip() or f"có sẵn {amenities_preview}, ánh sáng tự nhiên ổn"
    cons = facts.cons_text.strip() or "cuối tuần khu này hơi đông xe một chút"
    cta = _rng.choice(SAFE_CTAS)

    if chosen_angle == "HONEST_PROS_CONS":
        body = (
            f"Đi xem thực tế căn {type_label} {area_str} ở {location} tầm {price_str}. "
            f"Điểm mình ưng nhất là {pros}. "
            f"Điểm trừ nhẹ để bạn cân nhắc trước khi đi xem: {cons}. "
            f"{cta}"
        )
    elif chosen_angle == "BUDGET_CHECK":
        body = (
            f"Ngân sách khoảng {price_str} ở {facts.district} hiện thuê được phòng ra sao? "
            f"Mình vừa quay trực tiếp căn {type_label} diện tích khoảng {area_str}, nổi bật với {pros}. "
            f"Bạn xem kỹ từng góc trong clip xem có hợp gu không nhé. {cta}"
        )
    elif chosen_angle == "PERSONA_FIT":
        body = (
            f"Gợi ý một căn {type_label} tại {location} ({price_str}) khá hợp cho người đi làm hoặc sinh viên ở 1–2 người. "
            f"Không gian khoảng {area_str}, sẵn {amenities_preview}; {pros}. "
            f"{cta}"
        )
    elif chosen_angle == "LOCATION_COMMUTE":
        body = (
            f"Review nhanh góc phòng khu {location} cho bạn nào ưu tiên tiện đi lại. "
            f"Phòng dạng {type_label} {area_str}, mức giá {price_str}, điểm cộng thực tế là {pros}. "
            f"Lưu ý nhỏ: {cons}. {cta}"
        )
    elif chosen_angle == "DETAIL_WALKTHROUGH":
        body = (
            f"Quay rõ từng góc căn {type_label} ở {facts.district} tầm {price_str} để bạn đỡ mất công đi xem nhầm. "
            f"Diện tích khoảng {area_str}, có {amenities_preview}. Thực tế ở đây {pros}. "
            f"{cta}"
        )
    else:  # QA_ENGAGEMENT
        body = (
            f"Tầm {price_str} ở {facts.district} thuê được căn {type_label} {area_str} như trong video theo bạn có ổn không? "
            f"Mình thấy ưu điểm là {pros}, còn nhược điểm nhỏ là {cons}. "
            f"{cta}"
        )

    body = re.sub(r"\s+", " ", body).strip()
    hashtags = build_local_hashtags(facts)
    full_caption = f"{body}\n\n{' '.join(hashtags)}"
    return GeneratedCaption(angle=chosen_angle, caption=full_caption, hashtags=hashtags, used_llm=False)


def generate_offline_caption(
    facts: RoomFacts,
    angle: str | None = None,
    recent_angles: list[str] | None = None,
    recent_captions: list[str] | None = None,
    similarity_warn: float = 0.50,
    similarity_block: float = 0.70,
) -> GeneratedCaption:
    forced = angle in REVIEW_ANGLES
    chosen_angle = angle if forced else pick_next_angle(recent_angles or [])
    initial = _render_offline_draft(facts, chosen_angle)

    if forced or not recent_captions:
        return initial

    recent_list = list(recent_captions)
    initial_lint = lint_caption(
        initial.caption,
        recent_captions=recent_list,
        expected_district=facts.district,
        similarity_block=similarity_block,
        similarity_warn=similarity_warn,
    )
    if initial_lint.status != "BLOCK" and initial_lint.max_similarity < similarity_warn:
        return initial

    candidates: list[tuple[GeneratedCaption, str, float]] = [
        (initial, initial_lint.status, initial_lint.max_similarity)
    ]
    recent_set = set((recent_angles or [])[:3])
    remaining = [a for a in REVIEW_ANGLES if a != chosen_angle]
    # Prefer angles not used recently
    remaining.sort(key=lambda a: (1 if a in recent_set else 0))

    for alt_angle in remaining:
        alt_draft = _render_offline_draft(facts, alt_angle)
        alt_lint = lint_caption(
            alt_draft.caption,
            recent_captions=recent_list,
            expected_district=facts.district,
            similarity_block=similarity_block,
            similarity_warn=similarity_warn,
        )
        candidates.append((alt_draft, alt_lint.status, alt_lint.max_similarity))

    passing = [item for item in candidates if item[1] != "BLOCK"]
    if passing:
        best = min(passing, key=lambda item: (item[2], 0 if item[1] == "PASS" else 1))
        return best[0]
    best = min(candidates, key=lambda item: item[2])
    return best[0]


def _strip_markdown_fences(text: str) -> str:
    cleaned = text.strip()
    fence_match = re.match(r"^```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?```\s*$", cleaned, re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", cleaned)
    cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    return cleaned.strip()


async def generate_caption_with_optional_llm(
    facts: RoomFacts,
    angle: str | None = None,
    recent_angles: list[str] | None = None,
    recent_captions: list[str] | None = None,
    llm_api_base_url: str = "",
    llm_api_key: str = "",
    llm_model: str = "",
    similarity_warn: float = 0.50,
    similarity_block: float = 0.70,
) -> GeneratedCaption:
    """Generate offline draft first; optionally polish via OpenAI-compatible LLM and always lint output."""
    draft = generate_offline_caption(
        facts,
        angle=angle,
        recent_angles=recent_angles,
        recent_captions=recent_captions,
        similarity_warn=similarity_warn,
        similarity_block=similarity_block,
    )
    if not (llm_api_base_url and llm_api_key and llm_model):
        return draft

    system_prompt = (
        "Bạn là người review phòng trọ chân thực trên TikTok Việt Nam. "
        "Hãy viết lại caption tự nhiên hơn (100-260 ký tự + giữ nguyên 3-4 hashtag ở cuối). "
        "TUYỆT ĐỐI KHÔNG chèn số điện thoại, Zalo, Facebook, link ngoài, lời giục chuyển khoản cọc, hay viết hoa toàn bộ."
    )
    user_prompt = (
        f"Góc review: {draft.angle}\n"
        f"Bản nháp gốc:\n{draft.caption}\n"
        "Hãy viết lại cho tự nhiên, đời thường như người đi xem phòng thật, giữ nguyên các thông số thật."
    )

    try:
        endpoint = llm_api_base_url.rstrip("/") + "/chat/completions"
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                endpoint,
                headers={"Authorization": f"Bearer {llm_api_key}"},
                json={
                    "model": llm_model,
                    "temperature": 0.75,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            raw_polished = resp.json()["choices"][0]["message"]["content"]

        polished = _strip_markdown_fences(raw_polished)
        existing_tags = HASHTAG_RE.findall(polished)
        if len(existing_tags) < 3:
            existing_lower = {t.lower() for t in existing_tags}
            missing = [t for t in draft.hashtags if t.lower() not in existing_lower]
            needed = missing[: max(0, 4 - len(existing_tags))]
            if needed:
                polished = f"{polished.rstrip()}\n\n{' '.join(needed)}"

        lint = lint_caption(
            polished,
            recent_captions=recent_captions or [],
            expected_district=facts.district,
            similarity_block=similarity_block,
            similarity_warn=similarity_warn,
        )
        if lint.status != "BLOCK":
            final_tags = HASHTAG_RE.findall(polished) or draft.hashtags
            return GeneratedCaption(
                angle=draft.angle,
                caption=polished,
                hashtags=final_tags,
                used_llm=True,
            )
        logger.warning("LLM caption rejected by policy linter; falling back to clean offline draft.")
    except Exception as exc:
        logger.warning("Optional LLM polish failed (%s); falling back to offline draft.", exc)

    return draft
