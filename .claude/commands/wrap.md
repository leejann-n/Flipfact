---
description: 세션을 마무리하고 진행 상황을 기록한다
---

이번 세션을 마무리한다.

1. `uv run pytest -q`와 `uv run ruff check .`를 실행하고 결과를 알려준다.
   이어서 회귀 게이트 `uv run python -X utf8 -m flipfact.eval.gate`를 실행해 통과/실패/건너뜀을 알려주고 `docs/PROGRESS.md` 세션 로그에 적는다(ADR-024).
2. `docs/PROGRESS.md`의 "현재 위치"를 갱신하고, "세션 로그" 맨 위에 오늘 한 일, 막힌 점, 다음 할 일을 추가한다.
3. 평가를 돌렸다면 "평가 히스토리" 표에 추가한다.
4. 이번 세션에서 내린 설계 결정 중 ADR로 남길 만한 것이 있으면 `docs/DECISIONS.md` 초안을 제안한다.
5. `docs/ROADMAP.md` 상태 칸을 갱신한다.
6. `docs/PORTFOLIO_STORY.md`의 "포트폴리오 산출물 체크리스트"에서 이번 Phase에 남겨야 할 캡처, GIF, 수치 중 아직 없는 것을 알려준다.
7. Conventional Commits 형식의 커밋 메시지를 제안한다. 커밋은 내가 확인한 뒤에 한다.
