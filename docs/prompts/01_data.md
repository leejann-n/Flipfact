# Phase 01 — 데이터 수집·정제 + EDA

> 여러 파일에 걸친 작업이므로 `CLAUDE.md`의 "계획 제시 → 승인 후 구현" 규칙을 먼저 따른다. (이 문서보다 우선)

## 목표
원천 데이터를 재현 가능한 파이프라인으로 SQLite에 적재하고, 데이터 품질을 리포트로 남긴다.
(이 Phase는 데이터 분석 역량을 보여주는 구간이다.)

## 먼저 읽을 것
`docs/DATA_SOURCES.md` (저장소 정책 포함), `docs/EVAL_PLAN.md`의 "규정 평가와 파싱 평가"

## 작업
1. 성분사전: 내가 `data/raw/kcia/<날짜>/`에 넣은 다운로드 파일을 먼저 열어서 컬럼과 인코딩을 확인하고 보고한다. 그다음 `ingest/kcia.py`로 정제한다 (공백·괄호·전각 문자 정리, 구명칭을 alias로 분리).
2. 규정 별표 1·2: 원문 파일을 확인한 뒤 파싱 전략을 제안한다. 자동 파싱이 어려운 부분은 **`data/manual/regulation_fixes.csv`**로 보정하고(커밋 대상), 보정 건수를 기록한다.
3. **별표 파싱 정확도 측정** (`regulation_parse` suite):
   1. 원문에서 별표 1·2 각 50건, 총 100건을 시드 고정으로 무작위 추출해 대조용 시트를 만든다. (내가 원문과 직접 대조한다.)
   2. 대조 결과로 **보정 전** 파싱 정확도와 **Wilson 95% 신뢰구간**을 계산한다. (n=100이라 구간이 넓다는 점도 함께 적는다.)
   3. 발견한 파싱 오류는 **전부** `manual_fixes`(`data/manual/regulation_fixes.csv`)로 수정한다. 오류가 샘플 밖에서도 반복될 만한 유형이면 파서도 고치고 같은 유형이 더 없는지 검색해서 알려준다.
   4. 오류 **유형별 건수**를 `docs/data_quality_report.md`에 기록한다. 보정 후 같은 샘플의 정확도(당연히 100%)는 보고 수치로 쓰지 않는다.
4. 원본 해시 목록: `scripts/raw_manifest.py`로 `data/raw`의 각 원본 파일 sha256과 소스·기준일·받은 방법·약관 확인일을 `data/manifests/raw_manifest.csv`에 기록·검증한다. (커밋 대상)
5. 식약처 API: `clients/data_go_kr.py` (재시도, 페이지네이션, 원본 JSON 캐시)와 `ingest/mfds_functional.py`.
6. SQLite 스키마(`ingredients`, `ingredient_aliases`, `regulation_rules`, `functional_products`)와 `scripts/build_db.py` (한 번에 전체 재빌드). 시작할 때 원본 해시를 매니페스트와 비교하고 다르면 중단한다.
7. 규정 성분과 성분사전을 연결(매칭)하고, 매칭이 안 된 규정 성분 목록을 출력한다.
8. `notebooks/01_eda.ipynb`: 건수, 결측, 중복, alias 분포, 규정 성분 매칭률을 분석한다. 결론은 `docs/data_quality_report.md`에 정리한다.
9. 각 파서의 단위 테스트를 작은 샘플 fixture로 작성한다.

## 완료 기준
- `uv run python scripts/build_db.py` 한 번으로 DB가 처음부터 만들어진다
- 데이터 품질 리포트에 수치와 이슈 목록이 있다
- 규정 성분의 성분사전 매칭률이 기록되어 있다
- 별표 파싱 정확도(보정 전)와 95% 신뢰구간, 오류 유형별 건수가 기록되어 있다
- `data/manual/regulation_fixes.csv`와 `data/manifests/raw_manifest.csv`가 커밋 가능한 상태다

## 하지 말 것
- 원본 파일을 열어보기 전에 컬럼명을 추측해서 코드를 작성하지 않는다.
- 약관 확인 전에 웹 크롤러를 만들지 않는다.
- `data/raw`의 원본 파일을 직접 수정하지 않는다. (보정은 `data/manual/`에만)
