"""Streamlit 진입점: `uv run streamlit run app/main.py`. 화면 코드는 `flipfact.ui.page`에 있다."""

import sys
from pathlib import Path

# Streamlit Community Cloud는 app/requirements.txt의 외부 패키지만 설치하고
# 프로젝트(src/flipfact)는 설치하지 않는다. 설치 여부나 pip이 읽는 폴더와 상관없이 되도록
# 이 파일 기준으로 src를 경로에 올린다.
# (tests/test_app_entry.py가 프로젝트를 설치하지 않은 환경에서 확인한다.)
_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from flipfact.observability.tracing import force_tracing_off  # noqa: E402
from flipfact.ui.page import run  # noqa: E402

# 사용자 입력이 LangSmith로 나가지 않게, 환경 변수와 상관없이 트레이싱을 끈다 (ADR-054)
force_tracing_off()
run()
