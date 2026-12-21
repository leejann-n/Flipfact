# FlipFact — 근거 기반 화장품 성분 분석 AI 에이전트

> **Flip it. Get the facts.** — 뒤집으면, 팩트가 보인다.
> 화장품을 뒤집어 전성분표를 찍으면, **공식 데이터를 근거로**
> "내 피부에 맞는지, 주의할 점은 무엇인지"를 설명해주는 에이전트.
> 이름의 Fact는 이 프로젝트의 핵심 약속이다: **근거 없는 말은 하지 않는다.**

상세 기획: `docs/PRD.md` · 구조: `docs/ARCHITECTURE.md` · 로드맵: `docs/ROADMAP.md` · 진행 상황: `docs/PROGRESS.md` · 포트폴리오 전략: `docs/PORTFOLIO_STORY.md`

## 절대 원칙 (모든 작업에 적용)

1. **사실 판단은 도구가, LLM은 종합과 설명만.** 금지·제한 성분 여부, 성분명 매칭, 수치 계산을 LLM이 추측하게 하지 않는다. 반드시 결정적(deterministic) 도구 결과를 사용한다.
2. **모든 주장에는 근거.** 리포트의 각 주장은 `source_id`(규정 조항, DB 레코드, 지식 문서 청크)를 가져야 한다. 근거가 없는 주장은 출력하지 않는다.
3. **의료 진단 금지.** 질환, 임신·수유, 약물 상호작용 질문은 일반 정보만 주고 전문가 상담을 안내하는 가드레일을 거친다.
4. **평가 없이 개선 주장 금지.** 정규화, 검색, 프롬프트를 바꾸면 변경 전후 eval 수치를 `docs/PROGRESS.md`에 기록한다. 튜닝(임계값, 프롬프트, 청킹, 전처리)은 **dev 평가셋에서만** 하고, 보고하는 수치는 **test 평가셋 기준**으로만 낸다. test는 튜닝에 쓰지 않는다. 성공 지표 목표(`docs/PRD.md`)는 고정이며, 바꾸려면 ADR로 이유를 남긴다. (`docs/EVAL_PLAN.md` 참고)
5. **재현 가능성.** `data/raw`는 절대 직접 수정하지 않는다. 가공은 `scripts/`나 `src/flipfact/ingest/`의 코드로만 하고, 다시 실행하면 같은 결과가 나와야 한다. 수작업 보정은 `data/manual/`에 별도 파일로 두고 커밋한다. 외부에서 받은 원본은 gitignore하고, 받는 절차(`docs/DATA_SOURCES.md`)와 sha256 해시 목록(`data/manifests/`)만 커밋한다. (내가 직접 작성하는 `data/raw/knowledge/`, `data/raw/rules/`는 커밋한다.)

## 기술 스택

- Python 3.12 (uv가 관리하는 3.12를 사용, 시스템 Python에 의존하지 않는다), 패키지 관리 `uv`, 린트/포맷 `ruff`, 테스트 `pytest`
- 에이전트: LangGraph / 구조화 출력: Pydantic v2
- LLM: provider 추상화(`src/flipfact/clients/llm.py`), 모델명은 `.env`에서 주입
- 저장소: SQLite(성분·규정·제품), ChromaDB(RAG 벡터), 퍼지 매칭 `rapidfuzz`
- API: FastAPI / UI: Streamlit / 도구 서버: MCP(Python SDK)
- 관측성: Langfuse(또는 LangSmith) / 배포: Docker + GitHub Actions

## 자주 쓰는 명령어

```bash
uv sync                                   # 의존성 설치
uv run pytest -q                          # 테스트
uv run ruff check . && uv run ruff format .
uv run python -m flipfact.eval.run --suite all --split dev    # 평가 실행 (튜닝은 dev)
uv run python -m flipfact.eval.run --suite all --split test --confirm-test   # 보고용 (튜닝 금지, 이미 실행한 기록이 있으면 --allow-rerun도 필요)
uv run uvicorn flipfact.api.main:app --reload --host 127.0.0.1    # API (주소를 꼭 적는다)
uv run streamlit run app/main.py --server.address 127.0.0.1       # UI (주소를 꼭 적는다)
uv run python scripts/serve_local.py api        # 로컬 API 서버. 주소는 127.0.0.1 고정 (--port로 포트만 바꾼다)
uv run python scripts/serve_local.py ui         # 로컬 Streamlit. HTTP 모드는 --api-url http://127.0.0.1:8000
```

## 폴더 구조

