from qj.chunk import Block, chunk_blocks, estimate_tokens


def test_estimate_tokens_chinese_and_english():
    assert estimate_tokens("本地知识库") >= 5
    assert estimate_tokens("hello world") >= 2


def test_chunk_respects_budget_and_produces_multiple_chunks():
    text = "\n\n".join(f"第{i}段。" + "这是测试内容，" * 30 for i in range(4))
    chunks = chunk_blocks([Block(text)], max_tokens=150, overlap_tokens=20)
    assert len(chunks) > 1
    assert all(chunk.tokens <= 300 for chunk in chunks)
    assert len({chunk.text for chunk in chunks}) == len(chunks)


def test_chunk_times_and_time_span_split():
    blocks = [
        Block("甲" * 80, heading="ASR", t_start=0.0, t_end=20.0),
        Block("乙" * 80, heading="ASR", t_start=70.0, t_end=90.0),
    ]
    chunks = chunk_blocks(
        blocks, max_tokens=1000, overlap_tokens=10, max_time_span=60.0
    )
    assert len(chunks) == 2
    assert chunks[0].t_start == 0.0 and chunks[0].t_end == 20.0
    assert chunks[1].t_start == 70.0 and chunks[1].t_end == 90.0


def test_chunk_groups_by_heading():
    blocks = [
        Block("甲" * 200, "标题一"),
        Block("乙" * 200, "标题二"),
    ]
    chunks = chunk_blocks(blocks, max_tokens=120, overlap_tokens=16)
    headings = {chunk.heading for chunk in chunks}
    assert headings == {"标题一", "标题二"}
    assert all(chunk.heading in ("标题一", "标题二") for chunk in chunks)
