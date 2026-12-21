"""Streamlit 설정 파일 점검. 배포 화면에 개발용 툴바(Deploy 버튼)가 나오지 않게 한다."""

import tomllib
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / ".streamlit" / "config.toml"


def test_toolbar_is_minimal_so_the_deploy_button_is_hidden() -> None:
    settings = tomllib.loads(CONFIG.read_text(encoding="utf-8"))

    assert settings["client"]["toolbarMode"] == "minimal"