```
src/flipfact/
  clients/        모든 외부 호출 (LLM, HTTP API, OCR 라이브러리, 비전 LLM). 테스트에서 mock 대상
  ingest/         원천 데이터 수집·정제 파이프라인
  normalize/      성분명 정규화 엔진 (exact → fuzzy → embedding)
  regulation/     금지·제한 성분 규칙 검사 (LLM 미사용)
  rag/            성분 지식베이스 구축·검색
  ocr/            이미지 전처리와 OCR 인터페이스(base.py)만. 실제 호출은 clients/
  agent/          LangGraph 그래프, 노드, 상태, 프롬프트
  personalize/    피부 프로필·루틴·메모리
  recommend/      대체 제품 추천, 제품 비교
  api/            FastAPI
  mcp_server/     성분 도구를 MCP 서버로 노출
  eval/           평가 데이터 로더, 지표, 러너, 리포트
  observability/  트레이싱, 비용·지연 측정
app/              Streamlit UI
data/raw          원본 (외부 원본은 gitignore, knowledge/·rules/는 직접 작성이라 커밋)
data/manual       수작업 보정 파일 (커밋)
data/manifests    원본 sha256 해시 목록과 수집 기록 (커밋)
data/processed    가공 결과 (gitignore)
data/eval         평가셋 dev/ test/ (커밋), results/ (gitignore)
notebooks/        EDA, 실험 (결론은 docs에 옮겨 적기)
docs/             기획·설계·결정 기록·진행 상황·Phase별 프롬프트
```

## 코딩 규칙

- 타입 힌트 필수. 모듈 경계를 넘는 데이터는 Pydantic 모델로 정의한다.
- **모든 외부 호출(LLM, HTTP, OCR 라이브러리, 비전 LLM 등)은 `clients/`에만 둔다.** `ocr/`에는 전처리와 인터페이스만 둔다. 테스트에서는 mock 처리하고 실제 API를 호출하지 않는다.
- `data/raw/knowledge/`와 `data/raw/rules/`의 로더·인덱서는 `[확인필요]`가 남은 문장이나 출처 URL이 없는 항목을 **에러로 거부**한다. (일부만 건너뛰고 진행하지 않는다.) 이를 보장하는 테스트를 함께 둔다.
- 새 기능에는 반드시 테스트를 같이 작성한다. 버그를 고치면 재현 테스트부터 작성한다.
- 이름(변수, 함수, 클래스)은 영어로, 주석·docstring·문서는 한국어로 쓴다.
- 프롬프트는 코드에 하드코딩하지 않고 `src/flipfact/agent/prompts/`에 버전을 붙여 파일로 관리한다.
- 비밀 키는 `.env`에만 두고 커밋하지 않는다. 새 환경 변수는 `.env.example`에 추가한다.
- 함수는 작게 유지하고, 매직 넘버는 `config.py`로 뺀다.

## 작업 방식

- 세션을 시작하면 `docs/PROGRESS.md`와 `docs/ROADMAP.md`를 먼저 읽는다.
- 여러 파일에 걸친 작업은 **구현 전에 계획을 제시하고 승인을 받는다.** 이 규칙은 `docs/prompts/`의 **모든 Phase 프롬프트보다 우선한다.** 프롬프트에 바로 구현하라고 적혀 있어도 먼저 계획을 제시한다.
- 작은 단위로 구현하고, 테스트를 통과한 뒤 커밋 메시지(Conventional Commits)를 제안한다.
- 중요한 설계 선택(라이브러리, 알고리즘, 트레이드오프)은 `docs/DECISIONS.md`에 ADR로 남긴다.
- 데이터 형식을 모르면 추측하지 말고, 샘플을 직접 열어보거나 나에게 물어본다.
- **git에 올라가지 않은 파일(미추적·gitignore)을 변이 테스트나 실험으로 고치기 전에는 반드시 복사본을 만들고 sha256을 기록한다.** 끝난 뒤 `sha256sum -c`로 원본과 같은지 확인하고, 같다는 말은 그 확인 결과로만 한다. `git checkout`은 미추적 파일을 복구하지 못하고, `sed -i` 같은 도구는 줄바꿈을 바꿀 수 있다. (2026-12-21, 예시 파일을 백업 없이 되돌렸다가 확인할 근거가 크기 계산뿐이었던 일)
- **로컬 서버는 항상 127.0.0.1로 띄운다.** Streamlit은 주소를 안 주면 모든 네트워크 인터페이스에 열려 외부 주소로도 접속된다. 키가 있는 서버라면 남이 내 키로 분석을 돌릴 수 있다. `scripts/serve_local.py`가 주소를 고정하니 이걸 쓰고, 직접 띄워야 하면 `--server.address 127.0.0.1` / `--host 127.0.0.1`을 꼭 적는다. 주소는 `.streamlit/config.toml`에 넣지 않는다(Community Cloud가 이 옵션을 어떻게 다루는지 문서로 확인하지 못했고, 잘못 넣으면 배포 앱이 접속 불가가 될 수 있다). (2026-12-21, 키가 있는 Streamlit을 주소 없이 띄워 외부 주소가 열렸던 일)
- 세션이 끝나면 `docs/PROGRESS.md`를 업데이트한다. (`/wrap` 명령)

## 나에 대해

- 데이터 분석(pandas, SQL, 시각화)은 익숙하고, AI 에이전트 개발은 부트캠프에서 배우는 중이다.
- LangGraph 노드, MCP, 임베딩 검색처럼 새로운 개념을 처음 쓸 때는 **왜 이렇게 하는지 2~3줄로 설명**해줘.
- 이 프로젝트는 취업 포트폴리오다. 면접에서 설명할 수 있도록 "가장 쉬운 방법"보다 **설명 가능한 설계**를 우선해줘.
