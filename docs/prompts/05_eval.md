# Phase 05 — 평가 하네스 + CI 회귀 게이트

> 여러 파일에 걸친 작업이므로 `CLAUDE.md`의 "계획 제시 → 승인 후 구현" 규칙을 먼저 따른다. (이 문서보다 우선)

## 목표
흩어진 평가를 하나의 러너로 통합하고, 성능이 떨어지면 CI가 실패하도록 만든다.

## 먼저 읽을 것
`docs/EVAL_PLAN.md`

## 작업
1. `eval/run.py`: `--suite normalize|regulation_parse|rules|retrieval|report|routine|ocr|router|all`, **`--split dev|test`** (기본값 dev), 결과 JSON 저장(`data/eval/results/<suite>/<split>/`), 콘솔 요약 표.
   - test 로더는 `--split test`를 명시했을 때만 동작한다. 튜닝용 스크립트와 노트북은 dev 로더만 import한다.
   - 요약 표와 README용 출력에는 split을 항상 표기한다.
2. `eval/judge.py`: report suite용 LLM-as-judge (근거 충실도, 가드레일 준수). judge 프롬프트도 버전 관리한다.
3. **judge 신뢰도**: 내가 직접 채점한 리포트 **50건**과의 일치율을 계산하는 스크립트.
   - Cohen's kappa와 **부트스트랩 95% 신뢰구간**을 함께 보고한다.
   - 이 50건은 보고용(test)이다. judge 프롬프트 조정에는 **별도 dev 10건**만 쓴다.
   - 신뢰구간이 넓거나 kappa가 낮으면 judge 점수는 "참고용"으로만 표기한다.
4. `data/eval/dev|test/report_cases.jsonl` 30건 (일반, 민감 피부, 금지 성분 포함, 임신 질문 등 가드레일 케이스 포함).
5. `eval/baseline.json`에 **test 기준** 점수를 저장하고, CI에서 LLM이 필요 없는 suite(normalize, rules, retrieval)는 기준 대비 하락 시 실패하게 한다. (목표치는 `docs/PRD.md`의 고정 값을 쓴다.)
6. `regulation_parse` suite: Phase 01에서 만든 대조 시트 결과를 읽어 보정 전 정확도와 Wilson 95% 신뢰구간을 계산한다. (CI 게이트는 없음)
7. `eval/report_md.py`: 결과를 README용 마크다운 표와 히스토리 그래프(PNG)로 만든다. 신뢰구간이 있는 지표는 구간도 표시한다.

## 완료 기준
- `uv run python -m flipfact.eval.run --suite all --split test` 동작
- CI에서 회귀 게이트 작동 (일부러 성능을 떨어뜨린 브랜치로 실패하는 것을 확인)
- judge-사람 일치율(kappa, 95% 신뢰구간) 기록

## 하지 말 것
- test 결과를 보고 임계값·프롬프트를 고치지 않는다.
- 성공 지표 목표치를 ADR 없이 바꾸지 않는다.
