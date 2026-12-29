"""Tests for Vietnamese rental-room anti-spam caption linter and 6-angle caption generator."""

import pytest

from app.antispam.caption_generator import REVIEW_ANGLES, RoomFacts, generate_offline_caption
from app.antispam.caption_linter import caption_similarity, lint_caption


@pytest.mark.parametrize(
    "bad_caption,expected_code",
    [
        ("Phòng đẹp Bình Thạnh giá 4tr, gọi 0901234567 xem ngay #phongtro #reviewphongtro", "PHONE_NUMBER_DETECTED"),
        ("Liên hệ 0901.234.567 để giữ phòng nha #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        ("Số của mình O912 345 678 nha #phongtro #q7", "PHONE_NUMBER_DETECTED"),
        ("Nhắn số không chín một hai ba bốn năm sáu bảy tám #phongtro #q7", "OBFUSCATED_PHONE_DETECTED"),
        ("Inbox Zalo mình gửi vị trí phòng Bình Thạnh nhé #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        ("Nhắn dép lào hoặc phở bò để xem phòng đẹp #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        ("Xem chi tiết tại https://linktr.ee/phongtro123 #phongtro #binhthanh", "EXTERNAL_LINK_DETECTED"),
        ("Phòng đẹp quá trời, chuyển khoản cọc gấp kẻo mất #phongtro #binhthanh", "AGGRESSIVE_SCAM_ADJACENT_CTA"),
        (
            "Review phòng studio #a #b #c #d #e #f #g #h #i #j #k",
            "HASHTAG_STUFFING_BLOCK",
        ),
        (
            "CHO THUÊ PHÒNG TRỌ SIÊU ĐẸP GIÁ RẺ BẤT NGỜ TẠI QUẬN BÌNH THẠNH NGAY HÔM NAY #phongtro #binhthanh",
            "EXCESSIVE_CAPS_BLOCK",
        ),
    ],
)
def test_linter_blocks_spam_and_policy_violations(bad_caption: str, expected_code: str) -> None:
    result = lint_caption(bad_caption, expected_district="Quận Bình Thạnh")
    assert result.status == "BLOCK"
    codes = {issue.code for issue in result.issues}
    assert expected_code in codes


def test_linter_blocks_repetitive_captions() -> None:
    past = [
        "Đi xem thực tế căn studio 28m2 ở Bình Thạnh tầm 4.5 triệu. Ban công thoáng gió, bếp tách riêng. Nhắn tin TikTok để mình gửi thêm góc quay nhé. #reviewphongtro #phongtrobinhthanh #phongtrostudio"
    ]
    near_copy = (
        "Đi xem thực tế căn studio 28m2 ở Bình Thạnh tầm 4.6 triệu. Ban công thoáng gió, bếp tách riêng. "
        "Nhắn tin TikTok để mình gửi thêm góc quay nhé. #reviewphongtro #phongtrobinhthanh #phongtrostudio"
    )
    assert caption_similarity(past[0], near_copy) >= 0.70
    result = lint_caption(near_copy, recent_captions=past, expected_district="Quận Bình Thạnh")
    assert result.status == "BLOCK"
    assert any(i.code == "CAPTION_TOO_SIMILAR_BLOCK" for i in result.issues)


def test_all_six_offline_angles_pass_linter_cleanly() -> None:
    facts = RoomFacts(
        room_code="BT-101",
        district="Quận Bình Thạnh",
        ward="Phường 25",
        room_type="studio",
        price_vnd=4_800_000,
        area_m2=28,
        amenities=["máy lạnh", "tủ lạnh", "ban công riêng"],
        pros_text="ban công đón nắng sáng, giờ giấc tự do không chung chủ",
        cons_text="hẻm vào hơi hẹp một đoạn tầm 30m",
    )
    for angle in REVIEW_ANGLES:
        gen = generate_offline_caption(facts, angle=angle)
        lint = lint_caption(gen.caption, expected_district=facts.district)
        assert lint.status == "PASS", f"Angle {angle} failed with issues: {lint.issues}"
        assert 3 <= lint.hashtag_count <= 5


@pytest.mark.parametrize(
    "adversarial_caption,expected_code",
    [
        # Zero-width & soft-hyphen obfuscation inside phone number
        ("Phòng Bình Thạnh 4tr, gọi 090\u200b123\u200d4567 xem ngay #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        ("Liên hệ 0\ufeff901\u00ad234\u200c567 để giữ phòng #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        # Fullwidth digits & letters
        ("Phòng đẹp gọi ０９０１２３４５６７ nhé #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        ("Nhắn Ｚａｌｏ hoặc 𝐙𝐚𝐥𝐨 để lấy định vị phòng #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        # Cyrillic homoglyphs ('а', 'о', 'е', 'с')
        ("Nhắn z\u0430l\u043e mình gửi clip phòng Bình Thạnh #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        ("Tìm mình trên f\u0430\u0441\u0435b\u043e\u043ek nha #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        # Alternate Vietnamese phone formats: bare 84, parenthesized, middle 'O'
        ("Gọi 84901234567 để hẹn xem phòng Bình Thạnh #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        ("Liên hệ (090) 123-4567 xem phòng trực tiếp #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        ("Số mình O9O1 234 567 nhé mọi người #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        # Telex-style number words
        ("Gọi khong chins mot hai ba bon nam sau bay tam nha #phongtro #binhthanh", "OBFUSCATED_PHONE_DETECTED"),
        # Punctuation-split contacts & scam CTAs & bare domains
        ("Nhắn z.a.l.o hoặc z@lo mình nha #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        ("Nhắn sđt để giữ phòng đẹp Bình Thạnh #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        ("Nhắn sdt lấy địa chỉ phòng nhé #phongtro #binhthanh", "OFF_PLATFORM_SOLICITATION"),
        ("Phòng hot quá, ck cọc hoặc đặt cọc ngay kẻo hết #phongtro #binhthanh", "AGGRESSIVE_SCAM_ADJACENT_CTA"),
        ("Xem phòng tại beacons.ai/phongtro hoặc t.me/phongtro #phongtro #binhthanh", "EXTERNAL_LINK_DETECTED"),
        ("Xem full album trên fb.me/phongtrobinhthanh nhé #phongtro #binhthanh", "EXTERNAL_LINK_DETECTED"),
        ("Danh sách phòng trống tại phongtrobinhthanh.vn nha #phongtro #binhthanh", "EXTERNAL_LINK_DETECTED"),
    ],
)
def test_linter_blocks_adversarial_obfuscations(adversarial_caption: str, expected_code: str) -> None:
    result = lint_caption(adversarial_caption, expected_district="Quận Bình Thạnh")
    assert result.status == "BLOCK"
    codes = {issue.code for issue in result.issues}
    assert expected_code in codes


@pytest.mark.parametrize(
    "clean_caption,district",
    [
        (
            "Đi xem thực tế phòng studio 28.5m2 ở Q.7 TP.HCM giá 4.500.000 đ, ban công thoáng.Bạn nào cần thêm góc quay nhắn tin TikTok nhé. #reviewphongtro #phongtroq7 #phongtrostudio",
            "Quận 7",
        ),
        (
            "Review căn duplex ở TP. Thủ Đức tầm 4.7 triệu, gần tuyến metro đi lại tiện. Nhắn tin TikTok để mình gửi thêm chi tiết. #reviewphongtro #phongtrothuduc #phongtroduplex",
            "TP. Thủ Đức",
        ),
    ],
)
def test_linter_avoids_false_positives_on_prices_areas_and_sentences(clean_caption: str, district: str) -> None:
    result = lint_caption(clean_caption, expected_district=district)
    assert result.status == "PASS", f"Unexpected issues: {result.issues}"


def test_district_7_does_not_false_match_price_digit() -> None:
    # "4.7 triệu" contains "7" but does NOT mention Quận 7
    caption = (
        "Đi xem thực tế phòng studio 28m2 tầm 4.7 triệu, cửa sổ thoáng mát và sạch sẽ. "
        "Nhắn tin TikTok cho mình nhé. #reviewphongtro #phongtrostudio #timphongtro"
    )
    result = lint_caption(caption, expected_district="Quận 7")
    codes = {issue.code for issue in result.issues}
    assert "MISSING_DISTRICT_SEO_WARN" in codes


def test_zero_width_chars_cannot_defeat_similarity_check() -> None:
    past = [
        "Đi xem thực tế căn studio 28m2 ở Bình Thạnh tầm 4.5 triệu. Ban công thoáng gió, bếp tách riêng. #reviewphongtro #phongtrobinhthanh #phongtrostudio"
    ]
    zw_copy = (
        "Đi\u200b xem\u200c thực\u200d tế\ufeff căn studio 28m2 ở Bình Thạnh tầm 4.5 triệu. "
        "Ban công thoáng gió, bếp tách riêng. #reviewphongtro #phongtrobinhthanh #phongtrostudio"
    )
    assert caption_similarity(past[0], zw_copy) == 1.0
    result = lint_caption(zw_copy, recent_captions=past, expected_district="Quận Bình Thạnh")
    assert result.status == "BLOCK"
    assert any(i.code == "CAPTION_TOO_SIMILAR_BLOCK" for i in result.issues)


def test_numeric_district_hashtag_and_angle_retry_on_recent_captions() -> None:
    facts = RoomFacts(
        room_code="Q7-10",
        district="Quận 7",
        ward="Phường Tân Phong",
        room_type="studio",
        price_vnd=4_700_000,
        area_m2=26,
        amenities=["máy lạnh", "tủ lạnh"],
        pros_text="ban công thoáng, hẻm an ninh",
        cons_text="không có thang máy",
    )
    first = generate_offline_caption(facts, angle="HONEST_PROS_CONS")
    assert "#phongtroq7" in first.hashtags
    assert "#thuephongq7" in first.hashtags
    assert "#phongtro7" not in first.hashtags

    # When recent_captions matches HONEST_PROS_CONS, unforced generation rotates to another passing angle
    second = generate_offline_caption(
        facts,
        angle=None,
        recent_angles=["HONEST_PROS_CONS"],
        recent_captions=[first.caption],
    )
    assert second.angle != "HONEST_PROS_CONS"
    lint = lint_caption(second.caption, recent_captions=[first.caption], expected_district=facts.district)
    assert lint.status != "BLOCK"


@pytest.mark.asyncio
async def test_llm_caption_strips_fences_and_falls_back_on_policy_violation(monkeypatch) -> None:
    import httpx
    import respx
    from app.antispam.caption_generator import generate_caption_with_optional_llm

    facts = RoomFacts(
        room_code="BT-202",
        district="Quận Bình Thạnh",
        ward="Phường 19",
        room_type="duplex",
        price_vnd=5_200_000,
        area_m2=30,
        amenities=["máy lạnh", "máy giặt"],
        pros_text="gác cao đứng thẳng, cửa sổ lớn",
        cons_text="gửi xe máy bên ngoài",
    )

    # 1. LLM returns markdown-fenced clean caption without hashtags -> fences stripped & hashtags restored
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://llm.example.test/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "```markdown\nGhé xem căn duplex 30m2 ở Bình Thạnh tầm 5.2 triệu, gác cao thoáng mát. Nhắn tin TikTok để mình gửi thêm góc quay nhé.\n```"
                            }
                        }
                    ]
                },
            )
        )
        res_ok = await generate_caption_with_optional_llm(
            facts=facts,
            llm_api_base_url="https://llm.example.test/v1",
            llm_api_key="sk-test",
            llm_model="gpt-test",
        )
    assert res_ok.used_llm is True
    assert "```" not in res_ok.caption
    assert len(res_ok.hashtags) >= 3

    # 2. LLM hallucinates a phone number -> falls back to clean offline draft (used_llm=False)
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://llm.example.test/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "Phòng đẹp Bình Thạnh 5.2 triệu gọi ngay 0901234567 #reviewphongtro #phongtrobinhthanh #phongtroduplex"
                            }
                        }
                    ]
                },
            )
        )
        res_fallback = await generate_caption_with_optional_llm(
            facts=facts,
            llm_api_base_url="https://llm.example.test/v1",
            llm_api_key="sk-test",
            llm_model="gpt-test",
        )
    assert res_fallback.used_llm is False
    assert lint_caption(res_fallback.caption, expected_district=facts.district).status == "PASS"


