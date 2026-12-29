"""Optional on-screen OCR & QR code scanner to catch burned-in phone numbers, Zalo, and watermarks."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.antispam.caption_linter import normalize_policy_text

PHONE_RE = re.compile(
    r"(?<!\d)"
    r"(?:\+?84[\s.\-_]*(?:\(?0\)?[\s.\-_]*)?|\(?(?:0|(?<![a-z])o)[\s.\-_]*)"
    r"[35789]"
    r"(?:[\s.\-_/)*(]*(?:\d|(?<![a-z])o(?![a-z]))){8}"
    r"(?!\d)",
    re.IGNORECASE,
)

CONTACT_BLOCK_RE = re.compile(
    r"(?:"
    r"(?<![a-z0-9])z[\s.\-_]*[a@][\s.\-_]*l[\s.\-_]*[o0](?![a-z])"
    r"|(?<![a-z0-9])z[\s.\-_]*l(?![a-z0-9])"
    r"|(?<![a-z0-9])zep\s*lao(?![a-z])"
    r"|(?<![a-z0-9])dep\s*lao(?![a-z])"
    r"|(?<![a-z0-9])facebook(?![a-z])"
    r"|(?<![a-z0-9])pho\s*bo(?![a-z])"
    r"|(?<![a-z0-9])f[\s.\-_]*b(?![a-z0-9])"
    r"|(?<![a-z0-9])telegram(?![a-z])"
    r"|(?<![a-z0-9])tele(?![a-z])"
    r"|(?<![a-z0-9])whatsapp(?![a-z])"
    r"|(?<![a-z0-9])viber(?![a-z])"
    r"|(?<![a-z0-9])messenger(?![a-z])"
    r"|(?<![a-z0-9])instagram(?![a-z])"
    r"|(?<![a-z0-9])i[\s.\-_]*g(?![a-z0-9])"
    r"|(?<![a-z0-9])s[\s.\-_]*d[\s.\-_]*t(?![a-z])"
    r"|sdt(?![a-z])"
    r")",
    re.IGNORECASE,
)

WATERMARK_WARN_RE = re.compile(
    r"(?<![a-z0-9])(capcut|douyin|tiktok|snaptik|ssstik|tikmate)(?![a-z0-9])",
    re.IGNORECASE,
)

_ocr_lock = threading.Lock()
_cached_ocr_cls: Any = None
_cached_ocr_instance: Any = None


def _get_ocr_instance(rapid_ocr_cls: Any) -> Any:
    global _cached_ocr_cls, _cached_ocr_instance
    if _cached_ocr_cls is rapid_ocr_cls and _cached_ocr_instance is not None:
        return _cached_ocr_instance
    with _ocr_lock:
        if _cached_ocr_cls is not rapid_ocr_cls or _cached_ocr_instance is None:
            _cached_ocr_instance = rapid_ocr_cls()
            _cached_ocr_cls = rapid_ocr_cls
        return _cached_ocr_instance


@dataclass
class FrameOCRFinding:
    frame_name: str
    code: str
    severity: str  # "WARN" | "BLOCK"
    matched_text: str


@dataclass
class FrameOCRResult:
    enabled: bool
    available: bool
    findings: list[FrameOCRFinding] = field(default_factory=list)
    note: str = ""


def scan_frames_for_policy_risks(
    frame_paths: list[Path],
    enabled: bool = False,
) -> FrameOCRResult:
    """Optionally run RapidOCR + OpenCV QR detector on extracted keyframes."""
    if not enabled:
        return FrameOCRResult(
            enabled=False,
            available=False,
            note="Frame OCR is disabled (set ENABLE_FRAME_OCR=true and install [ocr] extra to enable).",
        )

    try:
        import cv2  # type: ignore
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
    except ImportError:
        return FrameOCRResult(
            enabled=True,
            available=False,
            note="Optional OCR dependencies not installed. Run: pip install -e '.[ocr]'",
        )

    ocr = _get_ocr_instance(RapidOCR)
    qr_detector = cv2.QRCodeDetector()
    findings: list[FrameOCRFinding] = []

    for frame_path in frame_paths[:6]:
        if not frame_path.exists():
            continue
        img = cv2.imread(str(frame_path))
        if img is None:
            continue

        try:
            qr_data, _, _ = qr_detector.detectAndDecode(img)
        except Exception:
            qr_data = ""
        if qr_data:
            findings.append(
                FrameOCRFinding(
                    frame_name=frame_path.name,
                    code="QR_CODE_ON_FRAME",
                    severity="BLOCK",
                    matched_text=str(qr_data)[:60],
                )
            )

        ocr_result, _ = ocr(str(frame_path))
        if not ocr_result:
            continue

        combined_raw = " ".join(str(item[1]) for item in ocr_result if len(item) >= 2)
        normalized_text = normalize_policy_text(combined_raw, lowercase=True)

        phone_match = PHONE_RE.search(normalized_text)
        if phone_match:
            findings.append(
                FrameOCRFinding(
                    frame_name=frame_path.name,
                    code="PHONE_ON_FRAME",
                    severity="BLOCK",
                    matched_text=phone_match.group(0),
                )
            )

        contact_match = CONTACT_BLOCK_RE.search(normalized_text)
        if contact_match:
            findings.append(
                FrameOCRFinding(
                    frame_name=frame_path.name,
                    code="WATERMARK_OR_CONTACT_ON_FRAME",
                    severity="BLOCK",
                    matched_text=contact_match.group(0),
                )
            )
        else:
            wm_match = WATERMARK_WARN_RE.search(normalized_text)
            if wm_match:
                findings.append(
                    FrameOCRFinding(
                        frame_name=frame_path.name,
                        code="WATERMARK_OR_CONTACT_ON_FRAME",
                        severity="WARN",
                        matched_text=wm_match.group(0),
                    )
                )

    return FrameOCRResult(enabled=True, available=True, findings=findings)
