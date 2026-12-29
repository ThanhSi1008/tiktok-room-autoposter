"""Exact SHA-256 and perceptual keyframe dHash duplicate detection."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from PIL import Image


def compute_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    hasher = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def compute_dhash_from_image(image: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit horizontal difference hash (16 hex characters)."""
    gray = image.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    bits = 0
    for row in range(hash_size):
        row_offset = row * (hash_size + 1)
        for col in range(hash_size):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    hex_len = (hash_size * hash_size) // 4
    return f"{bits:0{hex_len}x}"


def compute_dhash_from_path(image_path: Path, hash_size: int = 8) -> str:
    with Image.open(image_path) as img:
        return compute_dhash_from_image(img, hash_size=hash_size)


def hamming_distance(hex_a: str, hex_b: str) -> int:
    if not hex_a or not hex_b or len(hex_a) != len(hex_b):
        return max(len(hex_a or ""), len(hex_b or ""), 16) * 4
    try:
        return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
    except ValueError:
        return max(len(hex_a), len(hex_b), 16) * 4


def compare_keyframe_hashes(
    candidate_hashes: list[str],
    existing_hashes: list[str],
    hamming_threshold: int = 8,
) -> float:
    """Return fraction [0.0, 1.0] of candidate keyframes matching any keyframe in existing_hashes."""
    if not candidate_hashes or not existing_hashes:
        return 0.0
    matched = 0
    for cand in candidate_hashes:
        best = min(hamming_distance(cand, ref) for ref in existing_hashes)
        if best <= hamming_threshold:
            matched += 1
    return round(matched / len(candidate_hashes), 4)


@dataclass(frozen=True)
class ExistingVideoFingerprint:
    video_id: str
    room_code: str
    sha256_hash: str
    keyframe_dhashes: list[str]


@dataclass
class DuplicateMatch:
    matched_video_id: str
    matched_room_code: str
    match_type: str  # "EXACT_SHA256" | "PERCEPTUAL_KEYFRAME"
    similarity_ratio: float


@dataclass
class DuplicateCheckResult:
    status: str  # "PASS" | "WARN" | "BLOCK"
    max_similarity: float = 0.0
    matches: list[DuplicateMatch] = field(default_factory=list)


def check_duplicates(
    candidate_sha256: str,
    candidate_dhashes: list[str],
    existing_records: Iterable[ExistingVideoFingerprint],
    block_ratio: float = 0.70,
    warn_ratio: float = 0.40,
    hamming_threshold: int = 8,
    candidate_mirror_dhashes: list[str] | None = None,
) -> DuplicateCheckResult:
    matches: list[DuplicateMatch] = []
    max_sim = 0.0
    exact_hit = False

    for record in existing_records:
        if record.sha256_hash and record.sha256_hash == candidate_sha256:
            exact_hit = True
            max_sim = 1.0
            matches.append(
                DuplicateMatch(
                    matched_video_id=record.video_id,
                    matched_room_code=record.room_code,
                    match_type="EXACT_SHA256",
                    similarity_ratio=1.0,
                )
            )
            continue

        ratio = compare_keyframe_hashes(
            candidate_dhashes,
            record.keyframe_dhashes,
            hamming_threshold=hamming_threshold,
        )
        if candidate_mirror_dhashes:
            mirror_ratio = compare_keyframe_hashes(
                candidate_mirror_dhashes,
                record.keyframe_dhashes,
                hamming_threshold=hamming_threshold,
            )
            ratio = max(ratio, mirror_ratio)
        if ratio > max_sim:
            max_sim = ratio
        if ratio >= warn_ratio:
            matches.append(
                DuplicateMatch(
                    matched_video_id=record.video_id,
                    matched_room_code=record.room_code,
                    match_type="PERCEPTUAL_KEYFRAME",
                    similarity_ratio=ratio,
                )
            )

    matches.sort(key=lambda item: item.similarity_ratio, reverse=True)

    if exact_hit or max_sim >= block_ratio:
        status = "BLOCK"
    elif max_sim >= warn_ratio or not candidate_dhashes:
        status = "WARN"
    else:
        status = "PASS"

    return DuplicateCheckResult(status=status, max_similarity=max_sim, matches=matches)
