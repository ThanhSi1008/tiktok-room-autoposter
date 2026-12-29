"""Vietnamese rental-room anti-spam caption linter and n-gram similarity detector."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable


@dataclass
class LintIssue:
    code: str
    severity: str  # "WARN" | "BLOCK"
    message: str
    matched_text: str = ""
    fix_suggestion: str = ""


@dataclass
class CaptionLintResult:
    status: str  # "PASS" | "WARN" | "BLOCK"
    hashtag_count: int
    char_count: int
    max_similarity: float
    most_similar_caption: str = ""
    issues: list[LintIssue] = field(default_factory=list)


VIETNAMESE_ACCENT_MAP = str.maketrans(
    "àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
    "ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ",
    "aaaaaaaaaaaaaaaaaeeeeeeeeeeeiiiiiooooooooooooooooouuuuuuuuuuuyyyyyd"
    "AAAAAAAAAAAAAAAAAEEEEEEEEEEEIIIIIOOOOOOOOOOOOOOOOOUUUUUUUUUUUYYYYYD",
)

HOMOGLYPH_MAP = str.maketrans(
    {
        # Cyrillic confusables
        "а": "a",
        "е": "e",
        "ё": "e",
        "і": "i",
        "ї": "i",
        "о": "o",
        "р": "p",
        "с": "c",
        "х": "x",
        "у": "y",
        "к": "k",
        "м": "m",
        "т": "t",
        "н": "h",
        "в": "b",
        "А": "A",
        "В": "B",
        "Е": "E",
        "Ё": "E",
        "І": "I",
        "Ї": "I",
        "К": "K",
        "М": "M",
        "Н": "H",
        "О": "O",
        "Р": "P",
        "С": "C",
        "Т": "T",
        "Х": "X",
        "У": "Y",
        # Greek confusables
        "α": "a",
        "β": "b",
        "ε": "e",
        "ζ": "z",
        "η": "n",
        "ι": "i",
        "κ": "k",
        "μ": "m",
        "ν": "v",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "υ": "u",
        "χ": "x",
        "Α": "A",
        "Β": "B",
        "Ε": "E",
        "Ζ": "Z",
        "Η": "H",
        "Ι": "I",
        "Κ": "K",
        "Μ": "M",
        "Ν": "N",
        "Ο": "O",
        "Ρ": "P",
        "Τ": "T",
        "Υ": "Y",
        "Χ": "X",
    }
)

_EXPLICIT_INVISIBLE_CHARS = frozenset(
    "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad\ufe0e\ufe0f\u20e3"
)


def strip_invisible_chars(text: str) -> str:
    return "".join(
        ch
        for ch in text
        if ch not in _EXPLICIT_INVISIBLE_CHARS and unicodedata.category(ch) != "Cf"
    )


def strip_vietnamese_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text)
    return normalized.translate(VIETNAMESE_ACCENT_MAP)


def normalize_policy_text(text: str, lowercase: bool = True) -> str:
    """Apply NFKC, invisible char stripping, homoglyph folding, and Vietnamese accent stripping."""
    nfkc = unicodedata.normalize("NFKC", text or "")
    cleaned = strip_invisible_chars(nfkc).translate(HOMOGLYPH_MAP)
    ascii_text = strip_vietnamese_accents(cleaned)
    return ascii_text.lower() if lowercase else ascii_text


_NUM_WORD = (
    r"(?:khong|khoong|ko|k0|kh0ng|mot[js]?|moot[js]?|m0t|hai|ba|"
    r"bon[jgs]?|boon[jgs]?|tuw?|nams?|lam|saus?|bayr?|tams?|chins?|\d)"
)
_FIRST_NUM = r"(?:khong|khoong|ko|k0|kh0ng|0)"
_SECOND_NUM = r"(?:chins?|ba|tams?|bayr?|nams?|3|5|7|8|9)"
_NUM_SEP = r"[\s.,\-_/]+"

_TLDS = r"(?:com|vn|net|org|io|me|ly|ee|info|xyz|site|online|app|link|co|gl|be)"
BARE_DOMAIN_RE = re.compile(
    rf"(?<![a-zA-Z0-9.\u00C0-\u1EF9])(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{{0,61}}[a-zA-Z0-9])?\.)+"
    rf"{_TLDS}(?:/[^\s]*)?(?![a-zA-Z0-9\u00C0-\u1EF9])",
    re.IGNORECASE,
)


# Hard-block patterns checked on normalized accent-stripped lowercase text
HARD_BLOCK_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    (
        re.compile(
            r"(?<!\d)"
            r"(?:\+?84[\s.\-_]*(?:\(?0\)?[\s.\-_]*)?|\(?(?:0|(?<![a-z])o)[\s.\-_]*)"
            r"[35789]"
            r"(?:[\s.\-_/)*(]*(?:\d|(?<![a-z])o(?![a-z]))){8}"
            r"(?!\d)",
            re.IGNORECASE,
        ),
        "PHONE_NUMBER_DETECTED",
        "Phát hiện số điện thoại trong caption (rủi ro cao bị TikTok bóp reach hoặc gắn cờ spam).",
        "Xóa số điện thoại khỏi caption; dẫn người xem nhắn tin TikTok hoặc xem thông tin ở bio.",
    ),
    (
        re.compile(
            rf"\b{_FIRST_NUM}[\s.,\-_/]*{_SECOND_NUM}(?:{_NUM_SEP}{_NUM_WORD}){{3,}}\b",
            re.IGNORECASE,
        ),
        "OBFUSCATED_PHONE_DETECTED",
        "Phát hiện số điện thoại viết bằng chữ/lách ký tự.",
        "Xóa toàn bộ thông tin số điện thoại lách chữ; dùng CTA nhắn tin TikTok tự nhiên.",
    ),
    (
        re.compile(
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
        ),
        "OFF_PLATFORM_SOLICITATION",
        "Phát hiện từ khóa điều hướng ra nền tảng ngoài (Zalo/FB/Telegram).",
        "Thay bằng CTA nội nền tảng như 'nhắn tin TikTok' hoặc 'xem đầu trang (bio)'.",
    ),
    (
        re.compile(
            r"(?:https?://|www\.|(?<![a-z0-9])"
            r"(?:bit\.ly|tinyurl\.com|linktr\.ee|zalo\.me|t\.m\.?e|fb\.com|fb\.me|m\.me|"
            r"beacons\.ai|bio\.link|goo\.gl|forms\.gle|youtu\.be)"
            r"(?![a-z0-9]))",
            re.IGNORECASE,
        ),
        "EXTERNAL_LINK_DETECTED",
        "Phát hiện đường link ngoài trong caption.",
        "Gỡ link ngoài khỏi caption và đặt vào mục Liên kết trong hồ sơ (Bio).",
    ),
    (
        re.compile(
            r"\b(chuyen\s*khoan\s*coc|ck\s*coc|coc\s*gap|dat\s*coc\s*ngay|coc\s*giu\s*phong\s*ngay|chot\s*coc|goi\s*ngay\s*so|alo\s*ngay)\b",
            re.IGNORECASE,
        ),
        "AGGRESSIVE_SCAM_ADJACENT_CTA",
        "Cụm từ giục cọc/gọi ngay dễ kích hoạt bộ lọc phòng chống lừa đảo cho thuê.",
        "Đổi sang lời mời nhẹ nhàng như 'lưu video để cuối tuần đi xem phòng trực tiếp'.",
    ),
]

HASHTAG_RE = re.compile(r"#[\w\u00C0-\u1EF9]+", re.UNICODE)
EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u27BF"
    "]",
    flags=re.UNICODE,
)


def _normalize_body_for_similarity(caption: str) -> str:
    nfkc_clean = strip_invisible_chars(unicodedata.normalize("NFKC", caption or ""))
    no_tags = HASHTAG_RE.sub(" ", nfkc_clean)
    ascii_text = normalize_policy_text(no_tags, lowercase=True)
    cleaned = re.sub(r"[^a-z0-9\s]", " ", ascii_text)
    return re.sub(r"\s+", " ", cleaned).strip()


def _char_ngrams(text: str, n: int = 3) -> set[str]:
    if len(text) < n:
        return {text} if text else set()
    return {text[i : i + n] for i in range(len(text) - n + 1)}


def _word_bigrams(text: str) -> set[str]:
    words = text.split()
    if len(words) < 2:
        return set(words)
    return {f"{words[i]} {words[i + 1]}" for i in range(len(words) - 1)}


def caption_similarity(caption_a: str, caption_b: str) -> float:
    """Blended Jaccard similarity on normalized body (char 3-grams + word 2-grams)."""
    body_a = _normalize_body_for_similarity(caption_a)
    body_b = _normalize_body_for_similarity(caption_b)
    if not body_a or not body_b:
        return 0.0
    if body_a == body_b:
        return 1.0

    c_a, c_b = _char_ngrams(body_a, 3), _char_ngrams(body_b, 3)
    w_a, w_b = _word_bigrams(body_a), _word_bigrams(body_b)

    char_j = len(c_a & c_b) / max(1, len(c_a | c_b))
    word_j = len(w_a & w_b) / max(1, len(w_a | w_b))
    return round(0.55 * char_j + 0.45 * word_j, 4)


def lint_caption(
    caption: str,
    recent_captions: Iterable[str] = (),
    expected_district: str = "",
    similarity_block: float = 0.70,
    similarity_warn: float = 0.50,
) -> CaptionLintResult:
    """Lint Vietnamese rental room TikTok caption for policy risks, spam patterns, and repetition."""
    text = strip_invisible_chars(unicodedata.normalize("NFKC", caption or "")).strip()
    pre_accent_folded = text.translate(HOMOGLYPH_MAP)
    ascii_lower = strip_vietnamese_accents(pre_accent_folded).lower()
    issues: list[LintIssue] = []

    if not text:
        issues.append(
            LintIssue(
                code="EMPTY_CAPTION",
                severity="BLOCK",
                message="Caption đang trống.",
                fix_suggestion="Nhập mô tả review ngắn gọn (80–250 ký tự) kèm 3–5 hashtag khu vực.",
            )
        )
        return CaptionLintResult(
            status="BLOCK",
            hashtag_count=0,
            char_count=0,
            max_similarity=0.0,
            issues=issues,
        )

    # 1. Hard-block policy patterns
    seen_codes: set[str] = set()
    for pattern, code, message, fix in HARD_BLOCK_RULES:
        match = pattern.search(ascii_lower)
        if match:
            seen_codes.add(code)
            issues.append(
                LintIssue(
                    code=code,
                    severity="BLOCK",
                    message=message,
                    matched_text=match.group(0),
                    fix_suggestion=fix,
                )
            )

    if "EXTERNAL_LINK_DETECTED" not in seen_codes:
        bare_match = BARE_DOMAIN_RE.search(pre_accent_folded)
        if bare_match:
            issues.append(
                LintIssue(
                    code="EXTERNAL_LINK_DETECTED",
                    severity="BLOCK",
                    message="Phát hiện đường link ngoài trong caption.",
                    matched_text=bare_match.group(0),
                    fix_suggestion="Gỡ link ngoài khỏi caption và đặt vào mục Liên kết trong hồ sơ (Bio).",
                )
            )

    # 2. Hashtag hygiene (ideal 3..5)
    hashtags = HASHTAG_RE.findall(text)
    hashtag_count = len(hashtags)
    if hashtag_count > 10:
        issues.append(
            LintIssue(
                code="HASHTAG_STUFFING_BLOCK",
                severity="BLOCK",
                message=f"Nhồi nhét quá nhiều hashtag ({hashtag_count} hashtag; ngưỡng chặn > 10).",
                fix_suggestion="Giữ lại đúng 3–5 hashtag sát khu vực và loại phòng nhất.",
            )
        )
    elif hashtag_count > 6:
        issues.append(
            LintIssue(
                code="HASHTAG_EXCESSIVE_WARN",
                severity="WARN",
                message=f"Hơi nhiều hashtag ({hashtag_count} hashtag; khuyến nghị 3–5).",
                fix_suggestion="Rút gọn xuống 3–5 hashtag để tránh tín hiệu spam.",
            )
        )
    elif hashtag_count < 2:
        issues.append(
            LintIssue(
                code="HASHTAG_TOO_FEW_WARN",
                severity="WARN",
                message="Ít hashtag khu vực (khuyến nghị 3–5 hashtag cho TikTok Search SEO).",
                fix_suggestion="Bổ sung hashtag tên quận + #reviewphongtro.",
            )
        )

    # 3. Length, ALL CAPS, and emoji hygiene
    body_only = HASHTAG_RE.sub("", text).strip()
    letters = [ch for ch in body_only if ch.isalpha()]
    upper_ratio = (sum(1 for ch in letters if ch.isupper()) / len(letters)) if letters else 0.0
    if len(letters) >= 20 and upper_ratio > 0.60:
        issues.append(
            LintIssue(
                code="EXCESSIVE_CAPS_BLOCK",
                severity="BLOCK",
                message=f"Tỷ lệ chữ IN HOA quá cao ({int(upper_ratio * 100)}%).",
                fix_suggestion="Viết hoa tự nhiên đầu câu để tránh bị gắn cờ quảng cáo spam.",
            )
        )
    elif len(letters) >= 20 and upper_ratio > 0.35:
        issues.append(
            LintIssue(
                code="EXCESSIVE_CAPS_WARN",
                severity="WARN",
                message=f"Tỷ lệ chữ IN HOA cao ({int(upper_ratio * 100)}%).",
                fix_suggestion="Giảm viết hoa toàn bộ từ.",
            )
        )

    emoji_count = len(EMOJI_RE.findall(text))
    if emoji_count > 8:
        issues.append(
            LintIssue(
                code="EMOJI_SPAM_WARN",
                severity="WARN",
                message=f"Dùng quá nhiều emoji ({emoji_count}; khuyến nghị <= 4).",
                fix_suggestion="Giữ caption gọn gàng, tự nhiên như người đi xem phòng thật.",
            )
        )

    if len(body_only) < 30:
        issues.append(
            LintIssue(
                code="CAPTION_TOO_SHORT_WARN",
                severity="WARN",
                message="Nội dung mô tả hơi ngắn (< 30 ký tự), dễ thiếu từ khóa tìm kiếm địa phương.",
                fix_suggestion="Thêm ít nhất khu vực (quận), tầm giá và 1 điểm nổi bật thật của phòng.",
            )
        )
    elif len(text) > 1500:
        issues.append(
            LintIssue(
                code="CAPTION_TOO_LONG_WARN",
                severity="WARN",
                message="Caption quá dài (> 1500 ký tự).",
                fix_suggestion="Tóm gọn trong 100–350 ký tự để dễ đọc trên màn hình điện thoại.",
            )
        )

    # 4. Local SEO hint
    if expected_district:
        district_norm = normalize_policy_text(expected_district, lowercase=True).strip()
        district_core = re.sub(
            r"^(?:thanh\s+pho|tp\.?|quan|q\.?|huyen|thi\s+xa|tx\.?)\s*",
            "",
            district_norm,
        ).strip()
        district_compact = re.sub(r"\s+", "", district_core)
        district_found = False
        if district_core:
            if district_core.isdigit():
                district_found = bool(
                    re.search(
                        rf"(?:\b(?:quan|q\.?)\s*{re.escape(district_core)}\b|#\w*q?{re.escape(district_core)}\b)",
                        ascii_lower,
                    )
                )
            else:
                district_found = (district_core in ascii_lower) or (
                    bool(district_compact) and district_compact in ascii_lower
                )
        if district_core and not district_found:
            issues.append(
                LintIssue(
                    code="MISSING_DISTRICT_SEO_WARN",
                    severity="WARN",
                    message=f"Caption chưa nhắc tới khu vực '{expected_district}'.",
                    fix_suggestion=f"Nhắc tên khu vực '{expected_district}' hoặc hashtag tương ứng để lên TikTok Search.",
                )
            )

    # 5. Anti-repetition similarity guard against recent channel captions
    max_sim = 0.0
    most_similar = ""
    for prev in recent_captions:
        sim = caption_similarity(text, prev)
        if sim > max_sim:
            max_sim = sim
            most_similar = prev

    if max_sim >= similarity_block:
        issues.append(
            LintIssue(
                code="CAPTION_TOO_SIMILAR_BLOCK",
                severity="BLOCK",
                message=f"Caption giống bài đã đăng tới {int(max_sim * 100)}% (ngưỡng chặn {int(similarity_block * 100)}%).",
                matched_text=most_similar[:120],
                fix_suggestion="Đổi sang góc review khác (ưu/nhược điểm, ngân sách, hỏi đáp) để tránh spam mẫu lặp.",
            )
        )
    elif max_sim >= similarity_warn:
        issues.append(
            LintIssue(
                code="CAPTION_SIMILAR_WARN",
                severity="WARN",
                message=f"Caption khá giống bài cũ ({int(max_sim * 100)}%).",
                matched_text=most_similar[:120],
                fix_suggestion="Chỉnh lại câu mở đầu (hook) và điểm nhấn riêng của phòng này.",
            )
        )

    has_block = any(i.severity == "BLOCK" for i in issues)
    has_warn = any(i.severity == "WARN" for i in issues)
    status = "BLOCK" if has_block else ("WARN" if has_warn else "PASS")

    return CaptionLintResult(
        status=status,
        hashtag_count=hashtag_count,
        char_count=len(text),
        max_similarity=max_sim,
        most_similar_caption=most_similar,
        issues=issues,
    )
