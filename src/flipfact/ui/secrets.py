"""Streamlit Community Cloud의 secrets를 환경 변수로 옮긴다.

설정(`config.Settings`)은 환경 변수와 `.env`에서 읽는다. Cloud가 secrets를 환경 변수로도 노출하는지
공식 문서 페이지에서 확인하지 못해서(2026-12-21), 허용한 키만 직접 옮긴다. 이미 있는 환경 변수는
덮어쓰지 않는다. 값은 돌려주지도 출력하지도 않는다.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import Any

BRIDGED_KEYS = ("ANTHROPIC_API_KEY", "FLIPFACT_BUNDLE_REPO", "FLIPFACT_BUNDLE_TOKEN")


def export_secrets_to_env(
    secrets: Mapping[str, Any], environ: MutableMapping[str, str]
) -> list[str]:
    """옮긴 키 이름 목록을 돌려준다(값은 아님)."""
    moved = []
    for key in BRIDGED_KEYS:
        value = secrets.get(key)
        if isinstance(value, str) and value and key not in environ:
            environ[key] = value
            moved.append(key)
    return moved
