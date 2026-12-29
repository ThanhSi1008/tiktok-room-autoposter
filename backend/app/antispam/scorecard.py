"""Aggregated Anti-Spam Scorecard combining Media QA, Duplicate Guard, Room Cooldown, OCR, and Caption Lint."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from app.antispam.caption_linter import CaptionLintResult
from app.antispam.fingerprint import DuplicateCheckResult
from app.antispam.frame_ocr import FrameOCRResult
from app.antispam.media_inspector import MediaInspectionResult


@dataclass
class ScorecardCheck:
    code: str
    category: str  # "MEDIA" | "ORIGINALITY" | "COOLDOWN" | "OCR" | "CAPTION"
    severity: str  # "PASS" | "WARN" | "BLOCK"
    title: str
    detail: str
    fix_suggestion: str = ""


@dataclass
class AntiSpamScorecard:
    overall_status: str  # "PASS" | "WARN" | "BLOCK"
    score: int  # 0..100
    can_schedule: bool
    checks: list[ScorecardCheck] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def build_video_scorecard(
    media: MediaInspectionResult,
    duplicate: DuplicateCheckResult,
    ocr: FrameOCRResult,
    room_last_posted_at: datetime | None,
    room_cooldown_days: int,
    room_status: str = "AVAILABLE",
    min_duration_sec: float = 8.0,
    optimal_min_sec: float = 15.0,
    optimal_max_sec: float = 60.0,
    slideshow_block_ratio: float = 0.85,
    slideshow_warn_ratio: float = 0.70,
    max_creator_duration_sec: int | None = None,
    caption_lint: CaptionLintResult | None = None,
    now: datetime | None = None,
) -> AntiSpamScorecard:
    checks: list[ScorecardCheck] = []
    current_time = now or datetime.now(timezone.utc)

    # 1. Room availability & cooldown
    if room_status != "AVAILABLE":
        checks.append(
            ScorecardCheck(
                code="ROOM_ALREADY_RENTED",
                category="COOLDOWN",
                severity="BLOCK",
                title="Phòng đã đánh dấu cho thuê",
                detail="Không nên đăng video cho phòng đã hết để tránh bị người xem báo cáo tin ảo.",
                fix_suggestion="Chuyển trạng thái phòng sang AVAILABLE nếu phòng thực tế còn trống.",
            )
        )
    elif room_last_posted_at is not None:
        last_dt = (
            room_last_posted_at.replace(tzinfo=timezone.utc)
            if room_last_posted_at.tzinfo is None
            else room_last_posted_at
        )
        ends_at = last_dt + timedelta(days=room_cooldown_days)
        if ends_at > current_time:
            elapsed_days = max(0, (current_time - last_dt).days)
            remaining_days = max(1, math.ceil((ends_at - current_time).total_seconds() / 86400))
            checks.append(
                ScorecardCheck(
                    code="ROOM_COOLDOWN_ACTIVE",
                    category="COOLDOWN",
                    severity="WARN" if duplicate.status == "PASS" else "BLOCK",
                    title="Phòng đang trong thời gian giãn cách (Cooldown)",
                    detail=f"Phòng này mới đăng cách đây {elapsed_days} ngày (còn {remaining_days} ngày cooldown).",
                    fix_suggestion="Đợi hết cooldown hoặc đảm bảo video lần này quay góc hoàn toàn mới.",
                )
            )
        else:
            elapsed_days = max(0, (current_time - last_dt).days)
            checks.append(
                ScorecardCheck(
                    code="ROOM_COOLDOWN_OK",
                    category="COOLDOWN",
                    severity="PASS",
                    title="Cooldown phòng hợp lệ",
                    detail=f"Đã qua {elapsed_days} ngày kể từ lần đăng trước.",
                )
            )
    else:
        checks.append(
            ScorecardCheck(
                code="ROOM_FIRST_POST",
                category="COOLDOWN",
                severity="PASS",
                title="Phòng chưa từng đăng",
                detail="Nội dung mới cho mã phòng này.",
            )
        )

    inspection_incomplete = media.duration_sec <= 0 or len(media.keyframe_dhashes) < 2
    if inspection_incomplete:
        checks.append(
            ScorecardCheck(
                code="INSPECTION_INCOMPLETE",
                category="MEDIA",
                severity="BLOCK",
                title="Không thể phân tích đầy đủ video",
                detail=(
                    f"Dữ liệu kiểm tra không đủ (thời lượng={media.duration_sec}s, "
                    f"keyframes={len(media.keyframe_dhashes)})."
                ),
                fix_suggestion="Kiểm tra lại file video có bị hỏng, không có thời lượng, hoặc quá ngắn không.",
            )
        )

    # 2. Duplicate / Originality check
    if duplicate.status == "BLOCK" and duplicate.matches:
        top = duplicate.matches[0]
        checks.append(
            ScorecardCheck(
                code="DUPLICATE_VIDEO_BLOCK",
                category="ORIGINALITY",
                severity="BLOCK",
                title="Phát hiện video trùng lặp",
                detail=(
                    f"Trùng {int(top.similarity_ratio * 100)}% ({top.match_type}) "
                    f"với video của phòng {top.matched_room_code}."
                ),
                fix_suggestion="Quay footage mới hoàn toàn thay vì đăng lại hoặc xuất lại file cũ.",
            )
        )
    elif duplicate.status == "WARN" and duplicate.matches:
        top = duplicate.matches[0]
        checks.append(
            ScorecardCheck(
                code="SIMILAR_FOOTAGE_WARN",
                category="ORIGINALITY",
                severity="WARN",
                title="Có cảnh quay trùng với video cũ",
                detail=f"Khớp {int(top.similarity_ratio * 100)}% keyframe với phòng {top.matched_room_code}.",
                fix_suggestion="Nên thay cảnh mở đầu (3 giây đầu) và góc quay mới để tăng độ nguyên bản.",
            )
        )
    elif duplicate.status == "PASS" and not inspection_incomplete:
        checks.append(
            ScorecardCheck(
                code="ORIGINALITY_HASH_OK",
                category="ORIGINALITY",
                severity="PASS",
                title="Không trùng lặp video đã đăng",
                detail=f"Độ tương đồng cao nhất với kho cũ chỉ {int(duplicate.max_similarity * 100)}%.",
            )
        )
    elif not inspection_incomplete:
        checks.append(
            ScorecardCheck(
                code="ORIGINALITY_UNVERIFIED",
                category="ORIGINALITY",
                severity="WARN",
                title="Chưa thể xác minh đầy đủ độ nguyên bản",
                detail="Không có đủ keyframe hợp lệ để đối chiếu trùng lặp.",
                fix_suggestion="Thử tải lại file MP4/MOV chuẩn để trích xuất keyframe.",
            )
        )

    # 3. Media technical checks
    if media.duration_sec > 0:
        if media.duration_sec < min_duration_sec:
            checks.append(
                ScorecardCheck(
                    code="DURATION_TOO_SHORT",
                    category="MEDIA",
                    severity="BLOCK",
                    title="Video quá ngắn",
                    detail=f"Thời lượng {media.duration_sec}s (tối thiểu {min_duration_sec}s).",
                    fix_suggestion="Quay review tối thiểu 15–45 giây đủ góc phòng, bếp, nhà vệ sinh, cửa sổ.",
                )
            )
        elif max_creator_duration_sec and media.duration_sec > max_creator_duration_sec:
            checks.append(
                ScorecardCheck(
                    code="DURATION_EXCEEDS_CREATOR_LIMIT",
                    category="MEDIA",
                    severity="BLOCK",
                    title="Vượt giới hạn thời lượng của tài khoản TikTok",
                    detail=f"Video dài {media.duration_sec}s vượt mức {max_creator_duration_sec}s.",
                    fix_suggestion="Cắt gọn video về khoảng 25–55 giây.",
                )
            )
        elif not (optimal_min_sec <= media.duration_sec <= optimal_max_sec):
            checks.append(
                ScorecardCheck(
                    code="DURATION_SUBOPTIMAL",
                    category="MEDIA",
                    severity="WARN",
                    title="Thời lượng ngoài khung tối ưu",
                    detail=f"Thời lượng {media.duration_sec}s (khuyến nghị review phòng trọ: {int(optimal_min_sec)}–{int(optimal_max_sec)}s).",
                    fix_suggestion="Giữ nhịp quay gọn 20–50 giây để tối ưu tỷ lệ xem hết video.",
                )
            )
        else:
            checks.append(
                ScorecardCheck(
                    code="DURATION_OPTIMAL",
                    category="MEDIA",
                    severity="PASS",
                    title="Thời lượng tối ưu",
                    detail=f"{media.duration_sec}s nằm trong khung tối ưu cho review phòng trọ.",
                )
            )

    # Aspect ratio & resolution
    if media.width > 0 and media.height > 0:
        is_vertical = media.height > media.width
        if not is_vertical:
            checks.append(
                ScorecardCheck(
                    code="NON_VERTICAL_VIDEO",
                    category="MEDIA",
                    severity="WARN",
                    title="Video không phải khung dọc 9:16",
                    detail=f"Kích thước gốc {media.width}x{media.height}. FFmpeg sẽ thêm viền đen khi chuẩn hóa 1080x1920.",
                    fix_suggestion="Quay dọc điện thoại (9:16) để giữ tỷ lệ xem trọn màn hình trên TikTok.",
                )
            )
        elif media.width < 720 or media.height < 1280:
            checks.append(
                ScorecardCheck(
                    code="LOW_RESOLUTION_WARN",
                    category="MEDIA",
                    severity="WARN",
                    title="Độ phân giải thấp",
                    detail=f"Độ phân giải gốc {media.width}x{media.height} (< 720x1280).",
                    fix_suggestion="Nên quay Full HD 1080x1920 để tránh bị nén mờ.",
                )
            )
        else:
            checks.append(
                ScorecardCheck(
                    code="ASPECT_RATIO_OK",
                    category="MEDIA",
                    severity="PASS",
                    title="Khung hình dọc đạt chuẩn",
                    detail=f"Kích thước gốc {media.width}x{media.height} @ {media.fps}fps.",
                )
            )

    # Anti-slideshow motion check (only when inspection extracted valid keyframes)
    if not inspection_incomplete:
        if media.static_pair_ratio >= slideshow_block_ratio:
            checks.append(
                ScorecardCheck(
                    code="STATIC_SLIDESHOW_BLOCK",
                    category="ORIGINALITY",
                    severity="BLOCK",
                    title="Video gần như đứng yên (dấu hiệu slideshow ảnh tĩnh)",
                    detail=f"{int(media.static_pair_ratio * 100)}% cặp khung hình đứng yên (motion={media.avg_motion_score}).",
                    fix_suggestion="Dùng video quay cầm tay di chuyển thật trong phòng thay vì ghép ảnh tĩnh.",
                )
            )
        elif media.static_pair_ratio >= slideshow_warn_ratio:
            checks.append(
                ScorecardCheck(
                    code="LOW_MOTION_WARN",
                    category="ORIGINALITY",
                    severity="WARN",
                    title="Chuyển động khung hình thấp",
                    detail=f"{int(media.static_pair_ratio * 100)}% khung hình ít thay đổi (motion={media.avg_motion_score}).",
                    fix_suggestion="Cắt bỏ các đoạn dừng máy quá lâu để giữ nhịp xem.",
                )
            )
        else:
            checks.append(
                ScorecardCheck(
                    code="MOTION_NATURAL_OK",
                    category="ORIGINALITY",
                    severity="PASS",
                    title="Chuyển động quay thực tế tự nhiên",
                    detail=f"Điểm chuyển động {media.avg_motion_score} (tỷ lệ đứng hình {int(media.static_pair_ratio * 100)}%).",
                )
            )

    # Audio & metadata hygiene
    if not media.has_audio:
        checks.append(
            ScorecardCheck(
                code="NO_AUDIO_STREAM",
                category="MEDIA",
                severity="WARN",
                title="Video không có âm thanh",
                detail="Phù hợp nếu bạn đăng chế độ Inbox Draft để ghép nhạc trend trên TikTok App.",
                fix_suggestion="Thêm thuyết minh giọng thật (voiceover) hoặc ghép nhạc native trên TikTok.",
            )
        )

    if media.suspicious_metadata_tags:
        checks.append(
            ScorecardCheck(
                code="THIRD_PARTY_METADATA_CLEANED",
                category="MEDIA",
                severity="WARN",
                title="Phát hiện metadata ứng dụng thứ 3 trong file gốc",
                detail=f"Tìm thấy: {', '.join(media.suspicious_metadata_tags[:3])}. FFmpeg đã xóa sạch khi chuẩn hóa.",
                fix_suggestion="Đảm bảo không còn watermark logo hình ảnh trên khung hình video.",
            )
        )

    # 4. Frame OCR findings (when enabled)
    if ocr.enabled and ocr.available:
        if ocr.findings:
            for finding in ocr.findings:
                checks.append(
                    ScorecardCheck(
                        code=finding.code,
                        category="OCR",
                        severity=finding.severity,
                        title=f"Phát hiện rủi ro trên khung hình ({finding.frame_name})",
                        detail=f"Nội dung quét được: '{finding.matched_text}'.",
                        fix_suggestion="Xóa số điện thoại / Zalo / mã QR / watermark khỏi video gốc rồi tải lại.",
                    )
                )
        else:
            checks.append(
                ScorecardCheck(
                    code="FRAME_OCR_CLEAN",
                    category="OCR",
                    severity="PASS",
                    title="Khung hình sạch (OCR & QR)",
                    detail="Không phát hiện SĐT, chữ Zalo, watermark hay mã QR trên khung hình.",
                )
            )

    # 5. Optional Caption Lint integration
    if caption_lint is not None:
        if not caption_lint.issues:
            checks.append(
                ScorecardCheck(
                    code="CAPTION_CLEAN",
                    category="CAPTION",
                    severity="PASS",
                    title="Caption đạt chuẩn chống spam",
                    detail=f"{caption_lint.char_count} ký tự, {caption_lint.hashtag_count} hashtag, tương đồng bài cũ {int(caption_lint.max_similarity * 100)}%.",
                )
            )
        else:
            for issue in caption_lint.issues:
                checks.append(
                    ScorecardCheck(
                        code=issue.code,
                        category="CAPTION",
                        severity=issue.severity,
                        title=issue.code.replace("_", " ").title(),
                        detail=issue.message,
                        fix_suggestion=issue.fix_suggestion,
                    )
                )

    # Compute overall status & 0..100 score
    block_count = sum(1 for c in checks if c.severity == "BLOCK")
    warn_count = sum(1 for c in checks if c.severity == "WARN")
    score = max(0, 100 - block_count * 35 - warn_count * 10)

    if block_count > 0:
        overall = "BLOCK"
    elif warn_count > 0:
        overall = "WARN"
    else:
        overall = "PASS"

    return AntiSpamScorecard(
        overall_status=overall,
        score=score,
        can_schedule=(block_count == 0),
        checks=checks,
    )
