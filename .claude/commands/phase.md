---
description: 로드맵의 Phase를 시작한다. 사용법 /phase 03
---

Phase $ARGUMENTS 를 시작한다.

1. `CLAUDE.md`, `docs/PROGRESS.md`, `docs/ROADMAP.md`를 읽는다.
2. `docs/prompts/` 에서 파일명이 `$ARGUMENTS`(두 자리 번호)로 시작하는 프롬프트 파일을 읽는다.
3. 이전 Phase의 완료 기준이 충족됐는지 빠르게 확인하고, 미완료 항목이 있으면 먼저 알려준다.
4. 이번 Phase의 **구현 계획**을 작은 작업 단위(각각 테스트 가능하게)로 나눠서 제시하고, 내 승인을 기다린다. 아직 코드를 작성하지 않는다.
5. 이번 Phase에서 처음 등장하는 개념이 있으면 계획 끝에 2~3줄씩 설명해준다.
