# 평가 계획

평가셋은 `data/eval/`에 두고, `uv run python -m flipfact.eval.run --suite <name> --split dev|test`로 실행한다.
결과는 `data/eval/results/<suite>/<split>/<timestamp>.json`에 저장하고, 주요 수치는 `docs/PROGRESS.md`의 "평가 히스토리"에 옮긴다.

## 분할 원칙 (dev / test)

- **dev**: 임계값, 프롬프트, 청킹, 전처리 등 모든 **튜닝과 디버깅**에 쓴다. 위치: `data/eval/dev/`
- **test**: **보고용**. 튜닝에 절대 쓰지 않는다. 위치: `data/eval/test/`
- **보고하는 모든 수치(README, PROGRESS, 이력서 문장)는 test 기준**이다. dev 수치는 "dev"라고 표기한다.
- 분할은 시드를 고정한 스크립트로 한 번만 하고, 분할 결과(ID 목록)를 커밋한다. 이후 test에 항목을 옮기거나 빼지 않는다.
- **누수 방지 단위**: 같은 단위가 dev와 test에 걸치지 않게 나눈다.
  - normalize: 성분표(제품) 단위 (같은 제품의 성분이 양쪽에 들어가지 않게)
  - retrieval: 성분(ingredient) 단위
  - routine: 시나리오 단위, 규칙별로 층화
  - 그 외 suite: 케이스 단위
- 튜닝용 코드(`eval/`의 튜닝 스크립트, 노트북)는 dev 로더만 쓴다. test 로더는 `--split test`를 명시했을 때만 동작한다. (완전한 차단이 아니라 실수 방지용이다.)
- dev와 test 비율은 기본 **6 : 4**. test는 최종 보고와 CI 게이트 비교에만 쓴다.

## Suite 표

| Suite | 평가셋 | 지표 | 목표 (고정) | CI 게이트 |
|---|---|---|---|---|
| normalize | 실제 성분표 30개 이상, 성분 500개 이상 수작업 라벨 (`normalize_gold.csv`), 성분표 단위 분할 | accuracy, 단계별(exact/fuzzy/embed) 기여도, 오매칭 사례 | test accuracy ≥ 95% | 직전 대비 -1%p 이상 하락 시 실패 |
| regulation_parse | 별표 1·2 원문에서 무작위 추출한 100건 (각 50건), 사람이 원문과 대조 | **보정 전** 파싱 정확도 + **Wilson 95% 신뢰구간**, 오류 유형별 건수 | 정확도 ≥ 99% (점추정) | 없음 (Phase 01에서 측정, 재파싱 시 재측정) |
| rules | (a) 별표 원문에서 무작위로 뽑아 내가 직접 확인한 항목 80건 (별표 1·2 각 40건) + (b) 실제 제품 성분표 30개. 파싱 결과로 만든 합성 케이스는 단위 테스트용 보조일 뿐 지표에 넣지 않는다 | recall, precision (a)/(b) 따로 + 합산 | test recall 100% | recall < 100% 이면 실패 |
| retrieval | 질문 → 정답 청크 쌍 50개 (`retrieval_gold.jsonl`), 성분 단위 분할 | Recall@k, MRR | test Recall@5 ≥ 90% | -3%p 하락 시 실패 |
| report | 제품+프로필 시나리오 30개 (`report_cases.jsonl`) | 근거 충실도, 금지 성분 언급 누락 여부, 가드레일 준수 | test 충실도 ≥ 95% | 경고만 (LLM 비용) |
| routine | 루틴 시나리오 40개 (`routine_cases.jsonl`), 규칙별 층화 분할 | 충돌 탐지 precision/recall | test ≥ 95% | 하락 시 실패 |
| ocr | 실제 제품 사진 20장 이상 + 정답 텍스트 | 성분 단위 F1, CER | 비교 실험용 | 없음 |
| router | 발화 → 의도 라벨 60개 | accuracy, 혼동 행렬 | test ≥ 95% | 경고만 |

위 목표는 `docs/PRD.md`의 성공 지표와 같은 값이며, **지금 고정한다.** 바꿔야 하면 이유와 근거 수치를 `docs/DECISIONS.md`에 ADR로 남긴 뒤에만 바꾼다.

## 규정 평가(rules)와 파싱 평가(regulation_parse)

규정 검사의 재현율은 별표를 파싱한 결과가 정확해야 의미가 있다. 파싱 결과로 케이스를 만들면 파싱 오류가 평가에서 같이 사라지는 순환이 생기므로 다음을 지킨다.

1. **regulation_parse를 먼저 측정한다.** 별표 1·2 원문(원본 파일)에서 무작위로 100건을 뽑아 파싱 결과와 사람이 직접 대조한다.
2. **보정 전 정확도**와 Wilson 95% 신뢰구간을 보고한다. (n=100이라 구간이 넓다는 점도 함께 적는다. 예: 99/100이면 약 [94.6%, 99.8%])
3. 대조하다 발견한 **파싱 오류는 전부 `data/manual/regulation_fixes.csv`로 수정**한다. 보정 후 같은 샘플의 정확도는 당연히 100%이므로 보고 수치로 쓰지 않는다.
4. 오류 **유형별 건수**(예: 성분명 분리 오류, 한도 누락, 조건 문구 잘림, 번호 어긋남 등)를 `docs/data_quality_report.md`에 기록한다.
5. rules의 (a)는 별표 **원문에서** 직접 뽑아 사람이 확인한 항목이고, (b)는 실제 제품 성분표다. 합성 케이스만으로 재현율 100%를 주장하지 않는다.

## judge(LLM-as-judge) 신뢰도

- 사람이 직접 채점한 리포트 **50건**과 judge 점수의 일치율을 보고한다. **Cohen's kappa와 부트스트랩 95% 신뢰구간**을 같이 적는다.
- 이 50건은 보고용(test)이다. judge 프롬프트를 고치는 데에는 **별도의 dev 10건**만 쓴다.
- 신뢰구간이 넓거나 kappa가 낮으면 judge 점수를 지표로 쓰지 않고 "참고용"으로만 표기한다.

## 원칙

- 평가셋을 만들 때 쉬운 케이스만 넣지 않는다. 오타, 구명칭, 괄호 안 성분, 줄바꿈이 깨진 OCR 결과를 일부러 포함한다.
- 실패 사례는 `docs/PROGRESS.md`에 대표 사례 3개씩 남긴다. 면접에서 가장 좋은 이야깃거리가 된다.
