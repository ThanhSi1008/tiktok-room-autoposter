"""Tests for TikTok Content Posting API v2 byte-range chunk calculation."""

import pytest

from app.tiktok.chunking import MAX_FINAL_CHUNK_BYTES, MAX_TOTAL_CHUNKS, MAX_VIDEO_SIZE_BYTES, build_chunk_plan


@pytest.mark.parametrize(
    "size",
    [
        1_024,            # 1 KB (< 5 MB)
        4_999_999,        # 4.99 MB (< 5 MB)
        5_000_000,        # Exact 5 MB
        15_432_100,       # 15.4 MB
        64_000_000,       # Exact 64 MB single-chunk ceiling
    ],
)
def test_single_chunk_under_or_equal_64mb(size: int) -> None:
    plan = build_chunk_plan(size)
    assert plan.total_chunk_count == 1
    assert plan.chunk_size == size
    assert plan.ranges == ((0, size - 1),)
    assert plan.format_content_range(0) == f"bytes 0-{size - 1}/{size}"
    assert plan.chunk_length(0) == size


@pytest.mark.parametrize(
    "size,expected_chunks",
    [
        (64_000_001, 6),      # 64 MB + 1 byte -> 6 chunks, final = 14,000,001
        (100_000_123, 10),    # 10 chunks, final = 10,000,123
        (125_500_000, 12),    # 12 chunks, final = 15,500,000
        (500_000_000, 50),    # 500 MB
    ],
)
def test_multi_chunk_exact_byte_coverage(size: int, expected_chunks: int) -> None:
    plan = build_chunk_plan(size)
    assert plan.total_chunk_count == expected_chunks
    assert len(plan.ranges) == expected_chunks

    # Verify contiguous coverage with zero gaps or overlaps
    expected_start = 0
    total_len = 0
    for idx, (start, end) in enumerate(plan.ranges):
        assert start == expected_start
        assert end >= start
        length = plan.chunk_length(idx)
        total_len += length
        expected_start = end + 1

    assert expected_start == size
    assert total_len == size
    assert plan.chunk_length(expected_chunks - 1) <= MAX_FINAL_CHUNK_BYTES
    assert plan.format_content_range(0).startswith("bytes 0-")
    assert plan.format_content_range(expected_chunks - 1).endswith(f"-{size - 1}/{size}")


def test_invalid_video_size_raises() -> None:
    with pytest.raises(ValueError):
        build_chunk_plan(0)
    with pytest.raises(ValueError):
        build_chunk_plan(-10)
    with pytest.raises(ValueError):
        build_chunk_plan(MAX_VIDEO_SIZE_BYTES + 1)


def test_max_4gb_video_uses_valid_chunk_count() -> None:
    plan = build_chunk_plan(MAX_VIDEO_SIZE_BYTES)
    assert 1 <= plan.total_chunk_count <= MAX_TOTAL_CHUNKS
    assert plan.ranges[0][0] == 0
    assert plan.ranges[-1][1] == MAX_VIDEO_SIZE_BYTES - 1
    assert plan.chunk_length(plan.total_chunk_count - 1) <= MAX_FINAL_CHUNK_BYTES
