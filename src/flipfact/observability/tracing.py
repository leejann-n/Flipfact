"""사용자 입력을 다루는 경로에서 LangSmith 트레이싱을 강제로 끈다 (Phase 11, ADR-054).

`langsmith`는 LangGraph를 따라 배포본에도 설치된다. 환경 변수(`LANGSMITH_TRACING` 등)만 켜지면
LangGraph가 노드의 입출력(성분표, 질문, 리포트)을 밖으로 보낸다. 그래서 웹 앱·API·MCP 서버는
시작할 때 이 함수를 부른다. 코드의 전역 설정은 환경 변수보다 먼저 적용되므로, 나중에 변수가 생겨도
(Streamlit secrets) 켜지지 않는다.

로컬 평가에서 켜는 길은 `clients/tracing.py` 하나뿐이다.
"""

from __future__ import annotations

import langsmith


def force_tracing_off() -> None:
    langsmith.configure(enabled=False)
