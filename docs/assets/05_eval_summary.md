# 평가 요약

| suite | split | 지표 | 값 | 맞음/전체 | 95% 구간 (Wilson) |
|---|---|---|---|---|---|
| normalize | test | accuracy | 99.8% | 631/632 | 99.1%~100.0% |
| normalize | test | accuracy_en | 97.6% | 40/41 | 87.4%~99.6% |
| normalize | test | accuracy_ko | 100.0% | 591/591 | 99.4%~100.0% |
| report_fixture | dev+test | cases_matching | 100.0% | 30/30 | 88.6%~100.0% |
| retrieval | test | abstain_accuracy | 100.0% | 8/8 | 67.6%~100.0% |
| retrieval | test | hit@1 | 100.0% | 40/40 | 91.2%~100.0% |
| retrieval | test | mrr | 1.000 | 40문항 | - |
| retrieval | test | recall@5 | 1.000 | 40문항 | - |
| rules | test | annex_recall | 100.0% | 61/61 | 94.1%~100.0% |
| rules | test | lenient_recall | 94.4% | 17/18 | 74.2%~99.0% |
| rules | test | strict_recall | 88.9% | 16/18 | 67.2%~96.9% |
| rules | test | type_correct | 100.0% | 17/17 | 81.6%~100.0% |

읽는 법:
- Wilson 구간은 항목이 서로 독립이라고 가정한다. normalize의 성분은 제품에 묶여 있어 실제 불확실성은 더 클 수 있다.
- rules의 `annex_recall`은 별표에서 뽑은 이름·CAS를 다시 조회한 값이라 독립 검증이 아니다(ADR-014).
- retrieval은 문항이 쉬워 Recall@5는 변별력이 없다(ADR-017). `report_fixture`는 성능이 아니라 평가 케이스의 선언이 지금 분석 결과와 맞는지다.

![구간](05_eval_intervals.png)

![히스토리](05_eval_history.png)

<!-- 직접 쓰는 절: 다시 생성해도 유지 -->

## judge 신뢰도 (test 문장, 사람 라벨 17건): 참고용

judge(`judge_support_v2`, `claude-haiku-5-5`)가 "문장이 인용 근거와 맞는가"를 사람처럼 판정하는지 본다. 표기 기준은 채점 전에 고정했다(ADR-023): kappa ≥ 0.6 **그리고** 95% 구간 하한 ≥ 0.4. **미충족이라 judge 점수는 지표로 쓰지 않는다.**

| 지표 | 값 | 95% 구간 |
|---|---|---|
| Cohen's kappa | -0.13 | -0.25 ~ 0.00 (쌍 부트스트랩) |
| 일치율 | 76.5% (13/17) | 52.7% ~ 90.4% (Wilson) |
| Gwet AC1 | 0.70 | - |

| 층 | 일치 | 사전 계획(1단계) |
|---|---|---|
| 확정 | 8/9 | 9 |
| 가능·조건부 | 4/7 | 12 |
| 지식 | 1/1 (평가 불가) | 9 |

엇갈림 4건: 사람 yes·judge no 2건(가능·조건부), 사람 no·judge yes 2건(확정 1, 가능·조건부 1).

한계:
- 30건을 채우지 못했고 더 채울 수 없다. test 케이스에서 가능·조건부와 지식 문장이 적게 나왔다(상한 전 53문장 중 10, 1).
- 지식 문장은 1건뿐이라 평가하지 못했다.
- 사람 `틀림`이 2건뿐이고 judge와 겹치지 않아, 구간 상한 0.00은 "실제 kappa ≤ 0"의 증거가 아니다.
- 채점자 1명, judge 1회 판정. dev 오류 주입 검출(179/179)은 인공 오류에 대한 값이라 이 결과를 대신하지 않는다.
