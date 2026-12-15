# Phase 00 — 프로젝트 셋업

> 여러 파일에 걸친 작업이므로 `CLAUDE.md`의 "계획 제시 → 승인 후 구현" 규칙을 먼저 따른다. (이 문서보다 우선)

## 목표
앞으로 모든 Phase에서 쓸 개발 환경과 품질 도구를 갖춘다.

## 작업
1. `uv init`으로 `pyproject.toml`을 구성한다 (패키지명 `flipfact`, src 레이아웃).
   - **Python 3.12는 uv가 관리하는 인터프리터를 쓴다.** `requires-python = ">=3.12,<3.13"`, `.python-version`에 `3.12`를 둔다. 시스템 `python`(3.11 등)에 의존하지 않는다. (설치는 내가 `uv python install 3.12`로 직접 한다.)
2. 개발 의존성: ruff, pytest, pytest-cov, pre-commit, mypy(선택). 런타임 의존성은 필요한 Phase에서 추가한다.
3. `ruff` 설정(라인 길이 100, isort 포함)과 `pre-commit` 훅을 설정한다.
4. `src/flipfact/config.py`: pydantic-settings로 `.env`를 읽는 Settings 클래스를 만든다.
5. `src/flipfact/clients/llm.py`: provider 추상화 인터페이스(`complete`, `complete_structured`)와 테스트용 `FakeLLM`을 만든다.
6. `tests/test_config.py`로 스모크 테스트를 작성한다.
7. `.github/workflows/ci.yml`: push/PR 시 ruff + pytest 실행. (CI도 `uv`로 3.12를 설치해서 쓴다.)
8. `.gitignore`는 **이미 있으므로 유지**한다. (`data/raw/*`는 무시하고 `data/raw/knowledge/`, `data/raw/rules/`는 커밋.) 새로 필요한 `data/manual/`, `data/manifests/`, `data/eval/dev|test/`는 무시 대상이 아닌지만 확인한다.
9. `git init`과 첫 커밋 메시지를 제안한다.

## 완료 기준
- `uv run python --version`이 3.12.x
- `uv run pytest -q`, `uv run ruff check .` 통과
- CI 워크플로 파일이 존재하고 로컬에서 동일한 명령이 통과
- `FakeLLM`으로 LLM을 호출하는 코드를 테스트할 수 있음

## 하지 말 것
- 아직 LangGraph, DB 같은 무거운 의존성을 추가하지 않는다.
