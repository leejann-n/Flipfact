# 진행 상황

> Claude Code는 세션 시작 시 이 파일을 먼저 읽고, 끝날 때 `/wrap`으로 업데이트한다.

## 현재 위치
- 현재 Phase: 01 진행 중 (U1~U9 완료, U10 남음)
- U7 결과: 별표 파싱 정확도 보정 전 99.85% (점추정), 자동 일치율 99.47%. 판정은 LLM 판정(근거 이미지 보관, 사람 미확인)이라 사람 검증은 아직 없다. 보류 0건.
- U8 결과: 별표->API 조정 일치율 98.6%, API(한국)->별표 61.6% (자동 81.4% / 40.9%). ADR-006 채택. 원인 분류는 LLM 판정(사람 미확인).
- U9 결과: 규정 항목↔마스터 연결률 20.2%(별표 1 7.7%, 별표 2 74.6%). 금지 성분 판정은 마스터를 거치지 말고 별표 이름·CAS로 직접 해야 한다(Phase 03 입력).
- 다음에 할 일: U10 EDA 노트북. 원하면 근거 이미지(`data/eval/regulation_parse/evidence/`)와 시트로 사람이 사후 감사한다.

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
| 2026-12-15 | regulation_parse | 첫 측정: 전체 1,325항목 이중 대조 + LLM 판정(근거 이미지 보관, 사람 미확인) (쪽 경계 규칙은 결과를 본 뒤 추가) | 자동 일치율 98.49% (규칙 전) | 자동 일치율 99.47% (규칙 후). 가중 추정 정확도 99.85% (보정 전, 점추정; 보수적 하한 약 79%) |

## 대표 실패 사례
<!-- suite별로 왜 틀렸는지, 어떻게 고쳤는지 -->

### regulation_parse — 한글 수식의 글자가 통째로 사라진 파싱 오류 (이중 대조로 발견)
- **증상**: 별표 2 보존제의 화학물질명이 `벤잘코늄클로라이드 ()`처럼 괄호 안이 비어 있었다. 사람이 이 항목을 100건 표본에서 만났을 가능성은 낮다. (영향 항목 2개 / 전체 1,325개 = 0.15%, 100건 표본에 걸릴 확률은 약 14%)
- **발견 과정 (이중 대조의 가치)**: HWPX 파서와 **독립된 PDF 추출기**(표의 선·좌표를 읽음)로 전체 1,325항목을 필드별로 대조하니, 이 두 항목의 화학물질명이 서로 달랐다. PDF 쪽에는 `(\ue002 )` 같은 글리프가 있고 HWPX 쪽은 빈 괄호였다. 한쪽 결과만 보거나 100건만 사람이 봤다면 놓쳤을 오류다. 두 추출기가 서로 다른 방식으로 읽었기 때문에 한쪽의 누락이 불일치로 드러났다.
- **원인**: HWPX는 글자를 `<hp:t>`에 담는데, 아래첨자가 있는 `(C10)` 같은 표기는 `<hp:equation><hp:script>C _{10}</hp:script></hp:equation>`(한글 수식)으로 들어 있다. 파서가 `<hp:t>`만 읽어서 수식 안의 글자가 버려졌다.
- **전수 조사**: 별표 1·2 전체에서 `<hp:equation>`은 별표 2 보존제의 화학물질명 13칸에 15개뿐이고 항목은 `a2-보존제-0013`, `a2-보존제-0031` 둘이다. `<hp:t>` 밖에서 글자를 담는 다른 요소는 없다.
- **수정**: 파서가 수식 스크립트를 읽어 `C _{10}` → `C10`으로 정리한다(`{}_{C _{22}}` → `C22`). 해당 항목에는 `equation_text` 플래그를 붙인다. 재현 테스트를 먼저 작성해 실패를 확인한 뒤 고쳤다. 실제 파일 테스트가 두 항목의 `(C10)`, `(C22)` 복원을 확인한다.
- **정확도 보고**: 보정 전 정확도는 이 결함을 **포함한** 수치로 보고한다. 수정 전에 확정된 오류는 `data/eval/regulation_parse/known_pre_fix_errors.csv`에 기록했다. (유형 MISSING 2건)
- **남은 한계**: PDF 추출기는 이 기호를 사설 영역 글리프로 읽어서 두 항목은 계속 불일치로 남는다(판정 결과 HWPX가 맞음). 같은 이유로 두 추출기가 서로 다른 방식으로 틀리는 경우만 불일치로 드러나므로 일치 표본 점검(ADR-007)이 필요하다.

## 면접 예상 질문 메모
<!-- /interview 명령 결과에서 좋은 질문과 내 답변을 모아둔다 -->

### Phase 00 — 설정과 LLM 추상화
**Q. 설정을 왜 `Settings` 클래스로 읽나요? `os.getenv`와 뭐가 다른가요?**
- 잘못된 값(예: 모르는 LLM provider)이 시작 시점에 `ValidationError`로 바로 드러난다. `os.getenv`는 쓰는 곳에서 뒤늦게 터진다.
- API 키는 `SecretStr`이라 로그·repr에 찍혀도 가려진다. (`test_secrets_are_not_exposed_in_repr`로 보장)
- `.env.example`을 그대로 로드하는 테스트를 둬서, 환경 변수를 추가하고 예시 파일을 갱신하지 않으면 테스트가 깨진다. 빈 값(`KEY=`)은 미설정으로 처리한다.
- 테스트는 `Settings(_env_file=None)`과 `monkeypatch`로 내 PC의 `.env`와 무관하게 돌리고, 전역 캐시는 `cache_clear()`로 비운다.

**Q. LLM 클라이언트를 왜 직접 추상화했나요?**
- 코드가 Anthropic/OpenAI SDK가 아니라 `LLMClient`(`complete`, `complete_structured`)만 호출한다. provider를 바꿔도 에이전트 코드는 그대로다. (ADR-003)
- 테스트에서는 `FakeLLM`을 주입해서 실제 API 없이 결정적으로 검증한다. 예: 검증 노드의 "재시도 → 최대 2회 후 claim 제거" 경로를 응답을 짜서 재현한다.
- `complete_structured(messages, schema: type[T]) -> T`는 Pydantic 스키마로 검증된 객체를 돌려준다. 근거 있는 Claim 구조를 강제하는 설계와 이어진다.
- FakeLLM은 조용히 넘어가지 않는다. 응답이 모자라면 `FakeLLMExhaustedError`, 스키마가 안 맞으면 `ValidationError`가 나서 호출 횟수가 예상과 다른 버그를 잡는다.
- 한계(먼저 말하기): 실제 provider 구현체는 아직 없고 인터페이스가 최소라서, system 프롬프트 분리(Phase 04)와 토큰·비용 기록(Phase 11)에서 바뀔 수 있다.

**Q. pre-commit과 CI의 린트 결과가 달라지는 문제는 어떻게 막았나요?**
- pre-commit의 ruff를 원격 훅이 아니라 `uv run ruff` 로컬 훅으로 실행해서, ruff 버전의 출처를 `uv.lock` 하나로 통일했다. (ADR-004)
- 트레이드오프: 훅 실행에 uv와 동기화된 `.venv`가 필요하다.