@pytest.mark.parametrize(
    "bad_caption,expected_code",
    [
        # Keycap emoji digits
        ("Phòng Bình Thạnh 4tr gọi 0\ufe0f\u20e39\ufe0f\u20e30\ufe0f\u20e31\ufe0f\u20e32\ufe0f\u20e33\ufe0f\u20e34\ufe0f\u20e35\ufe0f\u20e36\ufe0f\u20e37\ufe0f\u20e3 nha #phongtro #binhthanh", "PHONE_NUMBER_DETECTED"),
        # Telex words: mots / moots / khoong
        ("Nhắn số khoong chins khong mots hai ba bons nams sau bay nha #phongtro #binhthanh", "OBFUSCATED_PHONE_DETECTED"),
        # Cyrillic-homoglyph bare domains
        ("Xem phòng trên fb.m\u0435/phongtro123 nha #phongtro #binhthanh", "EXTERNAL_LINK_DETECTED"),
        ("Danh sách phòng tại phongtrodep.\u0441om nhé #phongtro #binhthanh", "EXTERNAL_LINK_DETECTED"),
    ],
)
def test_linter_blocks_keycap_telex_and_homoglyph_domains(bad_caption: str, expected_code: str) -> None:
    result = lint_caption(bad_caption, expected_district="Quận Bình Thạnh")
    assert result.status == "BLOCK"
    codes = {issue.code for issue in result.issues}
    assert expected_code in codes


@pytest.mark.parametrize(
    "vietnamese_typo_caption",
    [
        "Đi xem phòng studio 28m2 ở Bình Thạnh giá 4.5 triệu, cửa sổ rất đẹp.có ban công thoáng mát, nhắn tin TikTok nhé. #reviewphongtro #phongtrobinhthanh #phongtrostudio",
        "Review căn phòng gần chợ Bình Thạnh tầm 4 triệu, chủ nhà.mẹ mình quen nên giờ giấc tự do, nhắn tin TikTok nha. #reviewphongtro #phongtrobinhthanh #phongtrostudio",
        "Phòng gác xép ở Bình Thạnh giá 3.8 triệu, thiết kế phòng.bé nhưng gọn gàng sạch sẽ, nhắn tin TikTok xem thêm. #reviewphongtro #phongtrobinhthanh #phongtrostudio",
    ],
)
def test_linter_does_not_false_positive_missing_space_vietnamese_sentences(vietnamese_typo_caption: str) -> None:
    result = lint_caption(vietnamese_typo_caption, expected_district="Quận Bình Thạnh")
    assert result.status == "PASS", f"False positive issues: {result.issues}"
    assert not any(i.code == "EXTERNAL_LINK_DETECTED" for i in result.issues)
