---
description: 변경 전후 평가를 비교한다. 사용법 /eval-compare normalize
---

`$ARGUMENTS` suite의 평가를 변경 전후로 비교한다.

1. `git stash` 또는 직전 커밋 기준으로 baseline 결과가 `data/eval/results/$ARGUMENTS/`에 있는지 확인하고, 없으면 먼저 baseline을 측정할지 묻는다.
2. 현재 코드로 `uv run python -m flipfact.eval.run --suite $ARGUMENTS`를 실행한다.
3. 지표 변화를 표로 보여주고, **새로 맞힌 사례와 새로 틀린 사례**를 각각 최대 5개씩 보여준다.
4. 수치가 떨어졌다면 원인 가설을 제시한다.
5. 결과를 `docs/PROGRESS.md` 평가 히스토리에 추가할 문구를 제안한다.
