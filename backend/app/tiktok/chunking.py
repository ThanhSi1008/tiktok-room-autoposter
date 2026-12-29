"""Exact TikTok Content Posting API v2 FILE_UPLOAD chunk planner."""

from __future__ import annotations

from dataclasses import dataclass

MIN_CHUNK_BYTES = 5 * 1_000_000          # 5 MB
DEFAULT_CHUNK_BYTES = 10 * 1_000_000     # 10 MB
MAX_CHUNK_BYTES = 64 * 1_000_000         # 64 MB
MAX_FINAL_CHUNK_BYTES = 128 * 1_000_000  # 128 MB
MAX_TOTAL_CHUNKS = 1000
MAX_VIDEO_SIZE_BYTES = 4 * 1_000_000_000  # 4 GB TikTok Content Posting API v2 ceiling


@dataclass(frozen=True)
class ChunkPlan:
    video_size: int
    chunk_size: int
    total_chunk_count: int
    ranges: tuple[tuple[int, int], ...]  # inclusive (first_byte, last_byte)

    def format_content_range(self, index: int) -> str:
        start, end = self.ranges[index]
        return f"bytes {start}-{end}/{self.video_size}"

    def chunk_length(self, index: int) -> int:
        start, end = self.ranges[index]
        return (end - start) + 1


def build_chunk_plan(video_size: int, preferred_chunk_size: int = DEFAULT_CHUNK_BYTES) -> ChunkPlan:
    """
    Build a TikTok-compliant byte-range plan:
    - Files <= 64 MB (including < 5 MB) upload as 1 single chunk (chunk_size == video_size).
    - Files > 64 MB and <= 4 GB use floor(video_size / chunk_size) chunks; final chunk absorbs trailing bytes (<= 128 MB).
    """
    if video_size <= 0:
        raise ValueError("video_size must be a positive integer")
    if video_size > MAX_VIDEO_SIZE_BYTES:
        raise ValueError(
            f"video_size={video_size} exceeds TikTok max video size ({MAX_VIDEO_SIZE_BYTES} bytes)"
        )

    if video_size <= MAX_CHUNK_BYTES:
        return ChunkPlan(
            video_size=video_size,
            chunk_size=video_size,
            total_chunk_count=1,
            ranges=((0, video_size - 1),),
        )

    chunk_size = max(MIN_CHUNK_BYTES, min(preferred_chunk_size, MAX_CHUNK_BYTES))
    # Guarantee total_chunk_count <= 1000 even for multi-GB videos
    if video_size // chunk_size > MAX_TOTAL_CHUNKS:
        chunk_size = MAX_CHUNK_BYTES

    total_chunks = video_size // chunk_size
    if total_chunks < 1 or total_chunks > MAX_TOTAL_CHUNKS:
        raise ValueError(f"Unsupported video_size={video_size}: computed {total_chunks} chunks")

    ranges: list[tuple[int, int]] = []
    for idx in range(total_chunks):
        start = idx * chunk_size
        end = (video_size - 1) if idx == total_chunks - 1 else (start + chunk_size - 1)
        ranges.append((start, end))

    final_len = (ranges[-1][1] - ranges[-1][0]) + 1
    if final_len > MAX_FINAL_CHUNK_BYTES:
        raise ValueError(f"Final chunk {final_len} exceeds TikTok 128 MB ceiling")

    return ChunkPlan(
        video_size=video_size,
        chunk_size=chunk_size,
        total_chunk_count=total_chunks,
        ranges=tuple(ranges),
    )
