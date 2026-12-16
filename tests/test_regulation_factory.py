"""build_checker가 DB와 계열 표를 읽어 조립하는지 확인한다. 로컬 DB가 없으면 건너뛴다."""

import pytest

from flipfact.config import DB_PATH
from flipfact.regulation.factory import build_checker
from flipfact.regulation.models import TokenInput

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="로컬 DB 없음")


def test_real_checker_reports_conditional_and_out_of_scope() -> None:
    checker = build_checker()

    report = checker.check([TokenInput(raw=raw) for raw in ("황색5호", "정제수", "페녹시에탄올")])

    assert [t.status for t in report.tokens] == ["out_of_scope", "no_hit", "confirmed"]
