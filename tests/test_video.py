from qj.video import _dedupe_ocr_lines


def test_dedupe_ocr_lines_drops_repeated_subtitles_and_noise():
    seen = {}
    first = _dedupe_ocr_lines(["  字幕： 你好  ", "字幕：你好", "---"], 0.0, seen, 20.0)
    assert first == ["字幕： 你好"]

    second = _dedupe_ocr_lines(["字幕：你好", "新的一句"], 5.0, seen, 20.0)
    assert second == ["新的一句"]

    later = _dedupe_ocr_lines(["字幕：你好"], 25.0, seen, 20.0)
    assert later == ["字幕：你好"]
