"""문서 분할 단위 테스트 (DB·임베딩 불필요)."""

from __future__ import annotations

import pytest

from steam_mcp.chunking import pack_paragraphs, split, split_fixed, split_heading

DOC = """# 수집 명세

머리말 문단.

## 1. 요약

요약 본문.

### 하루 실행 순서

```text
# 코드 안의 샵은 제목이 아니다
00:00 매시
```

## 2. 빈 절

## 3. 가격

가격 본문.
"""


def test_heading_paths_and_code_fence() -> None:
    chunks = split_heading("docs/spec.md", DOC)
    paths = [c.heading_path for c in chunks]
    assert paths == [
        "docs/spec.md > 수집 명세",
        "docs/spec.md > 1. 요약",
        "docs/spec.md > 1. 요약 > 하루 실행 순서",
        "docs/spec.md > 3. 가격",
    ]
    # 본문 없는 '2. 빈 절'은 버리고, 코드 블록 안 '#' 줄은 같은 조각에 남는다
    assert "# 코드 안의 샵은 제목이 아니다" in chunks[2].content
    assert all(c.strategy == "heading" and c.source_path == "docs/spec.md" for c in chunks)


def test_bom_is_stripped() -> None:
    chunks = split("heading", "README.md", "﻿# 제목\n\n본문\n")
    assert chunks[0].heading_path == "README.md > 제목"


def test_long_section_resplit_by_paragraph() -> None:
    paras = [f"문단{i} " + "가" * 300 for i in range(10)]
    text = "## 긴 절\n\n" + "\n\n".join(paras)
    chunks = split_heading("a.md", text, max_chars=1000)
    assert len(chunks) > 1
    assert all(len(c.content) <= 1000 for c in chunks)
    assert all(c.heading_path == "a.md > 긴 절" for c in chunks)
    # 문단 경계에서 나뉘어 문단이 조각 사이에 쪼개지지 않는다
    joined = "\n\n".join(c.content for c in chunks)
    for p in paras:
        assert p in joined


def test_pack_paragraphs_hard_splits_oversized_paragraph() -> None:
    pieces = pack_paragraphs(["x" * 2500], max_chars=1000)
    assert [len(p) for p in pieces] == [1000, 1000, 500]


def test_fixed_window_overlap_and_heading() -> None:
    text = "## 가\n\n" + "a" * 500 + "\n\n## 나\n\n" + "b" * 500
    chunks = split_fixed("f.md", text, size=400, overlap=100)
    assert all(len(c.content) <= 400 for c in chunks)
    # 창이 300자씩 이동하므로 연속 조각은 100자 겹친다
    assert chunks[0].content[-100:] == chunks[1].content[:100]
    assert chunks[0].heading_path == "f.md > 가"
    assert chunks[-1].heading_path == "f.md > 나"
    # 끝까지 덮는다
    assert chunks[-1].content.endswith("b")


def test_fixed_rejects_bad_overlap() -> None:
    with pytest.raises(ValueError):
        split_fixed("f.md", "abc", size=10, overlap=10)


def test_unknown_strategy() -> None:
    with pytest.raises(ValueError):
        split("semantic", "a.md", "text")
