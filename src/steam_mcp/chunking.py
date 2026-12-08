"""마크다운 문서 분할 (DB·임베딩 없이 동작하는 순수 함수).

두 방식을 같은 테이블에 적재해 검색 품질을 비교한다 (docs/notes/stage3-contracts.md 1절).

- `heading`: `##`/`###` 제목 단위. `MAX_CHUNK_CHARS`보다 길면 문단(빈 줄) 단위로 다시 나눈다.
- `fixed`: 파일 전체를 `FIXED_SIZE`자 창으로 자르고 `FIXED_OVERLAP`자씩 겹친다.

길이는 모두 문자 수(len) 기준. 코드 블록(```) 안의 `#` 줄은 제목으로 보지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STRATEGIES = ("heading", "fixed")

# heading 방식 조각 최대 길이. 한국어 1,500자 ≈ 1,000~1,500 토큰(추정)으로
# gemini-embedding-001 입력 한도 2,048 토큰 안에 든다.
MAX_CHUNK_CHARS = 1500
# fixed 방식 창 크기·겹침. heading 조각 평균 길이와 비슷하게 맞춘다.
FIXED_SIZE = 800
FIXED_OVERLAP = 200

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Chunk:
    strategy: str
    source_path: str
    heading_path: str
    content: str


@dataclass
class _Section:
    titles: list[str]  # [h1, h2, h3] 중 있는 것
    lines: list[str]
    has_heading: bool = False  # 첫 줄이 제목 줄인지


def _heading_levels(lines: list[str]) -> list[tuple[int, str] | None]:
    """줄마다 (제목 수준, 제목) 또는 None. 코드 블록 안은 제목이 아니다."""
    result: list[tuple[int, str] | None] = []
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            result.append(None)
            continue
        m = None if in_fence else _HEADING_RE.match(line)
        result.append((len(m.group(1)), m.group(2).strip()) if m else None)
    return result


def heading_path(source_path: str, titles: list[str]) -> str:
    """`파일 > 제목 > 소제목` 형식. 파일은 steam_analysis 기준 경로."""
    return " > ".join([source_path, *titles])


def _sections(text: str) -> list[_Section]:
    lines = text.splitlines()
    levels = _heading_levels(lines)
    h1: str | None = None
    h2: str | None = None
    sections: list[_Section] = [_Section(titles=[], lines=[])]
    for line, level in zip(lines, levels, strict=True):
        if level is None:
            sections[-1].lines.append(line)
            continue
        depth, title = level
        if depth == 1:
            h1, h2 = title, None
            titles = [h1]
        elif depth == 2:
            h2 = title
            titles = [h2]
        else:
            titles = [t for t in (h2, title) if t]
        sections.append(_Section(titles=titles, lines=[line], has_heading=True))
    # 문서 첫 제목(# 제목) 앞뒤 머리말은 h1 제목 경로로
    for sec in sections:
        if not sec.titles and h1:
            sec.titles = [h1]
    return sections


def _paragraphs(lines: list[str]) -> list[str]:
    """빈 줄로 문단을 나눈다. 코드 블록 안의 빈 줄에서는 나누지 않는다."""
    paras: list[str] = []
    buf: list[str] = []
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        if not line.strip() and not in_fence:
            if buf:
                paras.append("\n".join(buf))
                buf = []
            continue
        buf.append(line)
    if buf:
        paras.append("\n".join(buf))
    return paras


def _hard_split(text: str, size: int) -> list[str]:
    """한 문단이 size보다 길 때 줄 단위로, 한 줄도 길면 글자 단위로 자른다."""
    pieces: list[str] = []
    buf = ""
    for line in text.split("\n"):
        while len(line) > size:
            if buf:
                pieces.append(buf)
                buf = ""
            pieces.append(line[:size])
            line = line[size:]
        candidate = f"{buf}\n{line}" if buf else line
        if len(candidate) > size:
            pieces.append(buf)
            buf = line
        else:
            buf = candidate
    if buf:
        pieces.append(buf)
    return pieces


def pack_paragraphs(paras: list[str], max_chars: int) -> list[str]:
    """문단을 순서대로 이어 붙여 max_chars 이하 조각들로 묶는다."""
    chunks: list[str] = []
    buf = ""
    for para in paras:
        parts = _hard_split(para, max_chars) if len(para) > max_chars else [para]
        for part in parts:
            candidate = f"{buf}\n\n{part}" if buf else part
            if len(candidate) > max_chars and buf:
                chunks.append(buf)
                buf = part
            else:
                buf = candidate
    if buf:
        chunks.append(buf)
    return chunks


def split_heading(source_path: str, text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    """`##`/`###` 제목 단위로 나눈다. 제목 줄만 있고 본문이 없는 구간은 버린다."""
    chunks: list[Chunk] = []
    for sec in _sections(text):
        body = sec.lines[1:] if sec.has_heading else sec.lines
        if not "\n".join(body).strip():
            continue
        path = heading_path(source_path, sec.titles)
        content = "\n".join(sec.lines).strip()
        if len(content) <= max_chars:
            pieces = [content]
        else:
            pieces = pack_paragraphs(_paragraphs(sec.lines), max_chars)
        chunks.extend(Chunk("heading", source_path, path, p) for p in pieces)
    return chunks


def split_fixed(
    source_path: str, text: str, size: int = FIXED_SIZE, overlap: int = FIXED_OVERLAP
) -> list[Chunk]:
    """고정 길이 창 + 겹침. heading_path는 조각 시작 위치 직전의 제목 경로."""
    if not 0 <= overlap < size:
        raise ValueError("overlap은 0 이상 size 미만이어야 합니다")
    text = text.strip()
    if not text:
        return []
    # 글자 위치 → 그 위치에서 유효한 제목 경로
    offsets: list[tuple[int, list[str]]] = []
    pos = 0
    for sec in _sections(text):
        offsets.append((pos, sec.titles))
        pos += (len("\n".join(sec.lines)) + 1) if sec.lines else 0

    def titles_at(index: int) -> list[str]:
        current: list[str] = []
        for start, titles in offsets:
            if start > index:
                break
            current = titles
        return current

    chunks: list[Chunk] = []
    step = size - overlap
    start = 0
    while True:
        piece = text[start : start + size].strip()
        if piece:
            path = heading_path(source_path, titles_at(start))
            chunks.append(Chunk("fixed", source_path, path, piece))
        if start + size >= len(text):
            break
        start += step
    return chunks


def split(strategy: str, source_path: str, text: str) -> list[Chunk]:
    # UTF-8 BOM이 있으면 첫 줄 `# 제목`이 제목으로 인식되지 않는다 (steam_analysis README.md)
    text = text.removeprefix("﻿")
    if strategy == "heading":
        return split_heading(source_path, text)
    if strategy == "fixed":
        return split_fixed(source_path, text)
    raise ValueError(f"strategy는 {STRATEGIES} 중 하나여야 합니다: {strategy!r}")
