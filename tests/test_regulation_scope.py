"""색소 표기 판별과 조건부 금지 판별 테스트."""

import pytest

from flipfact.regulation.conditions import prohibition_condition
from flipfact.regulation.index import RuleRecord
from flipfact.regulation.scope import is_color_additive


@pytest.mark.parametrize(
    "raw", ["황색4호", "황색 5호", "적색 102호", "청색1호", "CI 42090", "Cl 15985"]
)
def test_color_additive_forms(raw: str) -> None:
    assert is_color_additive(raw)


@pytest.mark.parametrize(
    "raw", ["정제수", "황색4호가 들어간 크림", "CI 77891 티타늄", "소듐하이알루로네이트"]
)
def test_non_color_forms(raw: str) -> None:
    assert not is_color_additive(raw)


def make(name: str, annex: int = 1, **kwargs) -> RuleRecord:  # type: ignore[no-untyped-def]
    return RuleRecord(
        id="r",
        source_id="s",
        law_name="l",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="",
        seq=1,
        name=name,
        name_lines=[name],
        **kwargs,
    )


def test_condition_cues_in_name_and_footnote() -> None:
    assert "과산화물가" in (
        prohibition_condition(make("과산화물가가 10mmol/L을 초과하는 d-리모넨")) or ""
    )
    assert prohibition_condition(make("2급 아민함량이 0.5%를 초과하는 모노알칸올아민 및 그 염류"))
    assert prohibition_condition(make("메탄올", footnote_texts=["기준에 적합하면 제외"]))
    assert prohibition_condition(make("메탄올")) is None
    assert prohibition_condition(make("과산화물가가 10mmol/L을 초과하는 X", annex=2)) is None
