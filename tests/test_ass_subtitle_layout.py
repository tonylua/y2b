import math
import re

from src.utils.subtitle import (
    _chunk_cue,
    _max_chars_per_chunk,
    _split_proportional,
    build_ass_from_srt,
)


def _limits(width, height):
    cn_size = max(18, int(round(height * 0.042)))
    en_size = max(14, int(round(height * 0.030)))
    return (
        _max_chars_per_chunk(width, en_size, False),
        _max_chars_per_chunk(width, cn_size, True),
        en_size,
        cn_size,
    )


def test_line_width_fits_inside_margins():
    for width, height in [(1920, 1080), (1280, 720), (3840, 2160), (640, 360)]:
        max_en, max_cn, en_size, cn_size = _limits(width, height)
        available = width * 0.9  # MarginL/MarginR 各 5%
        assert max_en * en_size * 0.55 <= available
        assert max_cn * cn_size <= available


def test_long_english_is_split_within_limits():
    en = (
        "This is a very long English sentence that describes something in great "
        "detail and might overflow the video width if we do not split it properly"
    )
    cn = "这是一个很长的英文句子，它可能超出视频宽度范围，需要正确切分并同步显示"
    max_en, max_cn, _, _ = _limits(1920, 1080)
    chunks = _chunk_cue(en, cn, max_en, max_cn)

    assert len(chunks) >= math.ceil(len(en) / max_en)
    assert len(chunks) >= math.ceil(len(cn) / max_cn)
    for e, c, _ in chunks:
        assert len(e) <= max_en
        assert len(c) <= max_cn
    assert " ".join(e for e, _, _ in chunks).split() == en.split()
    assert "".join(c for _, c, _ in chunks) == cn.replace(" ", "")


def test_short_cue_is_not_split():
    chunks = _chunk_cue("Hello world", "你好世界", 80, 32)
    assert chunks == [("Hello world", "你好世界", max(1.0, 11 + 4 * 1.6))]


def test_unbreakable_long_token_is_still_capped():
    url = "https://example.com/" + "a" * 200
    parts = _split_proportional(url, 1, max_len=40)
    assert all(len(p) <= 40 for p in parts)
    assert "".join(parts) == url


def test_boundary_search_does_not_overshoot_limit():
    text = "a" * 30 + " " + "b" * 30
    parts = _split_proportional(text, 2, max_len=31)
    assert all(len(p) <= 31 for p in parts)
    assert "".join(parts).replace(" ", "") == text.replace(" ", "")


def test_build_ass_long_bilingual_has_two_lines_and_no_forced_no_wrap(tmp_path):
    srt = tmp_path / "long.en_cn.srt"
    srt.write_text(
        "1\n"
        "00:00:00,000 --> 00:00:20,000\n"
        "This is a very long English sentence that describes something in great detail and might overflow the video width\n"
        "这是一个很长的英文句子，它可能超出视频宽度范围，需要正确切分并同步显示\n",
        encoding="utf-8",
    )
    ass = tmp_path / "long.ass"
    build_ass_from_srt(str(srt), str(ass), 1920, 1080)
    content = ass.read_text(encoding="utf-8")
    dialogues = [ln for ln in content.splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogues) >= 2
    assert "\\q2" not in content

    max_en, max_cn, _, _ = _limits(1920, 1080)
    for d in dialogues:
        text = d.split(",", 9)[9]
        visible = re.sub(r"\{[^}]*\}", "", text).split("\\N")
        assert len(visible) <= 2
        assert len(visible[0]) <= max_en
        assert len(visible[1]) <= max_cn


def test_build_ass_english_only(tmp_path):
    srt = tmp_path / "en.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nHello world\n",
        encoding="utf-8",
    )
    ass = tmp_path / "en.ass"
    build_ass_from_srt(str(srt), str(ass), 1280, 720)
    content = ass.read_text(encoding="utf-8")
    assert "Dialogue:" in content
    assert "Hello world" in content
