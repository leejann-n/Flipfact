# 회귀 게이트가 일부러 만든 성능 저하를 잡은 기록 (2026-12-16)

로컬 브랜치 `demo/gate-regression`(병합 금지, 원격에 올리지 않음)에서 검색의 섹션 라우터를 끄고(`route_section`이 항상 `None`) 게이트를 돌렸다.
아래는 **데이터(DB·제품 원문)가 없는 새 클론**, 곧 CI와 같은 조건에서 나온 출력 그대로다(종료 코드 1).

```text
[SKIP] 데이터 없음으로 건너뜀(normalize: DB 없음(data/processed/flipfact.sqlite))
[SKIP] 데이터 없음으로 건너뜀(rules: DB 없음(data/processed/flipfact.sqlite))
[FAIL] retrieval (test) abstain_accuracy 0.0000(8문항), hit@1 0.9250(40문항), mrr 0.9625(40문항), recall@5 1.0000(40문항)
       실패: abstain_accuracy: 1.0000 → 0.0000 (허용 하락 0.0300)
       실패: hit@1: 1.0000 → 0.9250 (허용 하락 0.0300)
       실패: mrr: 1.0000 → 0.9625 (허용 하락 0.0300)
[SKIP] 데이터 없음으로 건너뜀(report_fixture: DB 없음(data/processed/flipfact.sqlite))
게이트 결과: 실패
```

- 같은 저하 상태에서 로컬 bare 저장소로 `git push`를 하면 pre-push 훅의 게이트가 실패해 push가 거부됐다(원격 ref 0개).
- **실제 GitHub Actions에서의 실패는 아직 확인하지 않았다.** 시연 브랜치를 원격에 올리고 PR을 열어야 CI가 돈다.
- recall@5는 1.000 그대로다. 이 평가에서 라우터의 효과는 기권 정확도와 Hit@1·MRR에서만 보인다(ADR-017).
