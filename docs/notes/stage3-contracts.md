# 3단계 병렬 작업 계약

2026-12-08 오케스트레이터 작성. 사용자 허락으로 2단계 baseline 재실행과 **병렬**로 3단계 준비를 진행한다. 단, 에이전트 전체 재평가(35문항)는 baseline 기록 뒤에만 한다.
두 담당(rag · rageval)이 동시에 만든다. 계약을 바꿔야 하면 직접 고치지 말고 보고한다.

## 1. 문서 DB

- 에이전트 전용 PostgreSQL + pgvector 컨테이너, 레포 루트 `docker-compose.yml`, 서비스 `docs-db`, 호스트 포트 `127.0.0.1:5436`
- 접속 문자열은 `.env`의 `DOCS_DB_URL` (rag 담당이 쓰기만 하고 읽거나 출력하지 않음). 비밀번호는 생성해서 `.env`에만
- 테이블 `doc_chunks(id, strategy, source_path, heading_path, content, embedding vector(N), commit_sha, created_at)`
  - `strategy`: `heading`(##/### 제목 단위, 길면 문단 재분할) | `fixed`(고정 길이 + 겹침). 두 방식을 같은 테이블에 같이 적재해 비교
  - `source_path`: steam_analysis 기준 경로 (`docs/collection_spec.md`, `README.md`)
  - `heading_path`: `파일 > 제목 > 소제목`

## 2. 검색 함수 (rag 담당 구현, rageval 담당 호출)

```python
# src/steam_mcp/rag.py
def search(query: str, k: int = 3, *, strategy: str = "heading",
           min_similarity: float | None = None) -> list[dict]:
    # 반환: [{"source_path", "heading_path", "content", "similarity"}] 유사도 내림차순
```

- 임베딩 모델 이름은 환경 변수 `STEAM_AGENT_EMBED_MODEL` (기본값은 rag 담당이 공식 문서로 확인해서 정함)
- 질문 임베딩과 문서 임베딩은 같은 모델. 문서/질의 task type 구분이 있으면 사용
- MCP 도구 `search_docs(query, k≤5)`는 이 함수를 `strategy="heading"`, 유사도 하한 적용으로 감싼다. 하한 미만만 있으면 `no_data`

## 3. 검색 평가 (rageval 담당)

- `uv run python -m eval.retrieval --set eval/cases_v1.yaml --strategy heading|fixed|both`
- docs 케이스 10개로 hit@1, hit@3 계산. 정답은 `expected_sources`의 파일이 상위 k 결과의 `source_path`에 있으면 hit
- 결과 `eval/results/retrieval-<run_id>.json` + 콘솔 표 (evidence.md 검색 평가 표 형식)
- `eval/cases_v1.yaml`은 수정하지 않는다
- 질의 임베딩 호출만 쓴다 (전략당 10회). LLM 생성 호출 없음

## 4. 공통

- 적재 스크립트 `scripts/ingest_docs.py`: steam_analysis `docs/*.md` + `README.md`, 커밋 SHA 기록. steam_analysis는 읽기만
- `docs/` 기존 문서는 수정하지 않는다 (오케스트레이터 몫). 겪은 문제는 보고에 '문제:'로
- 보고 전문은 오케스트레이터가 지정한 파일에도 저장한다 (troubleshooting 23)
