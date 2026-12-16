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
