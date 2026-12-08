"""Gemini 임베딩 호출 (google-genai SDK).

모델은 환경 변수 `STEAM_AGENT_EMBED_MODEL`, 기본 `gemini-embedding-001`.
확인한 근거 (2026-12-08, 공식 문서 aistudio.google.com/docs/embeddings · pricing,
google-genai 3.8.0 소스):

- `gemini-embedding-001`은 `task_type`을 받는다 → 문서는 `RETRIEVAL_DOCUMENT`
  (제목 경로를 본문 앞에 붙임), 질의는 `RETRIEVAL_QUERY` (계약: task type 구분이 있으면 사용).
  `gemini-embedding-2`는 `task_type`을 받지 않고 프롬프트 접두어를 써야 해서 기본값으로 쓰지 않는다.
- 기본 출력 3072차원. `output_dimensionality=768`(문서 권장값 중 하나)로 줄이고,
  001은 3072가 아닌 차원을 직접 정규화해야 하므로 L2 정규화한다.
- 입력 한도 2,048 토큰. `auto_truncate`는 SDK가 Gemini API 경로에서 거부(ValueError)하므로 쓰지 않고
  조각 길이를 1,500자 이하로 제한한다 (chunking.MAX_CHUNK_CHARS).
- 여러 텍스트를 한 번에 넘기면 SDK가 `batchEmbedContents` 한 요청으로 보낸다.
  요청당 최대 개수는 공식 문서에서 찾지 못해 `BATCH_SIZE=100`으로 나눠 보낸다.
"""

from __future__ import annotations

import math
import os
from collections.abc import Sequence
from functools import lru_cache

from google import genai
from google.genai import types

from steam_mcp.config import ConfigError, load_env

EMBED_MODEL_VAR = "STEAM_AGENT_EMBED_MODEL"
DEFAULT_EMBED_MODEL = "gemini-embedding-001"
EMBED_DIM = 768
BATCH_SIZE = 100


def embed_model() -> str:
    load_env()
    return os.environ.get(EMBED_MODEL_VAR) or DEFAULT_EMBED_MODEL


@lru_cache(maxsize=1)
def _client() -> genai.Client:
    load_env()
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")):
        raise ConfigError("환경 변수 GOOGLE_API_KEY 가 비어 있습니다 (.env.example 참고)")
    return genai.Client()


def l2_normalize(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return list(vec)
    return [v / norm for v in vec]


def _embed(texts: list[str], config: types.EmbedContentConfig) -> list[list[float]]:
    resp = _client().models.embed_content(model=embed_model(), contents=texts, config=config)
    embeddings = resp.embeddings or []
    if len(embeddings) != len(texts):
        raise RuntimeError(f"임베딩 개수 불일치: 요청 {len(texts)}, 응답 {len(embeddings)}")
    vectors = [l2_normalize(e.values or []) for e in embeddings]
    for v in vectors:
        if len(v) != EMBED_DIM:
            raise RuntimeError(f"임베딩 차원 불일치: 기대 {EMBED_DIM}, 응답 {len(v)}")
    return vectors


class CallCounter:
    """적재·확인에 쓴 API 요청 수 (보고용)."""

    requests = 0
    texts = 0


def embed_documents(texts: Sequence[str], titles: Sequence[str]) -> list[list[float]]:
    """문서 조각 임베딩. title은 `heading_path`. BATCH_SIZE개씩 요청한다."""
    if len(texts) != len(titles):
        raise ValueError("texts와 titles 길이가 다릅니다")
    vectors: list[list[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        batch = list(texts[i : i + BATCH_SIZE])
        # title은 요청 하나에 하나만 넣을 수 있어 조각 본문 앞에 제목 경로를 붙인다
        batch = [f"{t}\n\n{c}" for t, c in zip(titles[i : i + BATCH_SIZE], batch, strict=True)]
        config = types.EmbedContentConfig(
            task_type="RETRIEVAL_DOCUMENT", output_dimensionality=EMBED_DIM
        )
        vectors.extend(_embed(batch, config))
        CallCounter.requests += 1
        CallCounter.texts += len(batch)
    return vectors


def embed_query(text: str) -> list[float]:
    """질의 임베딩 (RETRIEVAL_QUERY). API 요청 1회."""
    config = types.EmbedContentConfig(task_type="RETRIEVAL_QUERY", output_dimensionality=EMBED_DIM)
    CallCounter.requests += 1
    CallCounter.texts += 1
    return _embed([text], config)[0]
