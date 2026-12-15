# 진행 상황

> Claude Code는 세션 시작 시 이 파일을 먼저 읽고, 끝날 때 `/wrap`으로 업데이트한다.

## 현재 위치
- 현재 Phase: 01 (시작 전) — Phase 00 완료
- 다음에 할 일: `/phase 01` 실행. 시작 전에 `docs/DATA_SOURCES.md`의 성분사전·규정 별표 약관 확인과 원본 파일 준비가 필요하다.

## 세션 로그
<!-- 최신이 위로. 형식: ### YYYY-MM-DD / Phase NN — 한 일, 막힌 점, 다음 할 일 -->

### 2026-12-15 / Phase 00 — 프로젝트 셋업 완료
- 한 일:
  - uv 프로젝트(Python 3.12, src 레이아웃), ruff·mypy 설정, pre-commit(uv.lock의 ruff를 쓰는 로컬 훅), `.gitattributes`·`.editorconfig`(LF 통일)
  - `config.py`(pydantic-settings `Settings`, SecretStr, 빈 값은 미설정 처리)와 `clients/llm.py`(`LLMClient` 인터페이스, 테스트용 `FakeLLM`)
  - GitHub Actions CI(`uv sync --locked` → ruff → format check → pytest), 데이터 폴더(`data/manual`, `data/manifests`, `data/eval/dev|test`)
  - 검증: 테스트 17개 통과, ruff·mypy·pre-commit 통과, CI 명령을 로컬에서 동일하게 실행해 통과
- 막힌 점: `uv python install 3.12`가 `UnknownIssuer` 인증서 오류로 실패 (HTTPS 가로채는 환경). `--system-certs`로 해결했고 README "개발 환경 문제 해결"에 기록.
- 판단한 것: Anthropic/OpenAI 실제 구현체는 Phase 04로 미룸. `embedding_provider`는 Phase 02 전까지 `str`로 둠. mypy는 CI 게이트에 넣지 않음.
- 다음 할 일: Phase 01 (데이터 수집·정제). 약관 확인과 원본 다운로드가 선행 조건.

### 2026-12-15 / Phase 00 전 — 기획 문서 정리
- 한 일: 검토에서 나온 위험을 문서에 반영했다.
  - 평가셋 dev/test 분리, rules 평가의 순환 제거, 별표 파싱 정확도(신뢰구간 포함) 측정, judge 검증 50건 + kappa 신뢰구간, 성공 지표 고정
  - 직접 작성 데이터 로더의 `[확인필요]`·출처 누락 거부, 데이터 저장소 정책(원본 gitignore + 해시 목록·수작업 보정 커밋)
  - CLAUDE.md 승인 규칙의 우선순위 명시, 외부 호출 `clients/` 일원화, ADR-002 초안, M1→M2 우선 로드맵
- 막힌 점: 없음. Python 3.12는 `uv python install 3.12`로 설치 예정(사용자가 직접).
- 다음 할 일: Phase 00 계획 제시 → 승인 후 구현

## 평가 히스토리
| 날짜 | Suite | 변경 내용 | 이전 | 이후 |
|---|---|---|---|---|

## 대표 실패 사례
<!-- suite별로 왜 틀렸는지, 어떻게 고쳤는지 -->

## 면접 예상 질문 메모
<!-- /interview 명령 결과에서 좋은 질문과 내 답변을 모아둔다 -->
