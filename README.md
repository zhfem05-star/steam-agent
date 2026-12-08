# steam-agent

Steam 게임 수집 데이터에 자연어로 질문하면, 에이전트가 MCP 도구를 골라 호출하고 수치와 출처가 붙은 답을 주는 프로젝트.

- 에이전트: Google ADK + Gemini
- 도구: 직접 구현한 MCP 서버 (분석 DB 조회 도구 + 설계 문서 검색)
- 데이터: [steam_analysis](https://github.com/zhfem05-star/steam_analysis) 파이프라인이 수집한 PostgreSQL 분석 DB

> 개발 중. 설계: [docs/design.md](docs/design.md) · 로드맵: [docs/roadmap.md](docs/roadmap.md) · 평가: [docs/evaluation.md](docs/evaluation.md)
